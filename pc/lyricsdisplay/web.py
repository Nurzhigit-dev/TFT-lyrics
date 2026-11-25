"""
The control panel's web server: a tiny HTTP server (standard library only).

  GET  /                 the panel (pc/web/)
  GET  /api/state        everything the panel shows, as JSON
  GET  /api/lyrics       the current song's lyric lines
  GET  /api/events       live updates (Server-Sent Events: "state", "lyrics", "log")
  GET  /api/art          the current cover image
  POST /api/do           {"action": ..., ...} - see App.do()

It only answers on this PC (localhost) unless started with --lan. Requests that come from
other web sites are refused, so a random page you visit can't skip your songs.
"""
import asyncio
import json
import os
import socket
from urllib.parse import parse_qs, urlsplit

from .util import PC_DIR, WEB_DIR, log

STATIC = {"/": ("index.html", "text/html; charset=utf-8"),
          "/index.html": ("index.html", "text/html; charset=utf-8"),
          "/app.js": ("app.js", "text/javascript; charset=utf-8"),
          "/app.css": ("app.css", "text/css; charset=utf-8"),
          "/favicon.svg": ("favicon.svg", "image/svg+xml"),
          "/rose.png": ("rose.png", "image/png")}
# The panel shows lyrics in the same font as the ESP32 screen (tools/fonts, next to the pc folder).
FONT_DIR = os.path.join(os.path.dirname(PC_DIR), "tools", "fonts")
FONTS = {"/fonts/NotoSans-SemiBold.ttf", "/fonts/NotoSans-Medium.ttf", "/fonts/NotoSans-Regular.ttf"}
REASONS = {200: "OK", 204: "No Content", 400: "Bad Request", 403: "Forbidden", 404: "Not Found",
           405: "Method Not Allowed", 413: "Payload Too Large", 500: "Internal Server Error"}


