"""HTTP helpers for the API benchmark. Reads PERF_URL and PERF_KEY_FILE."""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.parse
from pathlib import Path
from typing import Any

URL = urllib.parse.urlsplit(os.environ.get("PERF_URL", "http://127.0.0.1:48000"))
KEY = Path(os.environ["PERF_KEY_FILE"]).read_text().strip()


class Client:
    def __init__(self, token: str) -> None:
        self.headers = {"Authorization": f"Bearer {token}"}

    def send(
        self,
        method: str,
        path: str,
        body: Any = None,
        form: dict[str, str] | None = None,
    ) -> tuple[float, int, bytes]:
        """One request on its own connection: seconds, status, body."""
        headers = dict(self.headers)
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body)
            headers["Content-Type"] = "application/json"
        conn = http.client.HTTPConnection(URL.hostname or "", URL.port, timeout=120)
        try:
            start = time.perf_counter()
            conn.request(method, path, data, headers)
            answer = conn.getresponse()
            content = answer.read()
            return time.perf_counter() - start, answer.status, content
        finally:
            conn.close()

    def json(self, method: str, path: str, body: Any = None) -> Any:
        _, status, content = self.send(method, path, body)
        if status >= 300:
            raise SystemExit(f"{method} {path}: {status} {content[:500]!r}")
        return json.loads(content)


def admin() -> Client:
    return Client(Client(KEY).json("POST", "/auth/token")["access_token"])


def member() -> Client:
    """A user ``perf-member`` with the ``member`` role, signed in afresh."""
    boss = admin()
    users = {u["name"] for u in boss.json("GET", "/auth/users")}
    password = "perf-member-password"
    if "perf-member" not in users:
        invited = boss.json(
            "POST", "/auth/users", {"name": "perf-member", "role": "member"}
        )
        signed = Client("").json(
            "POST", "/auth/login", {"code": invited["code"], "password": password}
        )
    else:
        signed = Client("").json(
            "POST", "/auth/login", {"name": "perf-member", "password": password}
        )
    return Client(signed["access_token"])
