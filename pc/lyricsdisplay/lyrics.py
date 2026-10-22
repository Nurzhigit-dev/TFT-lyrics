"""
Lyrics: your own files (pc/lyrics) -> cache (pc/cache) -> LRCLIB (https://lrclib.net, free, no account).

A song's lyrics end up as a list of (start_ms, text, end_ms):
  text == ""      an instrumental gap (the screen shows animated dots)
  end_ms          our guess of when the singer finishes the line (drives the karaoke fill)
"""
import difflib
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from .text import fit_text, norm, query_variants
from .util import CACHE_DIR, LYRICS_DIR, USER_AGENT, log, read_json, write_json


@dataclass
class Lyrics:
    kind: str                     # "sync" | "plain" | "inst" | "none"
    lines: list = field(default_factory=list)   # [(ms, text, end_ms)]
    source: str = ""              # human-readable origin, shown in the log / control panel
    raw: str = ""                 # the LRC or plain text it was made from
    origin: str = "auto"          # "file": pc/lyrics, "pinned": chosen in the control panel, "auto": LRCLIB
    path: str = ""                # the file, for origin == "file"
    lrclib_id: int = 0

    @property
    def has_lines(self):
        return self.kind in ("sync", "plain") and bool(self.lines)


# ---------------------------------------------------------------------------------
# LRC parsing and timing
# ---------------------------------------------------------------------------------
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


def sing_end(ms, text, nxt):
    """When the singer probably finishes a line: ~110 ms per character, but never past
    92% of the time until the next line (which is where most lines really end)."""
    natural = max(0, nxt - ms)
    guess = min(110 * len(text), natural * 0.92)
    return int(ms + max(guess, min(700, natural)))


def finalize(lines, dur_ms):
    """Clean text, add 'instrumental' gaps (shown as animated dots) and line end times."""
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
    out = out[:600]
    timed = []
    for i, (ms, text) in enumerate(out):
        nxt = out[i + 1][0] if i + 1 < len(out) else max(dur_ms or 0, ms + 5000)
        timed.append((ms, text, sing_end(ms, text, nxt) if text else nxt))
    return timed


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
    t, out = start, [(0, "", int(start))]
    for r, w in zip(rows, weights):
        out.append((int(t), r, int(t)))   # end == start: no karaoke fill for guessed timing
        t += (end - start) * w / sum(weights)
    return out[:600]


def lyrics_from_raw(kind, raw, dur_ms, source, **extra):
    if kind == "sync":
        lines = finalize(parse_lrc(raw), dur_ms)
        if lines:
            return Lyrics("sync", lines, source, raw, **extra)
        kind = "plain"
    if kind == "plain":
        lines = time_plain(raw, dur_ms)
        if lines:
            return Lyrics("plain", lines, source, raw, **extra)
    if kind == "inst":
        return Lyrics("inst", [], source, raw, **extra)
    return Lyrics("none", [], source, raw, **extra)


def to_lrc(lines):
    """[(ms, text, ...)] -> LRC text."""
    out = []
    for item in lines:
        ms, text = item[0], item[1]
        out.append(f"[{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000 // 10:02d}] {text}".rstrip())
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------------
# LRCLIB
# ---------------------------------------------------------------------------------
class LookupIncomplete(Exception):
    """LRCLIB was (partly) unreachable, so "not found" can't be trusted yet."""


def http_json(path, params=None, tries=3, timeout=12):
    url = "https://lrclib.net" + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as r:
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


def record_kind(rec):
    if not rec:
        return "none", ""
    if rec.get("instrumental"):
        return "inst", ""
    if rec.get("syncedLyrics"):
        return "sync", rec["syncedLyrics"]
    if rec.get("plainLyrics"):
        return "plain", rec["plainLyrics"]
    return "none", ""


def search_candidates(title, artist, dur_ms, q=None):
    """LRCLIB records that might be this song, best first (for "choose other lyrics")."""
    dur_s = dur_ms / 1000 if dur_ms else None
    variants = query_variants(title, artist) or [(title, artist)]
    queries = [{"q": q}] if q else []
    if not q:
        for t, a in variants[:2]:
            queries += [{"track_name": t, "artist_name": a}, {"q": f"{a} {t}".strip()}]
    found, errors = {}, []
    for params in queries:
        try:
            for r in http_json("/api/search", params) or []:
                found.setdefault(r.get("id"), r)
        except Exception as e:
            errors.append(e)
        if len(found) >= 40:
            break
    if not found and errors:
        raise LookupIncomplete(f"LRCLIB search failed: {errors[0]}")
    t, a = variants[1] if len(variants) > 1 else variants[0]
    out = []
    for r in found.values():
        kind, raw = record_kind(r)
        preview = [l for l in (TS.sub("", x).strip() for x in raw.splitlines()) if l][:3]
        out.append({"id": r.get("id"), "title": r.get("trackName") or "", "artist": r.get("artistName") or "",
                    "album": r.get("albumName") or "", "dur": r.get("duration") or 0, "kind": kind,
                    "score": round(score(r, t, a, dur_s), 3), "preview": preview})
    out.sort(key=lambda c: -c["score"])
    return out[:30]


