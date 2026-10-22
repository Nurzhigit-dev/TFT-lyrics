"""
What is Windows playing? Reads the System Media Transport Controls (the media flyout next
to the volume control): every player that shows up there works - Spotify, YouTube in a
browser, Yandex Music, Apple Music, VLC...
"""
import datetime as dt
import re
import time
from dataclasses import dataclass, field

# Windows media playback states
CLOSED, OPENED, CHANGING, STOPPED, PLAYING, PAUSED = range(6)
STATUS_NAMES = {CLOSED: "closed", OPENED: "opened", CHANGING: "changing", STOPPED: "stopped",
                PLAYING: "playing", PAUSED: "paused"}
LONG_MEDIA_MS = 20 * 60 * 1000   # longer than this is a video / stream / podcast, not a song

APP_NAMES = [("spotify", "Spotify"), ("msedge", "Edge"), ("chrome", "Chrome"), ("308046b0af4a39cb", "Firefox"),
             ("firefox", "Firefox"), ("opera", "Opera"), ("brave", "Brave"), ("yandexmusic", "Yandex Music"),
             ("yandex", "Yandex Browser"), ("applemusic", "Apple Music"), ("zunemusic", "Media Player"),
             ("vlc", "VLC"), ("foobar", "foobar2000"), ("aimp", "AIMP"), ("telegram", "Telegram"),
             ("discord", "Discord"), ("musicbee", "MusicBee"), ("winamp", "Winamp"), ("deezer", "Deezer"),
             ("tidal", "TIDAL"), ("soundcloud", "SoundCloud"), ("amazon", "Amazon Music"), ("claude", "Claude"),
             ("youtube", "YouTube Music"), ("vivaldi", "Vivaldi"), ("arc", "Arc")]


def friendly_app(aumid):
    low = (aumid or "").lower()
    for key, name in APP_NAMES:
        if key in low:
            return name
    app = (aumid or "").split("!")[0]                                  # "Vendor.App_8wekyb3d8bbwe!App"
    app = re.sub(r"(_[a-z0-9]{13}$)|(\.exe$)", "", app, flags=re.I)     # -> "Vendor.App"
    return app.split(".")[-1] or "Unknown player"


@dataclass
class Session:
    sid: str                  # Windows' id for the player ("Spotify.exe", "Chrome", ...)
    app: str                  # friendly name
    title: str
    artist: str
    album: str
    status: int
    pos_ms: int               # position as last reported by the player (NOT advanced to "now")
    updated: object           # when the player reported it (aware UTC datetime) or None
    dur_ms: int
    rate: float
    thumb: object = None
    can: dict = field(default_factory=dict)   # which controls the player supports
    obj: object = None        # the WinRT session, for play/pause/next/seek

    @property
    def playing(self):
        return self.status == PLAYING

    @property
    def has_timeline(self):
        return self.dur_ms > 0

    @property
    def is_song(self):
        return not self.dur_ms or self.dur_ms <= LONG_MEDIA_MS

    @property
    def key(self):
        return self.sid, self.title, self.artist

    def reported_now(self):
        """The player's position advanced to this moment (only valid right after it reported it)."""
        pos = self.pos_ms
        if self.playing and self.updated is not None and self.updated.year > 2000:
            age = (dt.datetime.now(dt.timezone.utc) - self.updated).total_seconds()
            if 0 <= age < 86400:
                pos += age * 1000 * (self.rate or 1.0)
        return pos


class Media:
    def __init__(self):
        self.mgr = None
        self.current_sid = ""     # the session Windows thinks is most relevant

    async def init(self):
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as M
        self.mgr = await M.request_async()

    async def poll(self):
        """All media sessions Windows knows about, as Session objects."""
        cur = self.mgr.get_current_session()
        self.current_sid = cur.source_app_user_model_id if cur else ""
        out = []
        for s in self.mgr.get_sessions():
            try:
                out.append(await self._read(s))
            except Exception:  # a player that just closed, etc.
                continue
        return out

    async def _read(self, s):
        props = await s.try_get_media_properties_async()
        info = s.get_playback_info()
        tl = s.get_timeline_properties()
        c = info.controls
        dur = int((tl.end_time - tl.start_time).total_seconds() * 1000)
        pos = int((tl.position - tl.start_time).total_seconds() * 1000)
        lu = tl.last_updated_time
        sid = s.source_app_user_model_id or ""
        return Session(sid, friendly_app(sid), props.title or "", props.artist or "", props.album_title or "",
                       int(info.playback_status), max(0, pos), lu, max(0, dur), float(info.playback_rate or 1.0),
                       props.thumbnail,
                       {"toggle": bool(c.is_play_pause_toggle_enabled or c.is_play_enabled or c.is_pause_enabled),
                        "next": bool(c.is_next_enabled), "prev": bool(c.is_previous_enabled),
                        "seek": bool(c.is_playback_position_enabled)}, s)

    # -- remote control -----------------------------------------------------------------
    @staticmethod
    async def control(sess, cmd, ms=0):
        s = sess.obj if sess else None
        if s is None:
            return False
        if cmd == "toggle":
            return bool(await s.try_toggle_play_pause_async())
        if cmd == "play":
            return bool(await s.try_play_async())
        if cmd == "pause":
            return bool(await s.try_pause_async())
        if cmd == "next":
            return bool(await s.try_skip_next_async())
        if cmd == "prev":
            return bool(await s.try_skip_previous_async())
        if cmd == "seek":
            tl = s.get_timeline_properties()
            start_ticks = int(tl.start_time.total_seconds() * 10_000_000)
            return bool(await s.try_change_playback_position_async(start_ticks + int(ms) * 10_000))
        return False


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
    """--test "Artist - Title": pretend a song is playing from 0:00 (the control panel can pause / seek it)."""

    def __init__(self, spec, dur_s):
        artist, _, title = spec.partition(" - ")
        self.artist, self.title = (artist.strip(), title.strip()) if title else ("", spec.strip())
        self.dur_ms = int(dur_s * 1000)
        self.pos0, self.t0, self.playing = 0, time.monotonic(), True
        self.current_sid = "test"

    async def init(self):
        pass

    def _pos(self):
        p = self.pos0 + ((time.monotonic() - self.t0) * 1000 if self.playing else 0)
        if p > self.dur_ms + 3000:
            self.pos0, self.t0, p = 0, time.monotonic(), 0
        return int(min(p, self.dur_ms))

    async def poll(self):
        now = dt.datetime.now(dt.timezone.utc)
        return [Session("test", "Test", self.title, self.artist, "", PLAYING if self.playing else PAUSED,
                        self._pos(), now, self.dur_ms, 1.0, "demo",
                        {"toggle": True, "next": False, "prev": False, "seek": True}, self)]

    async def control(self, sess, cmd, ms=0):
        pos = self._pos()
        if cmd in ("toggle", "play", "pause"):
            self.playing = (not self.playing) if cmd == "toggle" else cmd == "play"
            self.pos0, self.t0 = pos, time.monotonic()
        elif cmd == "seek":
            self.pos0, self.t0 = int(ms), time.monotonic()
        else:
            return False
        return True


