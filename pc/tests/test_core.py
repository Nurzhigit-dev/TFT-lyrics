"""
Checks for the parts that are easy to get subtly wrong. Run from the pc folder:

    python -m unittest discover tests
"""
import asyncio
import datetime as dt
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("LYRICS_DISPLAY_DATA", tempfile.mkdtemp(prefix="lyrics-test-"))  # never touch real data

from lyricsdisplay import media  # noqa: E402
from lyricsdisplay.lyrics import finalize, parse_lrc, sing_end, time_plain, to_lrc  # noqa: E402
from lyricsdisplay.media import PAUSED, PLAYING, Chooser, PositionClock, Session  # noqa: E402
from lyricsdisplay.text import display_names, query_variants  # noqa: E402

UTC = dt.timezone.utc


def sess(sid="Spotify.exe", title="Song", artist="Artist", status=PLAYING, pos=0, updated=None, dur=200_000):
    return Session(sid, media.friendly_app(sid), title, artist, "", status, pos, updated, dur, 1.0)


class FakeTime:
    """Drives time.monotonic() and the 'now' the clock compares SMTC timestamps with."""

    def __init__(self):
        self.t = 1000.0
        self.wall = dt.datetime(2026, 10, 22, 12, 0, 0, tzinfo=UTC)

    def advance(self, s):
        self.t += s
        self.wall += dt.timedelta(seconds=s)


class PositionClockTest(unittest.TestCase):
    def setUp(self):
        self.ft = FakeTime()
        p1 = mock.patch.object(media.time, "monotonic", lambda: self.ft.t)
        p2 = mock.patch.object(media.dt, "datetime", wraps=dt.datetime)
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        p1.start()
        dtm = p2.start()
        dtm.now = lambda tz=None: self.ft.wall

    def test_pause_and_resume_without_new_report_does_not_jump(self):
        """The bug that made lyrics run ahead: the player reports once, then pauses/resumes silently."""
        c = PositionClock()
        report = (10_000, self.ft.wall)           # "at 10.0 s" reported right now
        c.update(sess(pos=report[0], updated=report[1]))
        self.ft.advance(5)                         # plays 5 s
        self.assertAlmostEqual(c.now(), 15_000, delta=1)
        c.update(sess(status=PAUSED, pos=report[0], updated=report[1]))   # paused, stale report
        self.ft.advance(30)                        # paused for 30 s
        c.update(sess(status=PAUSED, pos=report[0], updated=report[1]))
        self.assertAlmostEqual(c.now(), 15_000, delta=1)
        c.update(sess(status=PLAYING, pos=report[0], updated=report[1]))  # resumed, still the old report
        self.ft.advance(2)
        c.update(sess(status=PLAYING, pos=report[0], updated=report[1]))
        self.assertAlmostEqual(c.now(), 17_000, delta=1)   # the old code said 47 s here

    def test_new_report_wins_and_seek_is_a_jump(self):
        c = PositionClock()
        c.update(sess(pos=0, updated=self.ft.wall))
        self.ft.advance(3)
        self.assertFalse(c.update(sess(pos=3_050, updated=self.ft.wall)))   # small correction
        self.assertAlmostEqual(c.now(), 3_050, delta=1)
        self.assertTrue(c.update(sess(pos=60_000, updated=self.ft.wall)))   # seek
        self.assertAlmostEqual(c.now(), 60_000, delta=1)

    def test_report_age_is_added_while_playing(self):
        c = PositionClock()
        c.update(sess(pos=20_000, updated=self.ft.wall - dt.timedelta(seconds=4)))
        self.assertAlmostEqual(c.now(), 24_000, delta=1)


