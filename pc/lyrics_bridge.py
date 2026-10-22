"""
Lyrics Display - PC side.

Finds out what Windows is playing (Spotify, YouTube / YouTube Music in a browser,
Yandex Music, Apple Music, ... anything that shows up in the Windows media
overlay), downloads synced lyrics from LRCLIB (https://lrclib.net - free, no
account needed) and streams them to the ESP32 over the USB cable.

    start.bat                                    normal use (double-click)
    python lyrics_bridge.py --console            no ESP32: show the lyrics here
    python lyrics_bridge.py --test "Artist - Song"   pretend that song is playing
    python lyrics_bridge.py --help               all options

Your own lyrics: put "Artist - Title.lrc" (or .txt) into the "lyrics" folder next
to this file. Those win over anything downloaded.
"""
import argparse
import asyncio
import base64
import colorsys
import ctypes
import datetime as dt
import difflib
import hashlib
import io
import json
import os
import queue
import re
import struct
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
LYRICS_DIR = os.path.join(HERE, "lyrics")
CACHE_DIR = os.path.join(HERE, "cache")
CHARSET_FILE = os.path.join(HERE, "font_charset.txt")
USER_AGENT = "LyricsDisplay-ESP32/1.0 (personal hobby project)"
ART_SIZE = 42           # must match ui::ART in the firmware
ESP_VIDS = {0x303A, 0x1A86, 0x10C4, 0x0403}  # Espressif native USB, CH34x, CP210x, FTDI

# Windows media playback states
CLOSED, OPENED, CHANGING, STOPPED, PLAYING, PAUSED = range(6)

if sys.stdout is None:  # started with pythonw (start_hidden.vbs): log to a file instead
    sys.stdout = sys.stderr = open(os.path.join(HERE, "bridge.log"), "a", encoding="utf-8", buffering=1)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
if sys.stdout.isatty():
    os.system("")  # enables colours in the classic Windows console
    C_DIM, C_BOLD, C_CYAN, C_GREEN, C_YEL, C_RED, C_OFF = "\033[2m", "\033[1m", "\033[36m", "\033[32m", "\033[33m", "\033[31m", "\033[0m"
else:
    C_DIM = C_BOLD = C_CYAN = C_GREEN = C_YEL = C_RED = C_OFF = ""


def log(msg, color=""):
    stamp = time.strftime("%H:%M:%S")
    print(f"{C_DIM}{stamp}{C_OFF} {color}{msg}{C_OFF}", flush=True)


# ---------------------------------------------------------------------------------
# Text: only send characters the ESP32 font can draw
# ---------------------------------------------------------------------------------
def load_charset():
    try:
        with open(CHARSET_FILE, encoding="utf-8") as f:
            return {int(tok, 16) for line in f if not line.startswith("#") for tok in line.split()}
    except OSError:
        return set(range(0x20, 0x7F)) | set(range(0xA0, 0x180)) | set(range(0x400, 0x500))


CHARSET = load_charset()
REPLACE = {"\t": " ", " ": " ", " ": " ", " ": " ", "​": "", "‌": "", "‍": "",
           "‎": "", "‏": "", "﻿": "", "−": "-", "´": "'", "`": "'", "ʼ": "'"}


def fit_text(s):
    """Normalise a string and drop / simplify characters the display can't show."""
    out = []
    for ch in unicodedata.normalize("NFC", s):
        ch = REPLACE.get(ch, ch)
        if not ch:
            continue
        if ord(ch) in CHARSET:
            out.append(ch)
            continue
        # é-like letters missing from the font: fall back to the base letter
        out.append("".join(c for c in unicodedata.normalize("NFKD", ch) if ord(c) in CHARSET))
    return re.sub(r"\s+", " ", "".join(out)).strip()