# ---------------------------------------------------------------------------------
# Which session to follow
# ---------------------------------------------------------------------------------
class Chooser:
    """Picks the session to show lyrics for.

    - Plays beat pauses; among several playing ones, the one you most recently started or
      skipped a song in wins, and the one we already follow wins ties (no flip-flopping).
    - When the followed player pauses, we stay on it instead of jumping to some other paused one.
    - Videos longer than 20 minutes (screensavers, streams, podcasts) are skipped unless you
      turn that off, so a "10 hours of rain" video in another tab can't steal the screen.
    - `follow` pins one player; `ignore` hides players.
    """

    def __init__(self):
        self.active = {}          # sid -> monotonic time it started playing / changed song
        self.last = {}            # sid -> (key, playing) from the previous poll

    def note(self, sessions):
        now = time.monotonic()
        seen = set()
        for s in sessions:
            seen.add(s.sid)
            prev = self.last.get(s.sid)
            if prev is None:
                self.active[s.sid] = now if s.playing else 0.0
            elif s.playing and (not prev[1] or prev[0] != s.key):
                self.active[s.sid] = now
            self.last[s.sid] = (s.key, s.playing)
        for sid in list(self.last):
            if sid not in seen:
                self.last.pop(sid, None)
                self.active.pop(sid, None)

    @staticmethod
    def usable(s, follow, ignore, skip_long):
        if not (s.title or s.artist):
            return False
        low = (s.sid + " " + s.app).lower()
        if any(i and i.lower() in low for i in ignore):
            return False
        if follow and follow != "auto" and s.sid != follow:
            return False
        return not (skip_long and not s.is_song)

    def choose(self, sessions, following_sid, windows_sid, follow="auto", ignore=(), skip_long=True):
        self.note(sessions)
        cands = [s for s in sessions if self.usable(s, follow, ignore, skip_long)]
        if not cands:
            return None
        playing = [s for s in cands if s.playing]
        if playing:
            return max(playing, key=lambda s: (self.active.get(s.sid, 0.0), s.sid == following_sid,
                                               s.sid == windows_sid))
        for s in cands:  # nothing plays: stay with what we show (paused)
            if s.sid == following_sid:
                return s
        for s in cands:
            if s.sid == windows_sid:
                return s
        return cands[0]


# ---------------------------------------------------------------------------------
# Playback position
# ---------------------------------------------------------------------------------
class PositionClock:
    """Where the followed song is right now, in ms.

    Players report their position only now and then (on play / pause / seek, some every
    second, some almost never). Between reports we run our own clock. The important part:
    when a player pauses or resumes WITHOUT sending a new report, we freeze / continue our
    own estimate instead of trusting the stale report (that used to make the lyrics jump
    ahead by however long the song had been paused).
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.sig = None           # (pos, updated) of the last report we used
        self.anchor = 0.0         # position at `at`
        self.at = time.monotonic()
        self.playing = False
        self.rate = 1.0
        self.dur = 0

    def now(self):
        p = self.anchor + ((time.monotonic() - self.at) * 1000 * self.rate if self.playing else 0)
        if self.dur:
            p = min(p, self.dur)
        return max(0.0, p)

    def set(self, ms):
        self.anchor, self.at = float(ms), time.monotonic()

    def update(self, s):
        """Feed a fresh Session. Returns True when the position jumped (seek, new report far off)."""
        before = self.now()
        t = time.monotonic()
        rate = s.rate if s.rate and s.rate > 0 else 1.0
        jumped = False
        if s.has_timeline:
            sig = (s.pos_ms, s.updated)
            if sig != self.sig:            # the player told us something new
                first = self.sig is None
                self.sig = sig
                rep = s.reported_now()
                jumped = not first and abs(rep - before) > 1500
                self.anchor, self.at = rep, t
            elif s.playing != self.playing or rate != self.rate:
                self.anchor, self.at = before, t
        elif s.playing != self.playing:    # no timeline at all: only our own clock
            self.anchor, self.at = before, t
        self.playing, self.rate, self.dur = s.playing, rate, s.dur_ms
        return jumped
