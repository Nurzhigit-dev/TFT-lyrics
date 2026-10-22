"""
Lyrics Display - PC side.

Finds out what Windows is playing (Spotify, YouTube / YouTube Music in a browser,
Yandex Music, Apple Music, ... anything that shows up in the Windows media
overlay), downloads synced lyrics from LRCLIB (https://lrclib.net - free, no
account needed), streams them to the ESP32 over the USB cable and runs the
control panel at http://localhost:8765.

    start.bat                                        normal use (double-click)
    python lyrics_bridge.py --console                no ESP32: show the lyrics here
    python lyrics_bridge.py --test "Artist - Song"   pretend that song is playing
    python lyrics_bridge.py --help                   all options

Your own lyrics: put "Artist - Title.lrc" (or .txt) into the "lyrics" folder next
to this file, or paste them in the control panel. Those win over anything downloaded.
"""
import argparse
import asyncio
import sys

from lyricsdisplay.util import log, setup_console


def main():
    ap = argparse.ArgumentParser(description="Send synced lyrics of whatever Windows is playing to the ESP32 display.")
    ap.add_argument("--port", help="COM port of the ESP32, e.g. COM7 (default: find it automatically)")
    ap.add_argument("--baud", type=int, default=921600, help="only matters for boards with a CH340/CP2102 USB chip")
    ap.add_argument("--offset", type=int, default=0,
                    help="shift all lyrics in ms; positive = earlier (better: the control panel's setting)")
    ap.add_argument("--ignore", action="append", default=[], metavar="APP",
                    help="ignore a media app, e.g. --ignore Telegram (can repeat)")
    ap.add_argument("--web-port", type=int, default=8765, help="port of the control panel (default 8765)")
    ap.add_argument("--lan", action="store_true", help="let phones / other PCs on your network open the control panel")
    ap.add_argument("--no-web", action="store_true", help="don't start the control panel")
    ap.add_argument("--no-browser", action="store_true", help="never open the control panel by itself")
    ap.add_argument("--console", action="store_true", help="don't use the ESP32, just print the lyrics here")
    ap.add_argument("--fake-device", action="store_true", help="pretend an ESP32 is connected (to try the panel)")
    ap.add_argument("--test", metavar='"ARTIST - TITLE"', help="pretend this song is playing (to test the display)")
    ap.add_argument("--test-duration", type=int, default=240, metavar="SEC", help="length of the --test song (default 240)")
    ap.add_argument("--quiet", action="store_true", help="don't print every lyric line")
    ap.add_argument("--debug", action="store_true", help="print extra information")
    # from the first version; these now live in the control panel
    ap.add_argument("--lang", choices=["auto", "en", "ru", "kk"], help=argparse.SUPPRESS)
    ap.add_argument("--idle-after", type=int, metavar="SEC", help=argparse.SUPPRESS)
    args = ap.parse_args()

    setup_console()
    try:
        import serial  # noqa: F401
        import PIL  # noqa: F401
        if not args.test:
            import winrt.windows.media.control  # noqa: F401
            import winrt.windows.storage.streams  # noqa: F401
    except ImportError as e:
        print(f"Missing Python package ({e.name}). Run:  python -m pip install -r requirements.txt")
        return 1

    from lyricsdisplay import VERSION
    from lyricsdisplay.app import App
    log(f"Lyrics Display {VERSION}" + (" (console only)" if args.console else ""), "head")
    try:
        asyncio.run(App(args).run())
    except KeyboardInterrupt:
        log("Bye!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