# ---------------------------------------------------------------------------------
# Cache and your own files
# ---------------------------------------------------------------------------------
def song_key(title, artist):
    return f"{norm(artist)}|{norm(title)}"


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
        except OSError:
            return ""
    return ""


def local_files():
    files = {}
    if os.path.isdir(LYRICS_DIR):
        for fn in os.listdir(LYRICS_DIR):
            base, ext = os.path.splitext(fn)
            if ext.lower() in (".lrc", ".txt") and base.lower() != "readme":
                files[norm(base)] = os.path.join(LYRICS_DIR, fn)
    return files


def find_local(variants):
    files = local_files()
    for t, a in variants:
        for key in (norm(f"{a} - {t}"), norm(t)):
            if key in files:
                return files[key]
    return None


def local_name(title, artist):
    """File name for lyrics you save from the control panel."""
    name = f"{artist} - {title}" if artist else title
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")
    return os.path.join(LYRICS_DIR, (name or "lyrics")[:120] + ".lrc")


def find_lyrics(title, artist, album, dur_ms):
    """Returns Lyrics, or None when LRCLIB couldn't be reached (try again later). Runs in a worker thread."""
    variants = query_variants(title, artist)
    path = find_local(variants)
    if path:
        raw = read_text_file(path)
        kind = "sync" if TS.search(raw) else "plain"
        return lyrics_from_raw(kind, raw, dur_ms, "your file " + os.path.basename(path), origin="file", path=path)

    cp = cache_path(title, artist)
    c = read_json(cp)
    if isinstance(c, dict) and "kind" in c:
        if c.get("pinned"):
            return lyrics_from_raw(c["kind"], c.get("raw", ""), dur_ms, c.get("source", "") + " (your choice)",
                                   origin="pinned", lrclib_id=c.get("lrclib_id", 0))
        if c["kind"] != "none" or time.time() - c.get("time", 0) < 3 * 86400:
            return lyrics_from_raw(c["kind"], c.get("raw", ""), dur_ms, c.get("source", "") + " (cached)",
                                   lrclib_id=c.get("lrclib_id", 0))

    if dur_ms > 20 * 60 * 1000:  # a 10-hour video or a live stream, not a song
        return Lyrics("none", [], "too long to be a song")
    try:
        hit, used = lrclib_lookup(variants, album, dur_ms / 1000 if dur_ms else None)
    except Exception as e:  # network trouble: the caller retries a bit later
        log(f"   LRCLIB is busy or unreachable ({e})", "warn")
        return None
    kind, raw = record_kind(hit)
    src = f"LRCLIB #{hit.get('id')}" if hit else "LRCLIB"
    if used and used != (title, artist):
        src += f" as '{used[1]} - {used[0]}'"
    rid = (hit or {}).get("id") or 0
    try:
        write_json(cp, {"kind": kind, "raw": raw, "source": src, "time": time.time(), "title": title,
                        "artist": artist, "lrclib_id": rid})
    except OSError:
        pass
    return lyrics_from_raw(kind, raw, dur_ms, src, lrclib_id=rid)


def pin_record(title, artist, rec_id):
    """Use this LRCLIB record for the song from now on (chosen in the control panel)."""
    rec = http_json(f"/api/get/{int(rec_id)}")
    if not rec:
        raise LookupIncomplete("that LRCLIB entry doesn't exist any more")
    kind, raw = record_kind(rec)
    write_json(cache_path(title, artist), {
        "kind": kind, "raw": raw, "time": time.time(), "title": title, "artist": artist, "pinned": True,
        "lrclib_id": rec.get("id"), "source": f"LRCLIB #{rec.get('id')} '{rec.get('artistName')} - {rec.get('trackName')}'"})


def pin_none(title, artist):
    """"This song has no lyrics" (stops the screen from showing wrong ones)."""
    write_json(cache_path(title, artist), {"kind": "none", "raw": "", "time": time.time(), "title": title,
                                           "artist": artist, "pinned": True, "source": "marked as no lyrics"})


def forget(title, artist):
    """Drop the cached / chosen lyrics so the next lookup starts from scratch."""
    try:
        os.remove(cache_path(title, artist))
    except OSError:
        pass


def save_local(title, artist, text, path=None):
    path = path or local_name(title, artist)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text.strip() + "\n")
    return path