def norm(s):
    """Loose form of a title/artist for comparisons."""
    s = unicodedata.normalize("NFKC", s).casefold()
    s = re.sub(r"[\(\[【].*?[\)\]】]", " ", s)
    s = s.replace("ё", "е")
    s = re.sub(r"[^\w]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


NOISE = (r"official|video|audio|lyrics?|visuali[sz]er|music|mv|m/v|hd|hq|4k|clip|премьера|клип|"
         r"live|remaster(?:ed)?|explicit|prod\b|текст|караоке|karaoke|mood video|performance|"
         r"sped up|slowed|reverb|nightcore|8d|extended|bass boosted")
BRACKET_NOISE = re.compile(r"\s*[\(\[【「][^\)\]】」]*?(?:" + NOISE + r")[^\)\]】」]*?[\)\]】」]", re.I)
DASH_SUFFIX = re.compile(r"\s+[-–—]\s+(?:\d{4}\s+)?(?:remaster(?:ed)?|radio edit|single version|mono|stereo|"
                         r"bonus track|live|acoustic|deluxe|edit|version|original mix)\b.*$", re.I)
FEAT = re.compile(r"\s*[\(\[]?\s*\b(?:feat|ft|featuring|при уч|при участии)\b\.?.*?(?:[\)\]]|$)", re.I)


def clean_title(t):
    t = BRACKET_NOISE.sub("", t)
    t = DASH_SUFFIX.sub("", t)
    t = re.sub(r"\s*[|•｜].*$", "", t)  # "Song | Official Video"
    t = re.sub(r"\s*#\S+", "", t)       # hashtags
    return t.strip(" -–—\"'«»")


def clean_artist(a):
    a = re.sub(r"\s*-\s*Topic$", "", a, flags=re.I)
    a = re.sub(r"VEVO$", "", a)
    a = re.sub(r"\s+(?:official|music|channel|tv)$", "", a, flags=re.I)
    return a.strip()


def primary_artist(a):
    return re.split(r"\s*(?:,|&|\bx\b|×|\bfeat\.?|\bft\.?|\bи\b|\band\b)\s*", a, maxsplit=1, flags=re.I)[0].strip()


def query_variants(title, artist):
    """Guesses for (title, artist), best first. Fixes up YouTube-style titles."""
    out = []

    def add(t, a):
        t, a = t.strip(" -–—|"), a.strip(" -–—|")
        if t and (t, a) not in out:
            out.append((t, a))

    add(title, artist)
    t1, a1 = clean_title(title), clean_artist(artist)
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", t1)
    if m:  # "Artist - Title (Official Video)" uploaded by a channel
        left, right = m.group(1).strip(), clean_title(m.group(2))
        if not a1 or difflib.SequenceMatcher(None, norm(left), norm(a1)).ratio() > 0.5 or norm(a1) in norm(left) \
                or norm(left) in norm(a1) or a1 != artist:
            add(right, left)
            add(FEAT.sub("", right), primary_artist(left))
        add(right, a1)
    add(t1, a1)
    add(FEAT.sub("", t1), primary_artist(a1))
    return out


# ---------------------------------------------------------------------------------
# Lyrics: local files -> cache -> LRCLIB
# ---------------------------------------------------------------------------------
@dataclass
class Lyrics:
    kind: str                     # "sync" | "plain" | "inst" | "none"
    lines: list = field(default_factory=list)   # [(ms, text)]
    source: str = ""


TS = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
WORD_TS = re.compile(r"<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>")
OFFSET_TAG = re.compile(r"\[offset:\s*([+-]?\d+)\s*\]", re.I)


def parse_lrc(text):
    m = OFFSET_TAG.search(text)
    offset = int(m.group(1)) if m else 0
    out = []
    for raw in text.splitlines():
        s, pos, stamps = raw.strip(), 0, []
        while True:
            m = TS.match(s, pos)
            if not m:
                break
            mm, ss, frac = m.groups()
            stamps.append(int(mm) * 60000 + int(ss) * 1000 + (int(frac.ljust(3, "0")[:3]) if frac else 0))
            pos = m.end()
        line = WORD_TS.sub("", s[pos:]).strip()
        for t in stamps:
            out.append((max(0, t - offset), line))
    out.sort(key=lambda x: x[0])
    return out


def finalize(lines, dur_ms):
    """Clean text, add 'instrumental' gaps (shown as animated dots)."""
    cleaned = []
    for ms, text in lines:
        text = fit_text(text)
        if not text and (not cleaned or cleaned[-1][1] == ""):
            continue
        cleaned.append((int(ms), text))
    while cleaned and cleaned[-1][1] == "" and len(cleaned) > 1 and cleaned[-2][1] == "":
        cleaned.pop()
    if not any(t for _, t in cleaned):
        return []
    if cleaned[0][1] == "":
        cleaned[0] = (0, "")          # intro: dots from the very start
    elif cleaned[0][0] > 4000:
        cleaned.insert(0, (0, ""))
    out = []
    for i, (ms, text) in enumerate(cleaned):
        out.append((ms, text))
        if not text:
            continue
        nxt = cleaned[i + 1][0] if i + 1 < len(cleaned) else (dur_ms or 0)
        gap = nxt - ms
        if gap > 12000 and (i + 1 >= len(cleaned) or cleaned[i + 1][1] != ""):
            sing = min(max(3500, 280 * len(text.split()) + 1500), gap - 3000)
            out.append((ms + sing, ""))
    return out[:600]


def time_plain(text, dur_ms):
    """Unsynced lyrics: spread the lines over the song (a rough guess, shown with ~)."""
    rows = [fit_text(TS.sub("", l)) for l in text.splitlines()]
    rows = [r for r in rows if r]
    if not rows:
        return []
    if dur_ms and dur_ms > 30000:
        start, end = min(dur_ms * 0.10, 18000), dur_ms - min(dur_ms * 0.08, 15000)
    else:
        start, end = 8000, 8000 + 3300 * len(rows)
    weights = [len(r) + 14 for r in rows]
    t, out = start, []
    for r, w in zip(rows, weights):
        out.append((int(t), r))
        t += (end - start) * w / sum(weights)
    return [(0, "")] + out


def lyrics_from_raw(kind, raw, dur_ms, source):
    if kind == "sync":
        lines = finalize(parse_lrc(raw), dur_ms)
        if lines:
            return Lyrics("sync", lines, source)
        kind = "plain"
    if kind == "plain":
        lines = time_plain(raw, dur_ms)
        if lines:
            return Lyrics("plain", lines, source)
    if kind == "inst":
        return Lyrics("inst", [], source)
    return Lyrics("none", [], source)


def http_json(path, params, tries=3):
    url = "https://lrclib.net" + path + "?" + urllib.parse.urlencode(params)
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=12) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == tries - 1:
                raise
        time.sleep(0.8 * (attempt + 1))  # LRCLIB's search is often busy (HTTP 503)