class ChooserTest(unittest.TestCase):
    def test_long_video_never_steals_the_screen(self):
        ch = Chooser()
        screensaver = sess("Chrome", "Blue Contour Lines – 10 Hours", "Hypno", dur=36_000_000)
        music = sess("Spotify.exe", "505", "Arctic Monkeys", status=PAUSED)
        # Windows says Chrome is "current" and it's playing; the music is paused
        self.assertIs(ch.choose([screensaver, music], None, "Chrome"), music)

    def test_stays_on_paused_song_instead_of_jumping(self):
        ch = Chooser()
        a = sess("Spotify.exe", "A")
        b = sess("Chrome", "B", status=PAUSED)
        self.assertIs(ch.choose([a, b], None, "Chrome"), a)
        a.status = PAUSED
        self.assertIs(ch.choose([a, b], "Spotify.exe", "Chrome"), a)

    def test_most_recently_started_player_wins(self):
        ch = Chooser()
        a = sess("Spotify.exe", "A")
        b = sess("Chrome", "B", status=PAUSED)
        ch.choose([a, b], None, "Spotify.exe")
        time.sleep(0.01)
        b.status = PLAYING                   # you started a video while Spotify plays
        self.assertIs(ch.choose([a, b], "Spotify.exe", "Spotify.exe"), b)

    def test_follow_and_ignore(self):
        ch = Chooser()
        a, b = sess("Spotify.exe", "A"), sess("Chrome", "B")
        self.assertIs(ch.choose([a, b], None, "", follow="Chrome"), b)
        self.assertIs(ch.choose([a, b], None, "", ignore=["spotify"]), b)
        self.assertIsNone(ch.choose([a], None, "", ignore=["Spotify"]))


class LyricsTest(unittest.TestCase):
    def test_parse_lrc(self):
        lines = parse_lrc("[ar:x]\n[00:01.50]One\n[00:03.20][00:10.00]Two\n[offset:500]\n<00:04.00>")
        self.assertEqual(lines, [(1000, "One"), (2700, "Two"), (9500, "Two")])

    def test_finalize_adds_intro_gap_and_end_times(self):
        out = finalize(parse_lrc("[00:08.00]Hello there\n[00:11.00]Second line\n"), 60_000)
        self.assertEqual(out[0][:2], (0, ""))
        ms, text, end = out[1]
        self.assertEqual((ms, text), (8000, "Hello there"))
        self.assertTrue(ms < end <= 11_000)
        self.assertEqual(end, sing_end(8000, "Hello there", 11_000))

    def test_long_pause_gets_dots(self):
        out = finalize([(5000, "Line"), (40_000, "Later")], 60_000)
        self.assertIn("", [t for _, t, _ in out[1:]])

    def test_plain_lyrics_spread_and_no_fill(self):
        out = time_plain("a\nb\nc", 180_000)
        self.assertEqual(out[0][1], "")
        self.assertTrue(all(end == ms for ms, text, end in out[1:]))
        self.assertEqual(len(out), 4)

    def test_to_lrc_round_trip(self):
        lines = [(1230, "x", 0), (61_000, "y", 0)]
        self.assertEqual(parse_lrc(to_lrc(lines)), [(1230, "x"), (61000, "y")])


class TextTest(unittest.TestCase):
    def test_youtube_titles(self):
        self.assertEqual(display_names("Arctic Monkeys - 505 (Official Video)", "ArcticMonkeysVEVO"),
                         ("505", "Arctic Monkeys"))
        self.assertEqual(display_names("Believer", "Imagine Dragons"), ("Believer", "Imagine Dragons"))
        self.assertEqual(display_names("Hold On - Remix", "Some Artist"), ("Hold On - Remix", "Some Artist"))
        self.assertIn(("505", "Arctic Monkeys"), query_variants("Arctic Monkeys - 505 (Official Video)", "ArcticMonkeysVEVO"))


class ProtocolTest(unittest.TestCase):
    def test_acked_send_and_done(self):
        from lyricsdisplay.device import Device, FakeLink

        async def run():
            loop = asyncio.get_running_loop()
            got = []
            dev = Device(loop, got.append, lambda up: None)
            link = FakeLink(dev.from_link, dev.state_from_link)
            dev.link = link
            link.start()
            for _ in range(100):
                if dev.up:
                    break
                await asyncio.sleep(0.01)
            self.assertTrue(dev.v2)
            self.assertTrue(await dev.send_acked({"t": "lines", "id": 7, "i": 0, "l": [[0, "a", 10]]}))
            fut = dev.expect_done(7)
            dev.send({"t": "done", "id": 7, "n": 1})
            self.assertTrue(await asyncio.wait_for(fut, 1))
            fut = dev.expect_done(7)
            dev.send({"t": "done", "id": 7, "n": 5})   # it only has 0 lines now -> nak
            self.assertFalse(await asyncio.wait_for(fut, 1))

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
