"""
USB serial link to the ESP32, and the protocol both sides speak.

One JSON object per line (UTF-8) in both directions, 921600 baud (that only matters for
boards whose USB goes through a CH340/CP2102 chip; the ESP32-S3's own USB ignores it).

PC -> ESP32
  hello                                the ESP32 answers "hi"
  cfg    theme layout size align karaoke idle rot inv bgr h24 btn
                                       display settings (the ESP32 also saves them)
  track  id ti ar dur st acc           a song: title, artist, length, lyrics state
                                       (load|sync|plain|none|inst), accent colour RRGGBB
  lines  id i l k                      lyric lines from index i: [[start_ms, "text", end_ms], ...]
  done   id n                          all n lines sent -> "ok", or "nak" and we send them again
  img    id n w h o d k [acc]          image "art" or "bg": base64 RGB565 (little endian) at byte offset o
  pos    id ms p dur                   playback position with all offsets applied; p = playing
  idle                                 nothing is playing (we send something at least every 2 s)
  time   h m s date                    wall clock and today's date, already in your language
  screen s                             auto | clock | off | test
  toast  m ms                          a short message on the screen
  q                                    "send me your status"
  reboot

ESP32 -> PC
  hi     v w h art bgw bgh             firmware version, screen size, image sizes it wants
  k      k                             "I've handled message k". Big messages carry k and we wait for
                                       it before sending more: the ESP32's USB driver drops bytes when
                                       its buffer is full, so this keeps it from ever filling up.
  ok     id n    /  nak id got         lyrics complete / incomplete
  need   id                            "I don't know that song" (it just restarted): send everything
  st     ...                           status (answer to q)
  btn    a                             BOOT button: click | double | long
  screen s                             the screen mode was changed on the device (BOOT button)
  log    m                             a message for the log

Firmware v1 (before the control panel) only knows hello/track/lines/done/art/pos/idle and has
no "k": we talk to it the old way until it's updated.
"""
import asyncio
import json
import threading
import time

from .util import log

ESP_VIDS = {0x303A, 0x1A86, 0x10C4, 0x0403}  # Espressif native USB, CH34x, CP210x, FTDI


class Link(threading.Thread):
    """Finds the ESP32, keeps the serial port open, reads lines. Calls back from its own thread."""

    def __init__(self, port, baud, on_message, on_state):
        super().__init__(daemon=True)
        self.port_arg, self.baud = port, baud
        self.on_message, self.on_state = on_message, on_state
        self.ser = None
        self.port = ""
        self.wlock = threading.Lock()
        self.busy_reported = set()
        self.scan_reported = False
        self.kick = threading.Event()

    def candidates(self):
        from serial.tools import list_ports
        if self.port_arg:
            return [self.port_arg]
        return [p.device for p in list_ports.comports() if p.vid in ESP_VIDS]

    def _open(self, dev):
        import serial
        s = serial.Serial()
        s.port, s.baudrate, s.timeout, s.write_timeout = dev, self.baud, 0.2, 3
        s.dtr = False  # don't reset the board when the port opens
        s.rts = False
        s.open()
        return s

    def _handshake(self, s):
        deadline, nxt, buf = time.time() + 4.0, 0.0, b""
        while time.time() < deadline:
            if time.time() >= nxt:
                s.write(b'{"t":"hello"}\n')
                nxt = time.time() + 0.7
            buf += s.read(512)
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("t") == "hi":
                    return msg
        return None

    def run(self):
        import serial
        while True:
            if self.ser is None:
                self._connect()
                if self.ser is None:
                    self.kick.wait(2)
                    self.kick.clear()
                continue
            try:
                line = self.ser.readline()
            except (serial.SerialException, OSError, AttributeError) as e:
                self._drop(f"ESP32 disconnected ({e.__class__.__name__})")
                continue
            if line:
                try:
                    msg = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self.on_message(msg)

    def _connect(self):
        import serial
        devs = self.candidates()
        if not devs and not self.scan_reported:
            log("Looking for the ESP32... (plug it in with a USB data cable)", "warn")
            self.scan_reported = True
        for dev in devs:
            try:
                s = self._open(dev)
            except (serial.SerialException, OSError) as e:
                if dev not in self.busy_reported:
                    log(f"{dev} is busy - close the Arduino Serial Monitor if it's open ({e.__class__.__name__})", "warn")
                    self.busy_reported.add(dev)
                continue
            try:
                hi = self._handshake(s)
            except (serial.SerialException, OSError):
                hi = None
            if hi:
                with self.wlock:
                    self.ser, self.port = s, dev
                self.busy_reported.clear()
                self.scan_reported = False
                log(f"ESP32 connected on {dev} (firmware v{hi.get('v', 1)})", "ok")
                self.on_state(True, hi)
                return
            s.close()

    def _drop(self, why):
        with self.wlock:
            if self.ser is None:
                return
            try:
                self.ser.close()
            except Exception:
                pass
            self.ser = None
        log(why, "warn")
        self.on_state(False, None)

    def reconnect(self):
        self._drop("Reconnecting to the ESP32...")
        self.kick.set()

    @property
    def up(self):
        return self.ser is not None

    def send(self, obj):
        if self.ser is None:
            return False
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with self.wlock:
                if self.ser is None:
                    return False
                self.ser.write(data)
            return True
        except Exception as e:
            self._drop(f"ESP32 write failed ({e.__class__.__name__})")
            return False