def score(r, title, artist, dur_s):
    rt, ra, t, a = norm(r.get("trackName") or ""), norm(r.get("artistName") or ""), norm(title), norm(artist)
    if a and rt.startswith(a + " "):  # user uploads named "Artist - Title"
        rt = rt[len(a):].strip()
    st = difflib.SequenceMatcher(None, t, rt).ratio()
    if t and (t == rt or (len(t) > 4 and (t in rt or rt in t))):
        st = max(st, 0.9)
    if a:
        at, rat = set(a.split()), set(ra.split())
        sa = max(difflib.SequenceMatcher(None, a, ra).ratio(), len(at & rat) / max(1, len(at)))
    else:
        sa = 0.5
    s = 0.6 * st + 0.4 * sa
    d = r.get("duration")
    if dur_s and d:
        diff = abs(d - dur_s)
        s += 0.25 if diff <= 2 else 0.1 if diff <= 5 else -0.35 if diff > 20 else -0.1 if diff > 10 else 0
    if r.get("syncedLyrics"):
        s += 0.12
    elif r.get("plainLyrics"):
        s += 0.04
    return s


class LookupIncomplete(Exception):
    """LRCLIB was (partly) unreachable, so "not found" can't be trusted yet."""


def lrclib_lookup(variants, album, dur_s):
    """Best LRCLIB record for any of the (title, artist) guesses -> (record, guess) or (None, None)."""
    best, best_s, best_v = None, 0.0, None
    errors, ok = [], 0

    def call(path, params):
        nonlocal ok
        try:
            res = http_json(path, params)
            ok += 1
            return res
        except Exception as e:  # keep going with the other requests
            errors.append(e)
            return None

    def consider(r, v):
        nonlocal best, best_s, best_v
        s = score(r, v[0], v[1], dur_s)
        if s > best_s:
            best, best_s, best_v = r, s, v

    def usable(r):
        return r.get("syncedLyrics") or r.get("instrumental")

    for v in variants[:3]:  # 1) exact lookups: fast and reliable
        t, a = v
        if dur_s:
            p = {"track_name": t, "artist_name": a, "duration": round(dur_s)}
            if album:
                p["album_name"] = album
            hit = call("/api/get", p)
            if hit and usable(hit):
                return hit, v
            if hit:
                consider(hit, v)
        hit = call("/api/get", {"track_name": t, "artist_name": a})
        if hit:
            if usable(hit) and (not dur_s or not hit.get("duration") or abs(hit["duration"] - dur_s) <= 4):
                return hit, v
            consider(hit, v)
    if best is not None and best_s >= 0.9 and usable(best):
        return best, best_v
    seen = set()
    for v in variants[:2]:  # 2) fuzzy search (this endpoint is often busy)
        t, a = v
        for params in ({"track_name": t, "artist_name": a}, {"q": f"{a} {t}".strip()}):
            k = json.dumps(params, sort_keys=True, ensure_ascii=False)
            if k in seen:
                continue
            seen.add(k)
            for r in call("/api/search", params) or []:
                consider(r, v)
            if best_s >= 0.95:
                return best, best_v
    if best_s >= 0.62:
        return best, best_v
    if errors:
        raise LookupIncomplete(f"{len(errors)} of {len(errors) + ok} requests failed: {errors[0]}")
    return None, None


def cache_path(title, artist):
    key = hashlib.sha1(f"{norm(artist)}|{norm(title)}".encode("utf-8")).hexdigest()[:20]
    return os.path.join(CACHE_DIR, key + ".json")


