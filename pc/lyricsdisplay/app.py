"""The PC app: keeps the ESP32 screen and the control panel in sync with what Windows plays."""
import asyncio
import base64
import ctypes
import datetime as dt
import os
import sys
import time
import webbrowser
import zlib

from . import VERSION
from .art import BG_H, BG_W, cover565, demo_cover, process as process_art
from .device import Device, FakeLink, Link, NoLink
from .lyrics import (Lyrics, LookupIncomplete, find_lyrics, forget, local_name, lyrics_from_raw, pin_none, pin_record,
                     save_local, search_candidates, song_key)
from .media import STATUS_NAMES, Chooser, FakeMedia, Media, PositionClock, read_thumbnail
from .settings import Settings
from .text import display_names, fit_text
from .util import LOG_LINES, LOG_LISTENERS, LYRICS_DIR, OFFSETS_FILE, PC_DIR, fmt_ms, fmt_shift, log, read_json, write_json
from .web import Web

DAYS = {"en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
        "ru": "Понедельник Вторник Среда Четверг Пятница Суббота Воскресенье".split(),
        "kk": "Дүйсенбі Сейсенбі Сәрсенбі Бейсенбі Жұма Сенбі Жексенбі".split()}
MONTHS = {"en": "January February March April May June July August September October November December".split(),
          "ru": "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
          "kk": "қаңтар ақпан наурыз сәуір мамыр маусым шілде тамыз қыркүйек қазан қараша желтоқсан".split()}
REACTION_TAP_MS = 80      # "the next line starts NOW": you see it coming, so you're almost on time
REACTION_CLICK_MS = 160   # clicking the line you hear: a bit later than the singer
STARTUP_FILE = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Start Menu", "Programs",
                            "Startup", "Lyrics Display.vbs")


def system_lang():
    try:
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        return {0x19: "ru", 0x3F: "kk"}.get(primary, "en")
    except Exception:
        return "en"


def track_id(title, artist):
    return (zlib.crc32(f"{artist}\n{title}".encode("utf-8")) & 0x7FFFFFFF) or 1


def b64(data):
    return base64.b64encode(data).decode("ascii")


def startup_enabled():
    return os.path.isfile(STARTUP_FILE)


def set_startup(on):
    if on:
        target = os.path.join(PC_DIR, "start_hidden.vbs").replace('"', '""')
        with open(STARTUP_FILE, "w", encoding="utf-8") as f:
            f.write("' Starts Lyrics Display when you log in (remove it from the control panel).\n")
            f.write(f'CreateObject("WScript.Shell").Run """{target}""", 0, False\n')
    elif os.path.isfile(STARTUP_FILE):
        os.remove(STARTUP_FILE)


class Track:
    """The song we're following."""

    def __init__(self, s):
        self.sid, self.app, self.key = s.sid, s.app, s.key
        self.title, self.artist, self.album = s.title, s.artist, s.album
        self.id = track_id(s.title, s.artist)
        self.dur_ms, self.has_tl, self.thumb = s.dur_ms, s.has_timeline, s.thumb
        self.show_title, self.show_artist = display_names(s.title, s.artist)
        self.started = time.monotonic()


class Need:
    """What the ESP32 still has to be sent."""

    def __init__(self, everything=False):
        self.cfg = self.time = self.track = self.lines = self.art = self.bg = everything


