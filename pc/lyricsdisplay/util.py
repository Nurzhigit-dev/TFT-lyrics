"""Paths, logging and small helpers shared by the PC app."""
import collections
import json
import os
import sys
import time

PC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("LYRICS_DISPLAY_DATA") or PC_DIR   # tests point this somewhere else
LYRICS_DIR = os.path.join(DATA_DIR, "lyrics")
CACHE_DIR = os.path.join(DATA_DIR, "cache")
WEB_DIR = os.path.join(PC_DIR, "web")
CHARSET_FILE = os.path.join(PC_DIR, "font_charset.txt")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
OFFSETS_FILE = os.path.join(CACHE_DIR, "offsets.json")
LOG_FILE = os.path.join(DATA_DIR, "bridge.log")
USER_AGENT = "LyricsDisplay-ESP32/2.0 (personal hobby project)"

# level -> ANSI colour; empty unless we write to a real console
COLORS = {}


def setup_console():
    """UTF-8 output, colours in a real console, a log file when started without one (pythonw)."""
    if sys.stdout is None:  # start_hidden.vbs runs us with pythonw: no console
        sys.stdout = sys.stderr = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if sys.stdout.isatty():
        os.system("")  # enables colours in the classic Windows console
        COLORS.update(dim="\033[2m", head="\033[1m", line="\033[36m", ok="\033[32m", warn="\033[33m",
                      error="\033[31m", off="\033[0m")


# Recent log lines, shown in the control panel. Listeners get every new line.
LOG_LINES = collections.deque(maxlen=300)
LOG_LISTENERS = []


def log(msg, level="info"):
    """level: info, dim, head, line (a lyric line), ok, warn, error."""
    stamp = time.strftime("%H:%M:%S")
    dim, off = COLORS.get("dim", ""), COLORS.get("off", "")
    print(f"{dim}{stamp}{off} {COLORS.get(level, '')}{msg}{off}", flush=True)
    entry = {"t": stamp, "m": msg.strip(), "lv": level}
    LOG_LINES.append(entry)
    for fn in list(LOG_LISTENERS):
        try:
            fn(entry)
        except Exception:
            pass


def write_json(path, data):
    """Write JSON atomically (a crash never leaves half a file behind)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def fmt_ms(ms):
    s = max(0, int(ms)) // 1000
    return f"{s // 60}:{s % 60:02d}"


def fmt_shift(ms):
    """Human wording for a lyrics shift: positive = lyrics come earlier."""
    if abs(ms) < 1:
        return "no shift"
    return f"{abs(ms) / 1000:.2f}".rstrip("0").rstrip(".") + " s " + ("earlier" if ms > 0 else "later")
