"""Settings, saved in pc/settings.json. Changed from the control panel (or by editing the file)."""
import copy

from .util import SETTINGS_FILE, read_json, write_json

DISPLAY_DEFAULTS = {
    "theme": "dark",         # dark: black, cover on the right | white: white, a turning record on the left
    "layout": "full",        # full: picture + lyrics | lyrics: lyrics only
    "size": "normal",        # normal | large (lyrics font)
    "karaoke": True,         # words appear as they're sung (else the whole line at once)
    "idle": "clock",         # nothing playing: clock | off (black)
    "rotation": 1,           # 1 | 3 (upside down)
    "invert": False,         # colours look like a photo negative -> True
    "bgr": False,            # red and blue swapped -> True
    "clock24": True,
}
DEFAULTS = {
    "global_offset_ms": 0,   # every song: positive = lyrics earlier (Bluetooth headphones: try -200)
    "follow": "auto",        # "auto" or the id of one player to follow
    "ignore": [],            # players to ignore (part of the name is enough, e.g. "Telegram")
    "skip_long": True,       # ignore videos longer than 20 minutes (screensavers, streams, podcasts)
    "idle_after_s": 120,     # paused this long -> the screen shows the clock
    "date_lang": "auto",     # auto | en | ru | kk
    "button": True,          # BOOT button: click play/pause, double-click next, hold: screen off
    "panel_opened": False,   # the control panel opens by itself the very first time
    "display": DISPLAY_DEFAULTS,
}
CHOICES = {
    "date_lang": ("auto", "en", "ru", "kk"),
    "theme": ("dark", "white"),
    "layout": ("full", "lyrics"),
    "size": ("normal", "large"),
    "idle": ("clock", "off"),
    "rotation": (1, 3),
}
LIMITS = {"global_offset_ms": (-30000, 30000), "idle_after_s": (5, 24 * 3600)}
OLD_THEMES = ("cover", "gradient", "black")   # the backgrounds before firmware 4: now the dark style


def _coerce(key, value, default):
    if isinstance(default, bool):
        value = bool(value)
    elif isinstance(default, int):
        value = int(round(float(value)))
        lo, hi = LIMITS.get(key, (-10 ** 9, 10 ** 9))
        value = max(lo, min(hi, value))
    elif isinstance(default, list):
        value = [str(v).strip() for v in value if str(v).strip()][:30]
    else:
        value = str(value)
    if key in CHOICES and value not in CHOICES[key]:
        raise ValueError(f"{key} must be one of {CHOICES[key]}")
    return value


class Settings:
    def __init__(self, path=SETTINGS_FILE):
        self.path = path
        self.data = copy.deepcopy(DEFAULTS)
        saved = read_json(path, {})
        if not isinstance(saved, dict):
            return
        for key, value in saved.items():   # one at a time: a bad value only loses itself
            if key == "display" and isinstance(value, dict):
                items = [{"display": {k: "dark" if k == "theme" and v in OLD_THEMES else v}} for k, v in value.items()]
            else:
                items = [{key: value}]
            for item in items:
                try:
                    self.update(item, save=False)
                except (ValueError, TypeError):
                    pass

    def __getitem__(self, key):
        return self.data[key]

    @property
    def display(self):
        return self.data["display"]

    def update(self, patch, save=True):
        """Apply {key: value} (and {"display": {...}}); returns the set of keys that changed."""
        changed = set()
        for key, value in patch.items():
            if key == "display" and isinstance(value, dict):
                for k, v in value.items():
                    if k in DISPLAY_DEFAULTS:
                        v = _coerce(k, v, DISPLAY_DEFAULTS[k])
                        if self.data["display"][k] != v:
                            self.data["display"][k] = v
                            changed.add("display." + k)
            elif key in DEFAULTS and key != "display":
                v = _coerce(key, value, DEFAULTS[key])
                if self.data[key] != v:
                    self.data[key] = v
                    changed.add(key)
        if changed and save:
            self.save()
        return changed

    def save(self):
        try:
            write_json(self.path, self.data)
        except OSError:
            pass
