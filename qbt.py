"""qBittorrenti Web API: seemendatava torrenti liigutamine (setLocation), et fail ei jääks lukku ega topelt.

Seadistus: qBittorrentis Web UI sisse, soovitatavalt "Bypass authentication for clients on localhost".
Keskkonnamuutujad: QBT_URL (vaikimisi http://127.0.0.1:8080), valikuliselt QBT_USER ja QBT_PASS.
Parooli ei logita.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8080"
MOVE_TIMEOUT = 1800  # suur fail teisele kettale võib võtta minuteid


class QbtError(Exception):
    pass


def _norm(p: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(p)))


class Client:
    def __init__(self) -> None:
        self.base = os.environ.get("QBT_URL", DEFAULT_URL).rstrip("/")
        # Referer on vajalik qBittorrenti CSRF-kaitse jaoks
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.opener.addheaders = [("Referer", self.base)]
        user, pw = os.environ.get("QBT_USER"), os.environ.get("QBT_PASS")
        if user and pw:
            if self._post("auth/login", username=user, password=pw).strip() != "Ok.":
                raise QbtError("sisselogimine ebaõnnestus (QBT_USER/QBT_PASS)")

    def _post(self, method: str, **data: str) -> str:
        try:
            body = urllib.parse.urlencode(data).encode()
            with self.opener.open(f"{self.base}/api/v2/{method}", body, timeout=15) as r:
                return r.read().decode("utf-8")
        except (urllib.error.URLError, OSError) as e:
            raise QbtError(f"{method}: {e}") from e

    def info(self, torrent_id: str) -> dict:
        items = json.loads(self._post("torrents/info", hashes=torrent_id))
        if not items:
            raise QbtError(f"torrentit {torrent_id} ei leitud")
        return items[0]

    def set_location(self, torrent_id: str, dest: Path) -> dict:
        """Liigutab torrenti dest kausta ja ootab, kuni qBittorrent on liigutamise lõpetanud."""
        self._post("torrents/setLocation", hashes=torrent_id, location=str(dest))
        deadline = time.monotonic() + MOVE_TIMEOUT
        while time.monotonic() < deadline:
            t = self.info(torrent_id)
            if _norm(t["save_path"]) == _norm(dest) and t.get("state") != "moving":
                return t
            time.sleep(2)
        raise QbtError("liigutamine ei lõppenud õigel ajal")
