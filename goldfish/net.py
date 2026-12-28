"""Tiny HTTP helpers (standard library only)."""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request

IN_BROWSER = sys.platform == "emscripten"      # running under Pyodide (the web page)

USER_AGENT = "edh-goldfish/0.1 (deck goldfish simulator)"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


class FetchError(RuntimeError):
    pass


def _fetch_browser(url: str, data: bytes | None, headers: dict | None) -> bytes:
    """Synchronous XMLHttpRequest (we run inside a Web Worker, where that's allowed)."""
    import js  # type: ignore
    xhr = js.XMLHttpRequest.new()
    xhr.open("POST" if data is not None else "GET", url, False)
    for k, v in (headers or {}).items():
        if k.lower() not in ("user-agent",):
            xhr.setRequestHeader(k, v)
    try:
        xhr.send(data.decode() if data is not None else None)
    except Exception as e:  # network error or blocked by CORS
        raise FetchError(f"{url} -> blocked by the browser (CORS) or offline") from e
    if xhr.status == 0:
        raise FetchError(f"{url} -> blocked by the browser (CORS) or offline")
    if xhr.status >= 400:
        raise FetchError(f"{url} -> HTTP {xhr.status}")
    return str(xhr.responseText).encode("utf-8")


def fetch(url: str, data: bytes | None = None, headers: dict | None = None,
          browser: bool = False, retries: int = 3, timeout: int = 30) -> bytes:
    if IN_BROWSER:
        return _fetch_browser(url, data, headers)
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
