"""Text clean-up: only send characters the ESP32 font can draw, and fix up YouTube-style titles."""
import difflib
import re
import unicodedata

from .util import CHARSET_FILE


def load_charset():
    try:
        with open(CHARSET_FILE, encoding="utf-8") as f:
            return {int(tok, 16) for line in f if not line.startswith("#") for tok in line.split()}
    except OSError:
        return set(range(0x20, 0x7F)) | set(range(0xA0, 0x180)) | set(range(0x400, 0x500))


CHARSET = load_charset()
REPLACE = {"\t": " ", " ": " ", " ": " ", " ": " ", "​": "", "‌": "", "‍": "",
           "‎": "", "‏": "", "﻿": "", "−": "-", "´": "'", "`": "'", "ʼ": "'"}


def fit_text(s):
    """Normalise a string and drop / simplify characters the display can't show."""
    out = []
    for ch in unicodedata.normalize("NFC", s or ""):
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
    s = unicodedata.normalize("NFKC", s or "").casefold()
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


def youtube_split(title, artist):
    """'Artist - Song (Official Video)' uploaded by a channel -> ('Song', 'Artist'), otherwise None."""
    t1, a1 = clean_title(title), clean_artist(artist)
    m = re.match(r"^(.+?)\s+[-–—]\s+(.+)$", t1)
    if not m:
        return None
    left, right = m.group(1).strip(), clean_title(m.group(2))
    if not a1 or difflib.SequenceMatcher(None, norm(left), norm(a1)).ratio() > 0.5 or norm(a1) in norm(left) \
            or norm(left) in norm(a1) or a1 != artist:
        return right, left
    return None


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
    if m:
        split = youtube_split(title, artist)
        if split:
            add(*split)
            add(FEAT.sub("", split[0]), primary_artist(split[1]))
        add(clean_title(m.group(2)), a1)
    add(t1, a1)
    add(FEAT.sub("", t1), primary_artist(a1))
    return out


def display_names(title, artist):
    """What to show on the screen: "505" by "Arctic Monkeys" rather than
    "Arctic Monkeys - 505 (Official Video)" by "ArcticMonkeysVEVO"."""
    t, a = youtube_split(title, artist) or (clean_title(title), clean_artist(artist))
    return (t or title).strip(), (a or artist).strip()