def lan_ip():
    """This PC's address on the home network (no packets are actually sent)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.168.0.1", 9))
            return s.getsockname()[0]
    except OSError:
        return ""


class Web:
    def __init__(self, app, port, lan=False):
        self.app, self.port, self.lan = app, port, lan
        self.server = None
        self.clients = set()
        self.allowed = {f"localhost:{port}", f"127.0.0.1:{port}", f"[::1]:{port}"}
        self.ip = lan_ip() if lan else ""
        if self.ip:
            self.allowed.add(f"{self.ip}:{port}")
            self.allowed.add(f"{socket.gethostname().lower()}:{port}")

    @property
    def url(self):
        return f"http://localhost:{self.port}"

    @property
    def lan_url(self):
        return f"http://{self.ip}:{self.port}" if self.ip else ""

    async def start(self):
        try:
            self.server = await asyncio.start_server(self._client, "0.0.0.0" if self.lan else "127.0.0.1", self.port)
            return True
        except OSError as e:
            log(f"Control panel: port {self.port} is busy ({e.strerror}). Another copy of this app running?", "warn")
            return False

    # -- live updates -------------------------------------------------------------------
    def broadcast(self, event, data):
        if not self.clients:
            return
        frame = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n".encode()
        for w in list(self.clients):
            try:
                if w.transport.is_closing() or w.transport.get_write_buffer_size() > 2_000_000:
                    raise ConnectionError
                w.write(frame)
            except Exception:
                self.clients.discard(w)
                try:
                    w.close()
                except Exception:
                    pass

    # -- HTTP -------------------------------------------------------------------------
    async def _client(self, reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 15)
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
            writer.close()
            return
        try:
            lines = head.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
        except ValueError:
            await self._send(writer, 400, b"bad request")
            return
        if not self._trusted(headers):
            await self._send(writer, 403, b"forbidden")
            return
        url = urlsplit(target)
        try:
            if method == "GET":
                await self._get(writer, url.path, parse_qs(url.query))
            elif method == "POST" and url.path == "/api/do":
                await self._post(reader, writer, headers)
            else:
                await self._send(writer, 405, b"method not allowed")
        except (ConnectionError, asyncio.IncompleteReadError):
            writer.close()
        except Exception as e:  # never let a panel request crash the app
            log(f"control panel error: {e!r}", "error")
            try:
                await self._json(writer, {"ok": False, "error": str(e)}, 500)
            except Exception:
                writer.close()

    def _trusted(self, headers):
        host = headers.get("host", "").lower()
        if host not in self.allowed:
            return False  # e.g. DNS rebinding: some site pretending to be "localhost"
        origin = headers.get("origin")
        if origin and origin != "null":
            return urlsplit(origin).netloc.lower() in self.allowed
        return True

    async def _get(self, writer, path, query):
        if path in STATIC:
            name, ctype = STATIC[path]
            try:
                with open(os.path.join(WEB_DIR, name), "rb") as f:
                    body = f.read()
            except OSError:
                await self._send(writer, 404, b"not found")
                return
            await self._send(writer, 200, body, ctype)
        elif path in FONTS:
            try:
                with open(os.path.join(FONT_DIR, path.rsplit("/", 1)[1]), "rb") as f:
                    body = f.read()
            except OSError:
                await self._send(writer, 404, b"not found")
                return
            await self._send(writer, 200, body, "font/ttf", cache=True)
        elif path == "/api/state":
            await self._json(writer, self.app.state())
        elif path == "/api/lyrics":
            await self._json(writer, self.app.lyrics_state())
        elif path == "/api/art":
            art = self.app.art_for_panel()
            if art:
                await self._send(writer, 200, art.data, art.mime, cache=True)
            else:
                await self._send(writer, 404, b"no cover")
        elif path == "/api/events":
            await self._events(writer)
        else:
            await self._send(writer, 404, b"not found")

    async def _post(self, reader, writer, headers):
        if not headers.get("content-type", "").startswith("application/json"):
            await self._send(writer, 403, b"json only")  # forms from other sites can't send json without asking
            return
        n = int(headers.get("content-length", "0") or 0)
        if n > 2_000_000:
            await self._send(writer, 413, b"too big")
            return
        body = await reader.readexactly(n) if n else b"{}"
        try:
            req = json.loads(body.decode("utf-8"))
            action = str(req.pop("action"))
        except (ValueError, KeyError, AttributeError):
            await self._send(writer, 400, b"bad json")
            return
        result = await self.app.do(action, req)
        await self._json(writer, result if isinstance(result, dict) else {"ok": bool(result)})

    async def _events(self, writer):
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream; charset=utf-8\r\n"
                     b"Cache-Control: no-cache\r\nConnection: keep-alive\r\nX-Accel-Buffering: no\r\n\r\n"
                     b"retry: 1500\n\n")
        await writer.drain()
        self.clients.add(writer)
        self.broadcast_to(writer, "state", self.app.state())
        self.broadcast_to(writer, "lyrics", self.app.lyrics_state())
        self.broadcast_to(writer, "logs", self.app.log_state())
        try:
            while not writer.transport.is_closing():
                await asyncio.sleep(15)
                writer.write(b": keep-alive\n\n")
                await writer.drain()
        except Exception:
            pass
        finally:
            self.clients.discard(writer)
            try:
                writer.close()
            except Exception:
                pass

    def broadcast_to(self, writer, event, data):
        writer.write(f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n".encode())

    async def _json(self, writer, obj, code=200):
        await self._send(writer, code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    async def _send(self, writer, code, body, ctype="text/plain; charset=utf-8", cache=False):
        head = (f"HTTP/1.1 {code} {REASONS.get(code, '')}\r\nContent-Type: {ctype}\r\nContent-Length: {len(body)}\r\n"
                f"Cache-Control: {'max-age=3600' if cache else 'no-store'}\r\nX-Content-Type-Options: nosniff\r\n"
                f"Connection: close\r\n\r\n")
        writer.write(head.encode("latin-1") + body)
        try:
            await writer.drain()
        finally:
            writer.close()
