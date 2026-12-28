"""Entry point for the browser (Pyodide) version: runs a CLI command and returns its output."""

from __future__ import annotations

import contextlib
import io
import shlex

from .cli import main


def handle(req: dict) -> str:
    """req: {command, deck (text), profile (TOML text, optional), args (string)}"""
    with open("/tmp/deck.txt", "w") as f:
        f.write(req.get("deck", ""))
    argv = [req["command"], "/tmp/deck.txt"]
    prof = (req.get("profile") or "").strip()
    if prof:
        with open("/tmp/profile.toml", "w") as f:
            f.write(prof)
        argv += ["--profile", "/tmp/profile.toml"]
    if req["command"] in ("sim", "compare"):
        argv += ["--workers", "1"]
    argv += shlex.split(req.get("args") or "")
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        try:
            main(argv)
        except SystemExit as e:
            if e.code not in (0, None):
                print(e.code if isinstance(e.code, str) else f"(exit {e.code})")
        except Exception as e:  # show errors in the page rather than failing silently
            print(f"Error: {type(e).__name__}: {e}")
    return out.getvalue()
