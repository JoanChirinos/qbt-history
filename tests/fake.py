"""Stand-ins for qBittorrent, so that no test needs the real one."""
import json
import threading
from http.server import BaseHTTPRequestHandler

from qbthistory.server import Server


def torrent(hash, up=0, down=0, active=0, added=5, **more):
    return {"hash": hash, "name": hash, "uploaded": up, "downloaded": down,
            "time_active": active, "added_on": added, "size": 1000, "ratio": 1.0, **more}


class FakeQbt:
    """Answers like qBittorrent. `password` makes it ask for a login first."""

    def __init__(self, torrents, password=None, rate=0):
        self.torrents, self.password, self.rate, self.logins = torrents, password, rate, 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                outer.logins += 1
                good = f"password={outer.password}" in body
                self.send_response(204 if good else 401)  # as qBittorrent 5.2 and later do
                if good:
                    self.send_header("Set-Cookie", "QBT_SID_1=yes; path=/")
                self.end_headers()

            def do_GET(self):
                if outer.password and "QBT_SID_1=yes" not in (self.headers.get("Cookie") or ""):
                    self.send_response(403)
                    self.end_headers()
                    return
                if "maindata" in self.path:
                    data = {"server_state": {"alltime_ul": 7000, "alltime_dl": 1000}}
                else:
                    for t in outer.torrents:
                        t["uploaded"] += outer.rate
                    data = outer.torrents
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

            def log_message(self, *args):
                pass

        self.server = Server(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()