def read_text_file(path):
    for enc in ("utf-8-sig", "cp1251"):
        try:
            with open(path, encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
    return ""


def find_local(variants):
    if not os.path.isdir(LYRICS_DIR):
        return None
    files = {}
    for fn in os.listdir(LYRICS_DIR):
        base, ext = os.path.splitext(fn)
        if ext.lower() in (".lrc", ".txt") and base.lower() != "readme":
            files[norm(base)] = os.path.join(LYRICS_DIR, fn)
    for t, a in variants:
        for key in (norm(f"{a} - {t}"), norm(t)):
            if key in files:
                raw = read_text_file(files[key])
                return ("sync" if TS.search(raw) else "plain"), raw, "your file " + os.path.basename(files[key])
    return None


def find_lyrics(title, artist, album, dur_ms):
    """Returns Lyrics. Runs in a worker thread (network)."""
    variants = query_variants(title, artist)
    local = find_local(variants)
    if local:
        return lyrics_from_raw(local[0], local[1], dur_ms, local[2])

    cp = cache_path(title, artist)
    try:
        with open(cp, encoding="utf-8") as f:
            c = json.load(f)
        if c["kind"] != "none" or time.time() - c.get("time", 0) < 3 * 86400:
            return lyrics_from_raw(c["kind"], c.get("raw", ""), dur_ms, c.get("source", "") + " (cached)")
    except (OSError, ValueError, KeyError):
        pass

    if dur_ms > 20 * 60 * 1000:  # a 10-hour video or a live stream, not a song
        return Lyrics("none", [], "too long to be a song")
    try:
        hit, used = lrclib_lookup(variants, album, dur_ms / 1000 if dur_ms else None)
    except Exception as e:  # network trouble: the caller retries a bit later
        log(f"   LRCLIB is busy or unreachable ({e})", C_YEL)
        return None
    if not hit:
        kind, raw, src = "none", "", "LRCLIB"
    elif hit.get("instrumental"):
        kind, raw, src = "inst", "", f"LRCLIB #{hit.get('id')}"
    elif hit.get("syncedLyrics"):
        kind, raw, src = "sync", hit["syncedLyrics"], f"LRCLIB #{hit.get('id')}"
    elif hit.get("plainLyrics"):
        kind, raw, src = "plain", hit["plainLyrics"], f"LRCLIB #{hit.get('id')}"
    else:
        kind, raw, src = "none", "", "LRCLIB"
    if used and used != (title, artist):
        src += f" as '{used[1]} - {used[0]}'"
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cp, "w", encoding="utf-8") as f:
            json.dump({"kind": kind, "raw": raw, "source": src, "time": time.time(), "title": title, "artist": artist}, f,
                      ensure_ascii=False)
    except OSError:
        pass
    return lyrics_from_raw(kind, raw, dur_ms, src)


# ---------------------------------------------------------------------------------
# Cover art -> 42x42 RGB565 + accent colour
# ---------------------------------------------------------------------------------
def pick_accent(img):
    small = img.resize((48, 48))
    q = small.quantize(colors=8)
    pal = q.getpalette()
    best, best_score = None, -1.0
    for count, idx in q.getcolors():
        r, g, b = pal[idx * 3:idx * 3 + 3]
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if v < 0.15:
            continue
        sc = (s ** 1.3) * (0.3 + v) * (count ** 0.5)
        if sc > best_score:
            best, best_score = (h, s, v), sc
    if best is None or best[1] < 0.12:
        return "9AA3B5"  # black & white cover: soft grey-blue
    h, s, v = best
    r, g, b = colorsys.hsv_to_rgb(h, min(1.0, max(s, 0.45) * 1.1), max(v, 0.75))
    return "%02X%02X%02X" % (int(r * 255), int(g * 255), int(b * 255))


def art_payload(data):
    from PIL import Image
    img = Image.open(io.BytesIO(data)).convert("RGB")
    bb = img.convert("L").point(lambda v: 255 if v > 20 else 0).getbbox()  # trim black bars
    if bb and (bb[2] - bb[0]) * (bb[3] - bb[1]) > img.width * img.height * 0.3:
        img = img.crop(bb)
    side = min(img.size)
    x0, y0 = (img.width - side) // 2, (img.height - side) // 2
    img = img.crop((x0, y0, x0 + side, y0 + side))
    px = img.resize((ART_SIZE, ART_SIZE), Image.LANCZOS).tobytes()  # RGBRGB...
    raw = b"".join(struct.pack("<H", ((px[i] & 0xF8) << 8) | ((px[i + 1] & 0xFC) << 3) | (px[i + 2] >> 3))
                   for i in range(0, len(px), 3))
    return base64.b64encode(raw).decode("ascii"), pick_accent(img), hashlib.md5(data).hexdigest()


# ---------------------------------------------------------------------------------
# What is Windows playing?
# ---------------------------------------------------------------------------------
@dataclass
class Snap:
    app: str
    title: str
    artist: str
    album: str
    status: int
    pos_ms: int
    dur_ms: int
    has_timeline: bool
    thumb: object = None

    @property
    def playing(self):
        return self.status == PLAYING