class App:
    def __init__(self, args):
        self.args = args
        self.settings = Settings()
        old = {k: v for k, v in (("date_lang", getattr(args, "lang", None)),
                                 ("idle_after_s", getattr(args, "idle_after", None))) if v is not None}
        if old:  # command-line options from the first version: this run only
            self.settings.update(old, save=False)
        self.offsets = read_json(OFFSETS_FILE, {}) or {}
        self.media = FakeMedia(args.test, args.test_duration) if args.test else Media()
        self.chooser = Chooser()
        self.clock = PositionClock()
        self.sessions = []
        self.track = None
        self.lyrics = None
        self.lyr_ver = 0
        self.lookup_task, self.lookup_at, self.lookup_tries, self.lookup_gen = None, 0.0, 0, 0
        self.art, self.art_task, self.art_due, self.art_tries, self.prev_art_md5 = None, None, 0.0, 0, None
        self.prev_dur = None
        self.transient = 0          # timing fix for players that don't report the position (not saved)
        self.paused_since = None
        self.idle = True
        self.device = None
        self.link = None
        self.need = Need()
        self.dev_event = None
        self.dev_track_id = 0
        self.dev_status = {}
        self.screen = "auto"
        self.force_pos = False
        self.last_pos_at, self.last_pos_play, self.last_idle_at, self.last_minute, self.last_q = 0.0, None, 0.0, None, 0.0
        self.old_fw_warned = False
        self.shown_line = None
        self.web = None
        self.state_dirty, self.last_state_at = True, 0.0
        self.keys = bool(sys.stdin) and sys.stdin.isatty()
        self.loop = None

    # ===================================================================================
    # Main loop
    # ===================================================================================
    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.dev_event = asyncio.Event()
        self.device = Device(self.loop, self.on_device_message, self.on_device_state)
        if self.args.console:
            self.link = NoLink()
        elif self.args.fake_device:
            self.link = FakeLink(self.device.from_link, self.device.state_from_link, self.args.debug)
        else:
            self.link = Link(self.args.port, self.args.baud, self.device.from_link, self.device.state_from_link)
        self.device.link = self.link
        await self.media.init()
        if not self.args.no_web:
            self.web = Web(self, self.args.web_port, self.args.lan)
            if await self.web.start():
                LOG_LISTENERS.append(lambda e: self.loop.call_soon_threadsafe(self.web.broadcast, "log", e))
                log(f"Control panel: {self.web.url}" + (f"   (phone / other PCs: {self.web.lan_url})" if self.web.lan_url else ""), "head")
                if not self.settings["panel_opened"] and not self.args.no_browser:
                    webbrowser.open(self.web.url)
                    self.settings.update({"panel_opened": True})
            else:
                self.web = None
        self.link.start()
        lang = self.settings["date_lang"]
        log(f"Watching Windows media sessions (date language: {system_lang() if lang == 'auto' else lang}). Ctrl+C to quit.", "dim")
        if self.keys:
            log("Keys: + / - lyrics earlier / later,  s sync to the next line,  0 reset,  r reload lyrics,  o open the panel", "dim")
        asyncio.ensure_future(self.device_worker())
        while True:
            await self.tick()
            await asyncio.sleep(0.1)

    async def tick(self):
        now = time.monotonic()
        try:
            sessions = await self.media.poll()
        except Exception as e:
            if self.args.debug:
                log(f"media error: {e!r}", "error")
            sessions = []
        sig = [(s.sid, s.title, s.status) for s in sessions]
        if sig != [(s.sid, s.title, s.status) for s in self.sessions]:
            self.state_dirty = True
        self.sessions = sessions
        st = self.settings
        s = self.chooser.choose(sessions, self.track.sid if self.track else None, self.media.current_sid,
                                st["follow"], list(st["ignore"]) + list(self.args.ignore), st["skip_long"])
        self.poll_keys()
        if s is None:
            if self.track is not None:
                log("No music playing", "dim")
                self.drop_track()
        else:
            if self.track is None or s.key != self.track.key:
                self.new_track(s)
            else:
                self.update_track(s)
            if self.clock.update(s):
                self.force_pos = True
                self.state_dirty = True
            if s.playing:
                self.paused_since = None
            elif self.paused_since is None:
                self.paused_since = now
            self.handle_lookup(now)
            self.handle_art(now)
        idle = self.track is None or (self.paused_since is not None and now - self.paused_since > st["idle_after_s"])
        if idle != self.idle:
            self.idle = idle
            self.force_pos, self.last_idle_at, self.state_dirty = True, 0.0, True
        self.sync_device(now)
        self.print_line()
        self.publish(now)

    # ===================================================================================
    # Following the song
    # ===================================================================================
    def new_track(self, s):
        self.prev_dur = self.track.dur_ms if self.track else None
        same_player = self.track is not None and self.track.sid == s.sid
        old_sig = self.clock.sig
        self.track = t = Track(s)
        self.lyrics = None
        self.lyr_ver += 1
        self.lookup_gen += 1
        self.lookup_task, self.lookup_at, self.lookup_tries = None, 0.0, 0
        self.art, self.art_task, self.art_due, self.art_tries = None, None, time.monotonic() + 0.8, 0
        self.clock.reset()
        if same_player:
            # Players change the title a moment before the position: until a new report
            # arrives, the old song's report is stale - count from 0:00 instead.
            self.clock.sig = old_sig
        self.transient = 0
        self.paused_since = None if s.playing else time.monotonic()
        self.shown_line = None
        self.dev_track_id = 0
        self.need.track, self.need.lines, self.need.art, self.need.bg = True, False, False, False
        extra = "" if s.has_timeline else "  (this player doesn't report the position: timing is estimated)"
        log(f"▶ {t.show_artist or '?'} — {t.show_title}  [{t.app}]{extra}", "head")
        off = self.song_offset()
        if off:
            log(f"   your timing for this song: lyrics {fmt_shift(off)}", "dim")
        self.kick_device()
        self.state_dirty = True
        self.push_lyrics()

    def update_track(self, s):
        t = self.track
        if s.dur_ms and abs(s.dur_ms - t.dur_ms) > 1000:  # the length often shows up a moment late
            old, t.dur_ms = t.dur_ms, s.dur_ms
            self.state_dirty = True
            self.force_pos = True
            lyr = self.lyrics
            if lyr and lyr.raw and lyr.kind in ("sync", "plain") and (lyr.kind == "plain" or not old):
                new = lyrics_from_raw(lyr.kind, lyr.raw, t.dur_ms, lyr.source, origin=lyr.origin, path=lyr.path,
                                      lrclib_id=lyr.lrclib_id)
                if new.lines != lyr.lines:
                    self.set_lyrics(new, quiet=True)
        t.has_tl = s.has_timeline
        if s.thumb is not None:
            t.thumb = s.thumb

    def drop_track(self):
        self.track = None
        self.lyrics = self.art = None
        self.lyr_ver += 1
        self.lookup_gen += 1
        self.lookup_task = None
        self.clock.reset()
        self.dev_track_id = 0
        self.paused_since = None
        self.state_dirty = True
        self.push_lyrics()

    def current_session(self):
        if not self.track:
            return None
        return next((s for s in self.sessions if s.sid == self.track.sid), None)

    # -- lyrics ---------------------------------------------------------------------------
    def handle_lookup(self, now):
        t = self.track
        if self.lookup_task and self.lookup_task.done():
            task, self.lookup_task = self.lookup_task, None
            if task.exception():
                log(f"   lyrics lookup failed: {task.exception()!r}", "error")
                gen, tid, res = self.lookup_gen, t.id, None
            else:
                gen, tid, res = task.result()
            if gen == self.lookup_gen and tid == t.id:
                if res is None and self.lookup_tries >= 3:
                    res = Lyrics("none", [], "LRCLIB busy")
                    log("   giving up for now - press Reload in the control panel to try again", "warn")
                if res is None:
                    self.lookup_at = now + 8
                    log("   retrying in a few seconds...", "dim")
                else:
                    self.set_lyrics(res)
        if self.lyrics is None and self.lookup_task is None and now >= self.lookup_at:
            # Players update the title before the length: wait until the length looks like this
            # song's, so the lookup (which uses it) picks the right version.
            settled = (now - t.started > 1.5 or (t.dur_ms and t.dur_ms != self.prev_dur)
                       or (t.dur_ms and self.clock.now() < 5000))
            if settled:
                self.start_lookup()

    def start_lookup(self):
        t = self.track
        self.lookup_tries += 1
        gen, tid, title, artist, album, dur = self.lookup_gen, t.id, t.title, t.artist, t.album, t.dur_ms
        self.lookup_task = asyncio.ensure_future(asyncio.to_thread(lambda: (gen, tid, find_lyrics(title, artist, album, dur))))
        self.state_dirty = True

    def relookup(self):
        """Forget what we have and look again (after the lyrics choice changed)."""
        self.lyrics = None
        self.lyr_ver += 1
        self.lookup_gen += 1
        self.lookup_task, self.lookup_at, self.lookup_tries = None, 0.0, 0
        self.shown_line = None
        self.need.track, self.need.lines = True, False
        self.kick_device()
        self.state_dirty = True
        self.push_lyrics()

    def set_lyrics(self, lyr, quiet=False):
        self.lyrics = lyr
        self.lyr_ver += 1
        self.shown_line = None
        if not quiet:
            self.report_lyrics()
        self.need.track = True
        self.need.lines = lyr.has_lines
        self.force_pos = True
        self.kick_device()
        self.state_dirty = True
        self.push_lyrics()

    def report_lyrics(self):
        k = self.lyrics.kind
        if k == "sync":
            log(f"   synced lyrics, {sum(1 for _, t, _ in self.lyrics.lines if t)} lines from {self.lyrics.source}", "ok")
        elif k == "plain":
            log(f"   only unsynced lyrics found ({self.lyrics.source}) - scrolling by estimate", "warn")
        elif k == "inst":
            log("   instrumental", "line")
        else:
            log("   no lyrics found (add them in the control panel)", "warn")

    # -- cover art ------------------------------------------------------------------------
    def handle_art(self, now):
        t = self.track
        if self.art is None and self.art_task is None and now >= self.art_due and self.art_tries < 4 and t.thumb:
            self.art_tries += 1
            self.art_task = asyncio.ensure_future(self.load_art(t.id, t.thumb))

    async def load_art(self, tid, thumb):
        try:
            data = demo_cover(self.track.title if self.track else "") if thumb == "demo" else await read_thumbnail(thumb)
            if not data:
                return
            art = await asyncio.to_thread(process_art, data)
        except Exception as e:
            if self.args.debug:
                log(f"art error: {e!r}", "dim")
            self.art_due = time.monotonic() + 1.5
            return
        finally:
            self.art_task = None
        if self.track is None or tid != self.track.id:
            return
        if art.md5 == self.prev_art_md5 and self.art_tries < 3:
            self.art_due = time.monotonic() + 1.5  # still the previous song's cover
            return
        self.prev_art_md5 = art.md5
        self.art = art
        self.need.art = self.need.bg = True
        self.kick_device()
        self.state_dirty = True

    def art_for_panel(self):
        return self.art

    # ===================================================================================
    # Timing
    # ===================================================================================
    def song_key(self):
        return song_key(self.track.title, self.track.artist) if self.track else None

    def song_offset(self):
        return int(self.offsets.get(self.song_key(), 0)) if self.track else 0

    def total_offset(self):
        return self.settings["global_offset_ms"] + self.args.offset + self.song_offset() + self.transient

    def eff_pos(self):
        return max(0.0, self.clock.now() + self.total_offset())

    def save_song_offset(self, ms):
        ms = int(round(ms))
        key = self.song_key()
        if ms:
            self.offsets[key] = ms
        else:
            self.offsets.pop(key, None)
        try:
            write_json(OFFSETS_FILE, self.offsets)
        except OSError:
            pass

    def timing_changed(self, how=""):
        shift = self.song_offset() + self.transient
        log(f"   timing for this song: lyrics {fmt_shift(shift)}{how}", "line")
        self.toast(f"Lyrics {fmt_shift(shift)}" if shift else "Lyrics: original timing")
        self.force_pos = True
        self.shown_line = None
        self.state_dirty = True

    def nudge(self, delta):
        if not self.track:
            return False
        if self.track.has_tl:
            self.save_song_offset(self.song_offset() + delta)
        else:
            self.transient += int(delta)
        self.timing_changed()
        return True

    def reset_timing(self):
        if not self.track:
            return False
        self.transient = 0
        self.save_song_offset(0)
        self.timing_changed()
        return True

    def sync_to_line(self, i, reaction):
        """Line i starts right now (you just heard it): shift the lyrics so it does."""
        lines = self.lyrics.lines if self.lyrics and self.lyrics.has_lines else []
        if not self.track or not 0 <= i < len(lines):
            return False
        want = lines[i][0] - self.clock.now() + reaction          # total offset that makes it start now
        fixed = self.settings["global_offset_ms"] + self.args.offset
        if self.track.has_tl:
            self.save_song_offset(want - fixed - self.transient)
        else:
            self.transient = int(round(want - fixed - self.song_offset()))
        self.timing_changed(f"  (synced to “{lines[i][1][:40]}”)")
        return True

    def sync_next(self):
        """"The line I'm waiting for starts NOW": the sung line whose start is closest to now."""
        lines = self.lyrics.lines if self.lyrics and self.lyrics.has_lines else []
        pos = self.eff_pos()
        best = min((i for i, l in enumerate(lines) if l[1]), key=lambda i: abs(lines[i][0] - pos), default=None)
        return best is not None and self.sync_to_line(best, REACTION_TAP_MS)

    # ===================================================================================
    # The ESP32
    # ===================================================================================
    def kick_device(self):
        if self.dev_event:
            self.dev_event.set()

    def on_device_state(self, up):
        if up:
            self.need = Need(everything=True)
            self.dev_track_id = 0
            self.last_idle_at, self.force_pos, self.last_minute = 0.0, True, None
            self.screen = "auto"
            self.dev_status = {}
            if not self.device.v2 and not self.old_fw_warned:
                self.old_fw_warned = True
                log("The ESP32 still runs the old firmware. Upload firmware/LyricsDisplay to get the new look, the "
                    "screen settings and the BOOT button (see README).", "warn")
            self.kick_device()
        else:
            self.dev_track_id = 0
        self.state_dirty = True

    def on_device_message(self, msg):
        t = msg.get("t")
        if t == "hi":  # it restarted while we were connected
            self.device.hi = msg
            self.on_device_state(True)
        elif t == "need":
            self.need.track = self.need.lines = self.need.art = self.need.bg = True
            self.dev_track_id = 0
            self.kick_device()
        elif t == "log":
            log(f"ESP32: {msg.get('m')}", "warn")
        elif t == "st":
            self.dev_status = msg
            self.screen = msg.get("scr", self.screen)
            self.state_dirty = True
        elif t == "screen":
            self.screen = msg.get("s", "auto")
            log(f"Screen: {self.screen} (BOOT button)", "dim")
            self.state_dirty = True
        elif t == "btn":
            asyncio.ensure_future(self.on_button(msg.get("a")))
        elif self.args.debug and t not in ("ok", "nak"):
            log(f"ESP32 -> {msg}", "dim")

    async def on_button(self, a):
        if not self.settings["button"] or not self.track:
            return
        if a == "click":
            was = self.clock.playing
            if await self.player("toggle"):
                self.toast("Paused" if was else "Playing")
        elif a == "double":
            if await self.player("next"):
                self.toast("Next song")

    def toast(self, text, ms=1800):
        if self.device and self.device.up and self.device.v2:
            self.device.send({"t": "toast", "m": fit_text(text), "ms": ms})

    def lyr_state(self):
        return "load" if self.lyrics is None else self.lyrics.kind

    def cfg_message(self):
        d = self.settings.display
        return {"t": "cfg", "theme": d["theme"], "layout": d["layout"], "size": d["size"], "align": d["align"],
                "karaoke": int(d["karaoke"]), "idle": d["idle"], "rot": d["rotation"], "inv": int(d["invert"]),
                "bgr": int(d["bgr"]), "h24": int(d["clock24"]), "btn": int(self.settings["button"])}

    def date_text(self, d):
        lang = self.settings["date_lang"]
        lang = system_lang() if lang == "auto" else lang
        return f"{DAYS[lang][d.weekday()]}, {d.day} {MONTHS[lang][d.month - 1]}"

    async def device_worker(self):
        fails = 0
        while True:
            await self.dev_event.wait()
            self.dev_event.clear()
            while self.device.up:
                job = self.next_job()
                if job is None:
                    break
                name, fn = job
                try:
                    ok = await fn()
                except Exception as e:
                    log(f"sending the {name} to the ESP32 failed: {e!r}", "warn")
                    ok = False
                if ok:
                    fails = 0
                    continue
                fails += 1
                if fails >= 5:
                    log("The ESP32 stopped answering - reconnecting", "warn")
                    fails = 0
                    self.link.reconnect()
                    break
                await asyncio.sleep(0.3)

    def next_job(self):
        n, v2 = self.need, self.device.v2
        if n.cfg:
            return "settings", self.job_cfg
        if n.time and v2:
            return "clock", self.job_time
        if self.track is None:
            return None
        if n.track:
            return "song", self.job_track
        if n.lines and self.lyrics and self.lyrics.has_lines:
            return "lyrics", self.job_lines
        if n.art and self.art:
            return "cover", self.job_art
        if n.bg and self.art and v2:
            return "background", self.job_bg
        return None

    async def job_cfg(self):
        self.need.cfg = False
        if not self.device.v2:
            return True
        ok = await self.device.send_acked(self.cfg_message())
        self.need.cfg = self.need.cfg or not ok
        return ok

    async def job_time(self):
        self.need.time = False
        d = dt.datetime.now()
        self.last_minute = (d.hour, d.minute)
        return self.device.send({"t": "time", "h": d.hour, "m": d.minute, "s": d.second, "date": self.date_text(d)})

    async def job_track(self):
        self.need.track = False
        t = self.track
        msg = {"t": "track", "id": t.id, "ti": fit_text(t.show_title) or "Unknown title", "ar": fit_text(t.show_artist),
               "dur": t.dur_ms, "st": self.lyr_state()}
        if self.art:
            msg["acc"] = self.art.accent
        ok = await self.device.send_acked(msg)
        if self.track is not t:
            return True   # the song changed meanwhile: not the device's fault
        if ok:
            self.dev_track_id = t.id
            self.force_pos = True
        else:
            self.need.track = True
        return ok

    async def job_lines(self):
        self.need.lines = False
        t, lyr = self.track, self.lyrics

        def stale():
            return self.track is not t or self.lyrics is not lyr

        batch, size, start = [], 0, 0
        chunks = []
        for i, (ms, text, end) in enumerate(lyr.lines):
            item = [ms, text, end]
            b = len(text.encode("utf-8")) + 30
            if batch and size + b > 2000:
                chunks.append((start, batch))
                batch, size, start = [], 0, i
            batch.append(item)
            size += b
        if batch:
            chunks.append((start, batch))
        for start, items in chunks:
            if stale():
                return True
            if not await self.device.send_acked({"t": "lines", "id": t.id, "i": start, "l": items}):
                if not stale():
                    self.need.track = self.need.lines = True
                return False
        if stale():
            return True
        fut = self.device.expect_done(t.id)
        self.device.send({"t": "done", "id": t.id, "n": len(lyr.lines)})
        try:
            ok = await asyncio.wait_for(fut, 3.0)
        except asyncio.TimeoutError:
            ok = False
        if not ok and not stale():
            self.need.track = self.need.lines = True  # "track" again resets what it has received
            return False
        self.force_pos = True
        return True

    async def send_image(self, t, name, w, h, raw, acc=None):
        step = 2250  # bytes per message (3000 characters of base64)
        for o in range(0, len(raw), step):
            if self.track is not t:
                return True
            msg = {"t": "img", "id": t.id, "n": name, "w": w, "h": h, "o": o, "d": b64(raw[o:o + step])}
            if acc and o + step >= len(raw):
                msg["acc"] = acc
            if not await self.device.send_acked(msg):
                return False
        return True

    async def job_art(self):
        self.need.art = False
        t, art = self.track, self.art
        if not self.device.v2:  # old firmware: one 42x42 message
            raw = await asyncio.to_thread(cover565, art, 42)
            return self.device.send({"t": "art", "id": t.id, "w": 42, "h": 42, "d": b64(raw), "acc": art.accent})
        size = int(self.device.hi.get("art", 96))
        raw = await asyncio.to_thread(cover565, art, size)
        ok = await self.send_image(t, "art", size, size, raw, art.accent)
        if not ok and self.track is t and self.art is art:
            self.need.art = True
        return ok

    async def job_bg(self):
        self.need.bg = False
        t, art = self.track, self.art
        if (self.device.hi.get("bgw"), self.device.hi.get("bgh")) != (BG_W, BG_H):
            return True
        ok = await self.send_image(t, "bg", BG_W, BG_H, art.bg565)
        if not ok and self.track is t and self.art is art:
            self.need.bg = True
        return ok

    def sync_device(self, now):
        if not self.device.up:
            return
        d = dt.datetime.now()
        if (d.hour, d.minute) != self.last_minute:
            self.last_minute = (d.hour, d.minute)
            self.need.time = True
            self.kick_device()
        if self.device.v2 and now - self.last_q >= 5:
            self.last_q = now
            self.device.send({"t": "q"})
        t = self.track
        if self.idle or t is None or self.dev_track_id != t.id:
            if (self.idle or t is None) and now - self.last_idle_at >= 2.0:
                self.last_idle_at = now
                msg = {"t": "idle"}
                if not self.device.v2:
                    msg.update(clk=d.strftime("%H:%M"), date=self.date_text(d))
                self.device.send(msg)
            return
        playing = self.clock.playing
        if self.force_pos or playing != self.last_pos_play or now - self.last_pos_at >= (0.5 if playing else 1.0):
            self.force_pos = False
            self.last_pos_at, self.last_pos_play = now, playing
            self.device.send({"t": "pos", "id": t.id, "ms": int(self.eff_pos()), "p": 1 if playing else 0, "dur": t.dur_ms})

    # ===================================================================================
    # Remote control
    # ===================================================================================
    async def player(self, cmd, ms=0):
        s = self.current_session()
        if s is None:
            return False
        try:
            return await self.media.control(s, cmd, ms)
        except Exception as e:
            log(f"the player didn't accept '{cmd}': {e!r}", "warn")
            return False

    # ===================================================================================
    # Control panel
    # ===================================================================================
    def state(self):
        t, st = self.track, self.settings
        s = self.current_session()
        lyr = self.lyrics
        return {
            "version": VERSION,
            "now": time.time() * 1000,
            "device": {"up": self.device.up if self.device else False, "port": getattr(self.link, "port", ""),
                       "fw": self.device.version if self.device and self.device.up else None,
                       "kind": "console" if self.args.console else "fake" if self.args.fake_device else "usb",
                       "status": self.dev_status},
            "screen": self.screen,
            "idle": self.idle,
            "track": None if t is None else {
                "id": t.id, "title": t.title, "artist": t.artist, "album": t.album, "show_title": t.show_title,
                "show_artist": t.show_artist, "app": t.app, "sid": t.sid, "dur": t.dur_ms, "has_tl": t.has_tl,
                "can": s.can if s else {}, "art": self.art.md5 if self.art else None,
                "accent": "#" + self.art.accent if self.art else None},
            "pos": {"ms": self.clock.now(), "at": time.time() * 1000, "playing": self.clock.playing, "rate": self.clock.rate},
            "offset": {"song": self.song_offset(), "transient": self.transient, "global": st["global_offset_ms"],
                       "cli": self.args.offset, "total": self.total_offset() if t else st["global_offset_ms"],
                       "saved": bool(t and t.has_tl)},
            "lyrics": {"ver": self.lyr_ver, "kind": self.lyr_state() if t else None, "source": lyr.source if lyr else "",
                       "origin": lyr.origin if lyr else "", "lines": len(lyr.lines) if lyr else 0,
                       "searching": self.lookup_task is not None},
            "sessions": [{"sid": x.sid, "app": x.app, "title": x.title, "artist": x.artist,
                          "status": STATUS_NAMES.get(x.status, "?"), "dur": x.dur_ms, "song": x.is_song,
                          "followed": bool(t and x.sid == t.sid)} for x in self.sessions],
            "settings": st.data,
            "startup": startup_enabled(),
            "urls": {"local": self.web.url if self.web else "", "lan": self.web.lan_url if self.web else ""},
        }

    def lyrics_state(self):
        lyr = self.lyrics
        return {"ver": self.lyr_ver, "id": self.track.id if self.track else 0,
                "kind": lyr.kind if lyr else None, "lines": [list(l) for l in lyr.lines] if lyr else []}

    def log_state(self):
        return list(LOG_LINES)

    def publish(self, now):
        if not self.web or not self.web.clients:
            return
        if self.state_dirty or now - self.last_state_at >= 1.0:
            self.state_dirty, self.last_state_at = False, now
            self.web.broadcast("state", self.state())

    def push_lyrics(self):
        if self.web:
            self.web.broadcast("lyrics", self.lyrics_state())

    async def do(self, action, p):
        fn = getattr(self, "act_" + action, None)
        if fn is None:
            return {"ok": False, "error": f"unknown action '{action}'"}
        try:
            res = fn(**p)
            if asyncio.iscoroutine(res):
                res = await res
        except LookupIncomplete as e:
            return {"ok": False, "error": str(e)}
        except (TypeError, ValueError, KeyError, OSError) as e:
            return {"ok": False, "error": str(e)}
        self.state_dirty = True
        if isinstance(res, dict):
            return dict({"ok": True}, **res)
        return {"ok": res is not False}

    # -- actions (POST /api/do {"action": "<name>", ...}) ------------------------------------
    async def act_player(self, cmd, ms=0):
        if cmd not in ("toggle", "play", "pause", "next", "prev", "seek"):
            raise ValueError("unknown player command")
        ok = await self.player(cmd, ms)
        if ok and cmd == "seek":
            self.clock.set(ms)   # show it right away; the player confirms a moment later
            self.force_pos = True
        return ok

    def act_nudge(self, ms):
        return self.nudge(int(ms))

    def act_reset_timing(self):
        return self.reset_timing()

    def act_sync(self, line=None):
        if line is None:
            return self.sync_next()
        return self.sync_to_line(int(line), REACTION_CLICK_MS)

    def act_settings(self, patch):
        changed = self.settings.update(patch)
        if any(k.startswith("display.") or k == "button" for k in changed):
            self.need.cfg = True
            self.kick_device()
        if "date_lang" in changed:
            self.need.time = True
            self.last_idle_at = 0
            self.kick_device()
        if "global_offset_ms" in changed:
            self.force_pos = True
        if changed:
            log("Settings changed: " + ", ".join(sorted(changed)), "dim")
        return {"changed": sorted(changed)}

    def act_screen(self, s):
        if s not in ("auto", "clock", "off", "test"):
            raise ValueError("screen must be auto, clock, off or test")
        if not (self.device and self.device.up and self.device.v2):
            raise ValueError("the ESP32 isn't connected (or still has the old firmware)")
        self.device.send({"t": "screen", "s": s})
        self.screen = s
        return True

    def act_follow(self, sid):
        self.settings.update({"follow": sid or "auto"})
        return True

    def act_ignore(self, name, on=True):
        ign = [i for i in self.settings["ignore"] if i.lower() != name.lower()]
        if on:
            ign.append(name)
        self.settings.update({"ignore": ign})
        return True

    async def act_lyrics_search(self, q=None):
        t = self.track
        if not t and not q:
            raise ValueError("nothing is playing - type what to search for")
        res = await asyncio.to_thread(search_candidates, t.title if t else "", t.artist if t else "",
                                      t.dur_ms if t else 0, (q or "").strip() or None)
        return {"results": res, "dur": (t.dur_ms if t else 0) / 1000}

    async def act_lyrics_choose(self, id):
        t = self._need_track()
        await asyncio.to_thread(pin_record, t.title, t.artist, id)
        log(f"   using LRCLIB #{id} for this song from now on", "ok")
        self.relookup()
        return True

    def act_lyrics_none(self):
        t = self._need_track()
        pin_none(t.title, t.artist)
        log("   marked as 'no lyrics'", "dim")
        self.relookup()
        return True

    def act_lyrics_reload(self):
        t = self._need_track()
        forget(t.title, t.artist)
        log("   looking for the lyrics again...", "line")
        self.relookup()
        return True

    def act_lyrics_get(self):
        t = self._need_track()
        lyr = self.lyrics
        return {"text": lyr.raw if lyr else "", "kind": lyr.kind if lyr else None, "origin": lyr.origin if lyr else "",
                "file": os.path.basename(lyr.path) if lyr and lyr.path else os.path.basename(local_name(t.show_title, t.show_artist))}

    def act_lyrics_save(self, text):
        t = self._need_track()
        if not text.strip():
            raise ValueError("the lyrics are empty")
        path = self.lyrics.path if self.lyrics and self.lyrics.origin == "file" else local_name(t.show_title, t.show_artist)
        path = save_local(t.show_title, t.show_artist, text, path)
        log(f"   saved {os.path.basename(path)} (pc/lyrics)", "ok")
        self.relookup()
        return {"file": os.path.basename(path)}

    def act_lyrics_delete_file(self):
        self._need_track()
        if not (self.lyrics and self.lyrics.origin == "file" and self.lyrics.path):
            raise ValueError("this song doesn't use a lyrics file")
        os.remove(self.lyrics.path)
        log(f"   deleted {os.path.basename(self.lyrics.path)}", "dim")
        self.relookup()
        return True

    def act_device(self, cmd):
        if cmd == "reconnect":
            self.link.reconnect()
        elif cmd == "reboot":
            if not self.device.up:
                raise ValueError("the ESP32 isn't connected")
            self.device.send({"t": "reboot"})
        else:
            raise ValueError("unknown device command")
        return True

    def act_startup(self, on):
        set_startup(bool(on))
        log("Lyrics Display will start with Windows" if on else "Lyrics Display won't start with Windows any more", "dim")
        return True

    def act_open_folder(self):
        os.makedirs(LYRICS_DIR, exist_ok=True)
        os.startfile(LYRICS_DIR)
        return True

    def _need_track(self):
        if not self.track:
            raise ValueError("nothing is playing")
        return self.track

    # ===================================================================================
    # Console
    # ===================================================================================
    def poll_keys(self):
        if not self.keys:
            return
        import msvcrt
        while msvcrt.kbhit():
            ch = msvcrt.getwch()
            if ch in ("\x00", "\xe0"):  # arrow keys etc. come as two characters
                msvcrt.getwch()
            elif ch in "+=":
                self.nudge(+250)
            elif ch in "-_":
                self.nudge(-250)
            elif ch == "0":
                self.reset_timing()
            elif ch in "sSыЫ":
                self.sync_next()
            elif ch in "rRкК":  # also works with the Russian keyboard layout
                if self.track:
                    self.act_lyrics_reload()
            elif ch in "oOщЩ" and self.web:
                webbrowser.open(self.web.url)

    def print_line(self):
        lyr = self.lyrics
        if self.args.quiet or not lyr or not lyr.has_lines:
            return
        pos = self.eff_pos()
        idx = -1
        for i, (ms, _, _) in enumerate(lyr.lines):
            if ms <= pos + 150:
                idx = i
            else:
                break
        if idx != self.shown_line:
            self.shown_line = idx
            if idx >= 0:
                log(f"   {fmt_ms(lyr.lines[idx][0])}  {lyr.lines[idx][1] or '♪ ♪ ♪'}", "line")
