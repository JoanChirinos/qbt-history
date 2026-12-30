"""The local web server: the page and the data behind it."""
import json
import os
import secrets
import socketserver
import time
import urllib.parse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .insights import insights
from .live import LIVE_SPAN
from .storage import connect
from .views import DETAILS, RANGES, details, view

HERE = Path(__file__).resolve().parent
STATIC = {"/": ("index.html", "text/html"),
          "/insights": ("insights.html", "text/html"),
          "/static/style.css": ("style.css", "text/css"),
          "/static/common.js": ("common.js", "text/javascript"),
          "/static/insights.js": ("insights.js", "text/javascript"),
          "/static/app.js": ("app.js", "text/javascript")}


def make_handler(db_path, port, live, token=None, on_stop=None):
    def db_size():
        return sum(f.stat().st_size for f in (db_path, Path(f"{db_path}-wal")) if f.exists())

    class Handler(BaseHTTPRequestHandler):
        def local(self):
            # Only answer to local names, so other websites can't read this through DNS tricks.
            if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return True
            self.reply(403, "text/plain", b"Forbidden")

        def do_POST(self):
            # --stop sends the secret from this run's .run file, so nothing else can stop us.
            if not self.local():
                return
            sent = self.headers.get("X-Token", "")
            if self.path != "/api/stop" or not token or not secrets.compare_digest(sent, token):
                return self.reply(403, "text/plain", b"Forbidden")
            self.reply(200, "text/plain", b"Stopping")
            on_stop()

        def do_GET(self):
            if not self.local():
                return
            url = urllib.parse.urlparse(self.path)
            if url.path in STATIC:
                # Read from disk each time, so page edits show up on refresh.
                name, ctype = STATIC[url.path]
                try:
                    body = (HERE / "static" / name).read_bytes()
                except OSError:
                    return self.reply(404, "text/plain", f"Missing static/{name}".encode())
                return self.reply(200, ctype + "; charset=utf-8", body)
            if url.path == "/api/summary":
                return self.reply_json(live.summary())
            if url.path == "/api/insights":
                with closing(connect(db_path)) as db:
                    return self.reply_json(insights(db, int(time.time())))
            if url.path == "/api/view":
                data = self.view(dict(urllib.parse.parse_qsl(url.query)), time.time())
                if not data:
                    return self.reply(400, "text/plain", b"Unknown time range")
                return self.reply_json({**data, "summary": live.summary(), "dbBytes": db_size()})
            self.reply(404, "text/plain", b"Not found")

        def view(self, query, now):
            last, detail, window = query.get("last"), query.get("detail", "auto"), None
            if last == "live" and (detail == "auto" or DETAILS.get(detail, 0) <= 60):
                # Straight from memory, because the database is up to a minute behind.
                step = DETAILS.get(detail, DETAILS["10s"])
                return {**live.view(now, step), "detail": detail if detail in DETAILS else "auto",
                        "cannot": details(now - LIVE_SPAN, now, 0)}
            if last not in RANGES:
                try:
                    window = int(query["from"]), int(query["to"])
                except (KeyError, ValueError):
                    return None
                if not 0 < window[0] < window[1] or window[0] >= now or window[1] > 1e11:
                    return None
                last = None
            with closing(connect(db_path)) as db:
                return view(db, int(now), last, window, detail)

        def reply_json(self, data):
            self.reply(200, "application/json", json.dumps(data, separators=(",", ":")).encode())

        def reply(self, code, ctype, body):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows this would allow two copies at once

    def server_bind(self):
        # The usual version also looks up this computer's network name, which we don't use and
        # which can take half a minute on a Mac.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
