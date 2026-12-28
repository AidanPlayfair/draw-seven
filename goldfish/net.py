"""Tiny HTTP helpers (standard library only)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

USER_AGENT = "edh-goldfish/0.1 (deck goldfish simulator)"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class FetchError(RuntimeError):
    pass


def fetch(url: str, data: bytes | None = None, headers: dict | None = None,
          browser: bool = False, retries: int = 3, timeout: int = 30) -> bytes:
    hdrs = {"User-Agent": BROWSER_UA if browser else USER_AGENT, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    last = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 429 or 500 <= e.code < 600:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise FetchError(f"{url} -> HTTP {e.code}") from e
        except urllib.error.URLError as e:
            last = e
            time.sleep(1.0 * (attempt + 1))
    raise FetchError(f"{url} -> {last}")


def fetch_json(url: str, payload: dict | None = None, **kw):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    headers.update(kw.pop("headers", {}) or {})
    return json.loads(fetch(url, data=data, headers=headers, **kw))


def fetch_text(url: str, **kw) -> str:
    return fetch(url, **kw).decode("utf-8", errors="replace")
