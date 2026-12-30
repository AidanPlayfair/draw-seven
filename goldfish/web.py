"""Entry point for the browser (Pyodide) version: runs a CLI command and returns its output."""

from __future__ import annotations

import contextlib
import io
import json
import shlex

from .cli import main


def _analysis(req: dict) -> str:
    from . import analysis
    out, log = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            print(json.dumps(analysis.handle(req)), file=out)
        except SystemExit as e:
            if e.code not in (0, None):
                print(e.code if isinstance(e.code, str) else f"(exit {e.code})", file=log)
        except Exception as e:
            print(f"Error: {type(e).__name__}: {e}", file=log)
    return json.dumps({"out": out.getvalue(), "log": log.getvalue()})


def handle(req: dict) -> str:
    """req: {command, deck (text), profile (TOML text, optional), args (string), json (bool)}.
    Returns JSON: {"out": stdout, "log": stderr}."""
    with open("/tmp/deck.txt", "w") as f:
        f.write(req.get("deck", ""))
    if (req.get("profile") or "").strip():
        with open("/tmp/profile.toml", "w") as f:
            f.write(req["profile"])
    from . import aireads
    aireads.apply(req.get("extra"))                   # on-device AI readings for cards the readers miss
    if req["command"] == "analysis":
        return _analysis(req)
    if req["command"] in ("llm_prompt", "llm_merge", "ai_gaps", "ai_check"):
        from . import autoprofile
        out, log = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            try:
                fn = {"llm_prompt": autoprofile.web_prompt, "llm_merge": autoprofile.web_merge,
                      "ai_gaps": aireads.gaps, "ai_check": aireads.check}[req["command"]]
                print(json.dumps(fn(req)), file=out)
            except Exception as e:
                print(f"Error: {type(e).__name__}: {e}", file=log)
        return json.dumps({"out": out.getvalue(), "log": log.getvalue()})
    argv = [req["command"], "/tmp/deck.txt"]
    prof = (req.get("profile") or "").strip()
    if prof:
        with open("/tmp/profile.toml", "w") as f:
            f.write(prof)
        argv += ["--profile", "/tmp/profile.toml"]
    if req["command"] in ("sim", "compare", "optimize", "mulligan"):
        argv += ["--workers", "1"]
    if req["command"] == "limited":
        argv = ["limited", "/tmp/deck.txt"]          # the pool; no profile
        if (req.get("ratings") or "").strip():
            with open("/tmp/ratings.csv", "w") as f:
                f.write(req["ratings"])
            argv += ["--ratings", "/tmp/ratings.csv"]
    if req.get("json") and req["command"] in ("sim", "compare", "optimize", "mulligan", "limited", "wincons", "suggest", "top16", "profile"):
        argv.append("--json")
    argv += shlex.split(req.get("args") or "")
    out, log = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(log):
        try:
            main(argv)
        except SystemExit as e:
            if e.code not in (0, None):
                print(e.code if isinstance(e.code, str) else f"(exit {e.code})", file=log)
        except Exception as e:  # show errors in the page rather than failing silently
            print(f"Error: {type(e).__name__}: {e}", file=log)
    return json.dumps({"out": out.getvalue(), "log": log.getvalue()})