class Media:
    def __init__(self, ignore):
        self.ignore = [s.lower() for s in ignore]
        self.mgr = None

    async def init(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
        self.mgr = await M.request_async()

    def _pick(self):
        sessions = [s for s in self.mgr.get_sessions()
                    if not any(i in (s.source_app_user_model_id or "").lower() for i in self.ignore)]
        if not sessions:
            return None
        status = {id(s): int(s.get_playback_info().playback_status) for s in sessions}
        cur = self.mgr.get_current_session()
        cur = next((s for s in sessions if cur and s.source_app_user_model_id == cur.source_app_user_model_id), None)
        if cur and status[id(cur)] == PLAYING:
            return cur
        playing = [s for s in sessions if status[id(s)] == PLAYING]
        if playing:
            return playing[0]
        return cur or sessions[0]

    async def snapshot(self):
        s = self._pick()
        if s is None:
            return None
        props = await s.try_get_media_properties_async()
        info = s.get_playback_info()
        tl = s.get_timeline_properties()
        status = int(info.playback_status)
        dur_ms = int((tl.end_time - tl.start_time).total_seconds() * 1000)
        pos_ms = int((tl.position - tl.start_time).total_seconds() * 1000)
        has_tl = dur_ms > 0
        if has_tl and status == PLAYING:
            lu = tl.last_updated_time
            if lu and lu.year > 2000:
                age = (dt.datetime.now(dt.timezone.utc) - lu).total_seconds()
                if 0 <= age < 86400:
                    pos_ms += int(age * 1000 * (info.playback_rate or 1.0))
        if has_tl:
            pos_ms = max(0, min(pos_ms, dur_ms))
        app = (s.source_app_user_model_id or "").split("!")[0]          # "AppleInc.AppleMusicWin_nzyj5cx40ttqa!App"
        app = re.sub(r"(_[a-z0-9]{13}$)|(\.exe$)", "", app, flags=re.I)  # -> "AppleInc.AppleMusicWin"
        return Snap(app, props.title or "", props.artist or "", props.album_title or "", status, pos_ms, dur_ms, has_tl,
                    props.thumbnail)


async def read_thumbnail(ref):
    from winrt.windows.storage.streams import Buffer, InputStreamOptions
    stream = await ref.open_read_async()
    size = stream.size
    if not size or size > 8_000_000:
        return None
    buf = Buffer(size)
    res = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
    return bytes(memoryview(res))


class FakeMedia:
    """--test "Artist - Title": pretend a song is playing from 0:00."""

    def __init__(self, spec, dur_s):
        artist, _, title = spec.partition(" - ")
        self.artist, self.title = (artist.strip(), title.strip()) if title else ("", spec.strip())
        self.dur_ms = int(dur_s * 1000)
        self.t0 = time.monotonic()

    async def init(self):
        pass

    async def snapshot(self):
        pos = int((time.monotonic() - self.t0) * 1000)
        if pos > self.dur_ms + 3000:
            self.t0 = time.monotonic()
        return Snap("test", self.title, self.artist, "", PLAYING, min(pos, self.dur_ms), self.dur_ms, True)


# ---------------------------------------------------------------------------------
# USB serial link to the ESP32
# ---------------------------------------------------------------------------------
class Link(threading.Thread):
    def __init__(self, port, baud):
        super().__init__(daemon=True)
        self.port_arg, self.baud = port, baud
        self.ser = None
        self.inbox = queue.Queue()
        self.wlock = threading.Lock()
        self.busy_reported = set()
        self.scan_reported = False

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
                    if json.loads(line.decode("utf-8", "replace")).get("t") == "hi":
                        return True
                except ValueError:
                    pass
        return False

    def run(self):
        import serial
        while True:
            if self.ser is None:
                devs = self.candidates()
                if not devs and not self.scan_reported:
                    log("Looking for the ESP32... (plug it in with a USB data cable)", C_YEL)
                    self.scan_reported = True
                for dev in devs:
                    try:
                        s = self._open(dev)
                    except (serial.SerialException, OSError) as e:
                        if dev not in self.busy_reported:
                            log(f"{dev} is busy - close the Arduino Serial Monitor if it's open ({e.__class__.__name__})", C_YEL)
                            self.busy_reported.add(dev)
                        continue
                    try:
                        ok = self._handshake(s)
                    except (serial.SerialException, OSError):
                        ok = False
                    if ok:
                        self.ser = s
                        self.busy_reported.clear()
                        self.scan_reported = False
                        log(f"ESP32 connected on {dev}", C_GREEN)
                        self.inbox.put({"t": "hi"})
                        break
                    s.close()
                if self.ser is None:
                    time.sleep(2)
                continue
            try:
                line = self.ser.readline()
            except (serial.SerialException, OSError) as e:
                self._drop(f"ESP32 disconnected ({e.__class__.__name__})")
                continue
            if line:
                try:
                    self.inbox.put(json.loads(line.decode("utf-8", "replace")))
                except ValueError:
                    pass

    def _drop(self, why):
        with self.wlock:
            if self.ser is not None:
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
                log(why, C_YEL)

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
    up = False
    inbox = queue.Queue()

    def start(self):
        pass

    def send(self, obj):
        return False


# ---------------------------------------------------------------------------------
# Idle screen: clock + date in your language
# ---------------------------------------------------------------------------------
DAYS = {"en": "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split(),
        "ru": "Понедельник Вторник Среда Четверг Пятница Суббота Воскресенье".split(),
        "kk": "Дүйсенбі Сейсенбі Сәрсенбі Бейсенбі Жұма Сенбі Жексенбі".split()}
MONTHS = {"en": "January February March April May June July August September October November December".split(),
          "ru": "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
          "kk": "қаңтар ақпан наурыз сәуір мамыр маусым шілде тамыз қыркүйек қазан қараша желтоқсан".split()}


def system_lang():
    try:
        primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
        return {0x19: "ru", 0x3F: "kk"}.get(primary, "en")
    except Exception:
        return "en"


# ---------------------------------------------------------------------------------
# The bridge: keeps the ESP32 in sync with what's playing
# ---------------------------------------------------------------------------------
def track_id(title, artist):
    return (zlib.crc32(f"{artist}\n{title}".encode("utf-8")) & 0x7FFFFFFF) or 1


def fmt_ms(ms):
    s = max(0, ms) // 1000
    return f"{s // 60}:{s % 60:02d}"


class Bridge:
    def __init__(self, args, link, media):
        self.args, self.link, self.media = args, link, media
        self.lang = system_lang() if args.lang == "auto" else args.lang
        self.cur = None           # Snap of the current track
        self.cur_key = None
        self.cur_id = 0
        self.lyr = None           # Lyrics once known
        self.lyr_task = None
        self.lyr_retry_at = 0.0
        self.art = None           # (b64, accent, md5)
        self.art_due = 0.0
        self.art_tries = 0
        self.art_task = None
        self.prev_art_md5 = None
        self.acked = True
        self.ack_deadline = 0.0
        self.send_tries = 0
        self.resync = False
        self.last_pos_at = 0.0
        self.last_pos_sent = None
        self.last_play = None
        self.last_idle_at = 0.0
        self.paused_since = None
        self.shown_line = None
        self.fallback_t0 = None   # for players that don't report the position
        self.fallback_acc = 0
        self.lyr_attempts = 0
        self.song_offset = 0      # per-song timing fix (+/- keys), saved in cache/offsets.json
        self.keys = bool(sys.stdin) and sys.stdin.isatty()

    # -- messages ---------------------------------------------------------------
    def send_track(self):
        c = self.cur
        st = "load" if self.lyr is None else self.lyr.kind
        msg = {"t": "track", "id": self.cur_id, "ti": fit_text(c.title) or "Unknown title",
               "ar": fit_text(c.artist), "dur": c.dur_ms, "st": st}
        if self.art:
            msg["acc"] = self.art[1]
        self.link.send(msg)

    async def send_lyrics(self):
        self.send_track()
        if self.lyr.kind not in ("sync", "plain"):
            self.acked = True
            return
        batch, size, start = [], 0, 0
        for i, (ms, text) in enumerate(self.lyr.lines):
            item = [ms, text]
            b = len(json.dumps(item, ensure_ascii=False).encode("utf-8")) + 1
            if batch and size + b > 2800:
                self.link.send({"t": "lines", "id": self.cur_id, "i": start, "l": batch})
                await asyncio.sleep(0.02)  # let the ESP32 keep up
                batch, size, start = [], 0, i
            batch.append(item)
            size += b
        if batch:
            self.link.send({"t": "lines", "id": self.cur_id, "i": start, "l": batch})
        self.link.send({"t": "done", "id": self.cur_id, "n": len(self.lyr.lines)})
        self.acked = False
        self.ack_deadline = time.monotonic() + 2.5
        self.send_tries += 1

    def send_art(self):
        if self.art:
            self.link.send({"t": "art", "id": self.cur_id, "w": ART_SIZE, "h": ART_SIZE, "d": self.art[0], "acc": self.art[1]})

    def send_pos(self, pos, playing):
        self.link.send({"t": "pos", "id": self.cur_id, "ms": int(pos), "p": 1 if playing else 0, "dur": self.cur.dur_ms})
        self.last_pos_at, self.last_pos_sent, self.last_play = time.monotonic(), pos, playing

    async def full_resync(self):
        if self.cur is None:
            self.last_idle_at = 0
            return
        if self.lyr is None:
            self.send_track()
        else:
            self.send_tries = 0
            await self.send_lyrics()
        self.send_art()
        self.last_pos_at = 0

    # -- main loop ----------------------------------------------------------------
    async def run(self):
        await self.media.init()
        log(f"Watching Windows media sessions (date language: {self.lang}). Ctrl+C to quit.", C_DIM)
        if self.keys:
            log("Keys: + / - lyrics earlier / later for this song,  0 reset,  r reload lyrics", C_DIM)
        while True:
            try:
                snap = await self.media.snapshot()
            except Exception as e:
                if self.args.debug:
                    log(f"media error: {e!r}", C_RED)
                snap = None
            self.poll_keys()
            await self.handle_inbox()
            await self.step(snap)
            await asyncio.sleep(0.15)

    async def handle_inbox(self):
        while True:
            try:
                msg = self.link.inbox.get_nowait()
            except queue.Empty:
                break
            t = msg.get("t")
            if t in ("hi", "need"):
                self.resync = True
            elif t == "ok" and msg.get("id") == self.cur_id:
                self.acked = True
            elif t == "nak" and msg.get("id") == self.cur_id:
                self.ack_deadline = 0  # resend now
            elif t == "log":
                log(f"ESP32: {msg.get('m')}", C_YEL)
            elif self.args.debug:
                log(f"ESP32 -> {msg}", C_DIM)
        if self.resync and self.link.up:
            self.resync = False
            await self.full_resync()

    def go_idle(self):
        if self.cur is not None:
            log("No music playing", C_DIM)
        self.cur = self.cur_key = None
        self.cur_id = 0
        self.lyr = self.art = None
        self.shown_line = None
        now = time.monotonic()
        if now - self.last_idle_at >= 1.0:
            self.last_idle_at = now
            d = dt.datetime.now()
            self.link.send({"t": "idle", "clk": d.strftime("%H:%M"),
                            "date": f"{DAYS[self.lang][d.weekday()]}, {d.day} {MONTHS[self.lang][d.month - 1]}"})

    async def step(self, snap):
        now = time.monotonic()
        if snap is None or snap.status in (CLOSED, STOPPED) or not (snap.title or snap.artist):
            return self.go_idle()
        if snap.playing:
            self.paused_since = None
        elif self.paused_since is None:
            self.paused_since = now
        if self.paused_since and now - self.paused_since > self.args.idle_after:
            return self.go_idle()

        key = (snap.app, snap.title, snap.artist)
        if key != self.cur_key:
            self.new_track(snap, key)
        else:
            if snap.dur_ms:
                self.cur.dur_ms = snap.dur_ms  # the duration often shows up a moment later
            self.cur.thumb = snap.thumb or self.cur.thumb
        pos = self.position(snap)

        # lyrics lookup finished?
        if self.lyr_task and self.lyr_task.done():
            task, self.lyr_task = self.lyr_task, None
            if task.exception():
                log(f"   lyrics lookup failed: {task.exception()!r}", C_RED)
                tid, res = self.cur_id, None
            else:
                tid, res = task.result()
            if tid == self.cur_id:
                if res is None and self.lyr_attempts >= 3:
                    res = Lyrics("none", [], "LRCLIB busy")
                    log("   giving up for now - press r to try again", C_YEL)
                if res is None:
                    self.lyr_retry_at = now + 8
                    log("   retrying in a few seconds...", C_DIM)
                else:
                    self.lyr = res
                    self.report_lyrics()
                    self.send_tries = 0
                    await self.send_lyrics()
        if self.lyr is None and self.lyr_task is None and now >= self.lyr_retry_at:
            self.start_lookup()
        if not self.acked and now > self.ack_deadline and self.link.up:
            if self.send_tries < 4:
                await self.send_lyrics()
            else:
                self.acked = True
                log("ESP32 did not confirm the lyrics (check the USB cable)", C_YEL)

        # cover art (a moment after the track changes, when Windows has updated it)
        if self.art is None and self.art_task is None and now >= self.art_due and self.art_tries < 4 and self.cur.thumb:
            self.art_tries += 1
            self.art_task = asyncio.ensure_future(self.load_art(self.cur_id, self.cur.thumb))
        if self.art_task and self.art_task.done():
            self.art_task = None

        # playback position: twice a second, and right away on play/pause/seek
        expected = (self.last_pos_sent or 0) + ((now - self.last_pos_at) * 1000 if self.last_play else 0)
        if (snap.playing != self.last_play or now - self.last_pos_at >= 0.5 or abs(pos - expected) > 1500):
            self.send_pos(pos, snap.playing)
        self.print_line(pos)

    def new_track(self, snap, key):
        self.cur, self.cur_key = snap, key
        self.cur_id = track_id(snap.title, snap.artist)
        self.lyr, self.art = None, None
        self.lyr_retry_at = 0
        self.art_due, self.art_tries = time.monotonic() + 0.8, 0
        self.acked, self.send_tries = True, 0
        self.shown_line = None
        self.fallback_t0, self.fallback_acc = None, 0
        self.last_play = None
        self.lyr_attempts = 0
        self.song_offset = int(self.load_offsets().get(self.song_key(), 0))
        extra = "" if snap.has_timeline else f"  {C_YEL}(this player doesn't report the position; timing is estimated)"
        log(f"▶ {snap.artist or '?'} — {snap.title}  {C_DIM}[{snap.app}]{C_OFF}{extra}", C_BOLD)
        self.send_track()
        self.start_lookup()

    def start_lookup(self):
        c, tid = self.cur, self.cur_id
        self.lyr_attempts += 1

        def work():
            return tid, find_lyrics(c.title, c.artist, c.album, c.dur_ms)

        self.lyr_task = asyncio.ensure_future(asyncio.to_thread(work))

    # -- keyboard: fix the timing of the current song ---------------------------------
    def song_key(self):
        return f"{norm(self.cur.artist)}|{norm(self.cur.title)}" if self.cur else None

    def load_offsets(self):
        try:
            with open(os.path.join(CACHE_DIR, "offsets.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def nudge(self, delta):
        if not self.cur:
            return
        offsets = self.load_offsets()
        self.song_offset = 0 if delta is None else self.song_offset + delta
        if self.song_offset:
            offsets[self.song_key()] = self.song_offset
        else:
            offsets.pop(self.song_key(), None)
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(os.path.join(CACHE_DIR, "offsets.json"), "w", encoding="utf-8") as f:
                json.dump(offsets, f, ensure_ascii=False, indent=1)
        except OSError:
            pass
        how = "earlier" if self.song_offset > 0 else "later"
        log(f"   timing for this song: {abs(self.song_offset)} ms {how}" if self.song_offset else "   timing reset", C_CYAN)
        self.last_pos_at = 0  # send the corrected position right away

    def reload_lyrics(self):
        if not self.cur:
            return
        try:
            os.remove(cache_path(self.cur.title, self.cur.artist))
        except OSError:
            pass
        log("   reloading lyrics...", C_CYAN)
        self.lyr, self.lyr_task, self.lyr_attempts, self.lyr_retry_at = None, None, 0, 0
        self.shown_line = None
        self.send_track()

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
                self.nudge(None)
            elif ch in "rRкК":  # also works with the Russian keyboard layout
                self.reload_lyrics()

    def report_lyrics(self):
        k = self.lyr.kind
        if k == "sync":
            log(f"   synced lyrics, {sum(1 for _, t in self.lyr.lines if t)} lines from {self.lyr.source}", C_GREEN)
        elif k == "plain":
            log(f"   only unsynced lyrics found ({self.lyr.source}) - scrolling by estimate", C_YEL)
        elif k == "inst":
            log("   instrumental", C_CYAN)
        else:
            log("   no lyrics found (tip: add an .lrc file to the 'lyrics' folder)", C_YEL)

    async def load_art(self, tid, thumb):
        try:
            data = await read_thumbnail(thumb)
            if not data:
                return
            b64, accent, md5 = await asyncio.to_thread(art_payload, data)
        except Exception as e:
            if self.args.debug:
                log(f"art error: {e!r}", C_DIM)
            self.art_due = time.monotonic() + 1.5
            return
        if tid != self.cur_id:
            return
        if md5 == self.prev_art_md5 and self.art_tries < 3:
            self.art_due = time.monotonic() + 1.5  # still the previous song's cover
            return
        self.prev_art_md5 = md5
        self.art = (b64, accent, md5)
        self.send_art()

    def position(self, snap):
        if snap.has_timeline:
            pos = snap.pos_ms
        else:  # count time ourselves from the moment the track appeared
            now = time.monotonic()
            if snap.playing and self.fallback_t0 is None:
                self.fallback_t0 = now
            if not snap.playing and self.fallback_t0 is not None:
                self.fallback_acc += (now - self.fallback_t0) * 1000
                self.fallback_t0 = None
            pos = self.fallback_acc + ((now - self.fallback_t0) * 1000 if self.fallback_t0 else 0)
        return max(0, pos + self.args.offset + self.song_offset)

    def print_line(self, pos):
        if self.args.quiet or not self.lyr or self.lyr.kind not in ("sync", "plain"):
            return
        idx = -1
        for i, (ms, _) in enumerate(self.lyr.lines):
            if ms <= pos + 150:
                idx = i
            else:
                break
        if idx != self.shown_line:
            self.shown_line = idx
            if idx >= 0:
                text = self.lyr.lines[idx][1] or "♪ ♪ ♪"
                log(f"   {C_DIM}{fmt_ms(self.lyr.lines[idx][0])}{C_OFF}  {C_CYAN}{text}")


def main():
    ap = argparse.ArgumentParser(description="Send synced lyrics of whatever Windows is playing to the ESP32 display.")
    ap.add_argument("--port", help="COM port of the ESP32, e.g. COM7 (default: find it automatically)")
    ap.add_argument("--baud", type=int, default=921600, help="only matters for boards with a CH340/CP2102 USB chip")
    ap.add_argument("--offset", type=int, default=0, help="shift lyrics in ms; positive = earlier (default 0)")
    ap.add_argument("--ignore", action="append", default=[], metavar="APP",
                    help="ignore a media app, e.g. --ignore Telegram (can repeat)")
    ap.add_argument("--idle-after", type=int, default=300, metavar="SEC",
                    help="show the clock after being paused this long (default 300)")
    ap.add_argument("--lang", choices=["auto", "en", "ru", "kk"], default="auto", help="language of the date on the clock screen")
    ap.add_argument("--console", action="store_true", help="don't use the ESP32, just print the lyrics here")
    ap.add_argument("--test", metavar='"ARTIST - TITLE"', help="pretend this song is playing (to test the display)")
    ap.add_argument("--test-duration", type=int, default=240, metavar="SEC", help="length of the --test song (default 240)")
    ap.add_argument("--quiet", action="store_true", help="don't print every lyric line")
    ap.add_argument("--debug", action="store_true", help="print extra information")
    args = ap.parse_args()

    try:
        import serial  # noqa: F401
        import PIL  # noqa: F401
        if not args.test:
            import winrt.windows.media.control  # noqa: F401
    except ImportError as e:
        print(f"Missing Python package ({e.name}). Run:  python -m pip install -r requirements.txt")
        return 1

    link = NoLink() if args.console else Link(args.port, args.baud)
    link.start()
    media = FakeMedia(args.test, args.test_duration) if args.test else Media(args.ignore)
    log("Lyrics Display bridge started" + (" (console only)" if args.console else ""), C_BOLD)
    try:
        asyncio.run(Bridge(args, link, media).run())
    except KeyboardInterrupt:
        log("Bye!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
