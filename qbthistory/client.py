"""Talks to qBittorrent's Web API."""
import http.cookiejar
import json
import urllib.error
import urllib.parse
import urllib.request


class QBittorrent:
    def __init__(self, url, user=None, password=None, api_key=None):
        self.url = url.rstrip("/")
        self.user, self.password, self.api_key = user, password, api_key
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def _request(self, path, form=None):
        headers = {"Referer": self.url}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        data = urllib.parse.urlencode(form).encode() if form else None
        req = urllib.request.Request(self.url + path, data, headers)
        with self.opener.open(req, timeout=20) as r:
            return r.read()

    def all_time(self):
        state = json.loads(self._request("/api/v2/sync/maindata"))["server_state"]
        return state["alltime_ul"], state["alltime_dl"]

    def torrents(self):
        try:
            return json.loads(self._request("/api/v2/torrents/info"))
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403):
                raise
            if self.api_key or not self.user:
                raise PermissionError(
                    "qBittorrent refused access. Turn on 'Bypass authentication for clients "
                    "on localhost' in its Web UI options, or set QBT_API_KEY, or QBT_USER "
                    "and QBT_PASS.") from None
        # Success is 200 "Ok." before 5.2 and 204 after, so just try the real call again.
        try:
            self._request("/api/v2/auth/login",
                          {"username": self.user, "password": self.password or ""})
            return json.loads(self._request("/api/v2/torrents/info"))
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403):
                raise
            raise PermissionError("qBittorrent rejected QBT_USER / QBT_PASS.") from None