class NoLink:
    """--console: no ESP32 at all."""
    up = False
    port = ""

    def __init__(self, *_):
        pass

    def start(self):
        pass

    def send(self, obj):
        return False

    def reconnect(self):
        pass


class FakeLink:
    """--fake-device: pretends a v2 ESP32 is connected (for trying the control panel without hardware)."""
    port = "fake"

    def __init__(self, on_message, on_state, verbose=False):
        self.on_message, self.on_state, self.verbose = on_message, on_state, verbose
        self.up = False
        self.lines = {}

    def start(self):
        def later():
            time.sleep(0.3)
            self.up = True
            log("Fake ESP32 connected (no hardware)", "ok")
            self.on_state(True, {"t": "hi", "v": 2, "w": 320, "h": 240, "art": 96, "bgw": 64, "bgh": 48})
        threading.Thread(target=later, daemon=True).start()

    def reconnect(self):
        pass

    def send(self, obj):
        if not self.up:
            return False
        t = obj.get("t")
        if self.verbose and t not in ("pos", "idle"):
            short = {k: (v if not isinstance(v, (str, list)) or len(v) < 60 else f"<{len(v)}>") for k, v in obj.items()}
            log(f"fake ESP32 <- {short}", "dim")
        if t == "lines":
            self.lines.setdefault(obj["id"], []).extend(obj["l"])
        replies = []
        if "k" in obj:
            replies.append({"t": "k", "k": obj["k"]})
        if t == "done":
            got = len(self.lines.pop(obj["id"], []))
            replies.append({"t": "ok" if got == obj["n"] else "nak", "id": obj["id"], "n": got, "got": got})
        elif t == "q":
            replies.append({"t": "st", "v": 2, "mode": 3, "scr": "auto", "heap": 180000, "up": int(time.monotonic())})
        for r in replies:
            threading.Timer(0.002, self.on_message, (r,)).start()
        return True


class Device:
    """The async side: acks, "done" answers, firmware capabilities."""

    def __init__(self, loop, on_message, on_state):
        self.loop = loop
        self.on_message_cb, self.on_state_cb = on_message, on_state
        self.link = None
        self.hi = None
        self.seq = 0
        self.waiters = {}        # k -> future
        self.done_waiters = {}   # track id -> future(bool)

    # called from the link thread
    def from_link(self, msg):
        self.loop.call_soon_threadsafe(self._dispatch, msg)

    def state_from_link(self, up, hi):
        self.loop.call_soon_threadsafe(self._state, up, hi)

    def _state(self, up, hi):
        self.hi = hi if up else None
        for fut in list(self.waiters.values()) + list(self.done_waiters.values()):
            if not fut.done():
                fut.set_result(False)
        self.waiters.clear()
        self.done_waiters.clear()
        self.on_state_cb(up)

    def _dispatch(self, msg):
        t = msg.get("t")
        if t == "k":
            fut = self.waiters.pop(msg.get("k"), None)
            if fut and not fut.done():
                fut.set_result(True)
            return
        if t in ("ok", "nak"):
            fut = self.done_waiters.pop(msg.get("id"), None)
            if fut and not fut.done():
                fut.set_result(t == "ok")
        self.on_message_cb(msg)

    @property
    def up(self):
        return bool(self.link and self.link.up and self.hi)

    @property
    def version(self):
        return int((self.hi or {}).get("v", 1))

    @property
    def v2(self):
        return self.version >= 2

    def send(self, obj):
        return bool(self.link and self.link.send(obj))

    async def send_acked(self, obj, timeout=1.5):
        """Send and wait until the ESP32 has handled it (firmware v1: just pace the data)."""
        if not self.v2:
            ok = self.send(obj)
            await asyncio.sleep(0.03)
            return ok
        self.seq = self.seq % 1_000_000 + 1
        k = self.seq
        obj = dict(obj, k=k)
        fut = self.loop.create_future()
        self.waiters[k] = fut
        if not self.send(obj):
            self.waiters.pop(k, None)
            return False
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return False
        finally:
            self.waiters.pop(k, None)

    def expect_done(self, tid):
        """Register interest in the ok/nak for track tid BEFORE sending "done"."""
        fut = self.loop.create_future()
        self.done_waiters[tid] = fut
        return fut
