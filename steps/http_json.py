"""Tiny JSON-over-HTTPS helper (stdlib only, like minimax_client)."""
from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request

_SSL_CTX = ssl.create_default_context()


class HttpError(Exception):
    def __init__(self, status: int, body: str, headers: dict | None = None):
        super().__init__(f"HTTP {status}")
        self.status = status
        self.body = body
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}

    def json(self) -> dict:
        """Error payload as a dict. Google sometimes wraps it in a one-item list."""
        try:
            data = json.loads(self.body)
        except ValueError:
            return {}
        if isinstance(data, list):
            data = data[0] if data else {}
        return data if isinstance(data, dict) else {}


def request_json(
    url: str,
    *,
    payload: dict | None = None,
    headers: dict | None = None,
    timeout: float = 60,
):
    """GET, or POST when there is a payload. Raises HttpError on a non-2xx answer."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    head = {"Accept": "application/json", **(headers or {})}
    if data is not None:
        head["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=head)
    try:
        with urllib.request.urlopen(req, context=_SSL_CTX, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.read().decode("utf-8", "replace"), dict(e.headers)) from None
