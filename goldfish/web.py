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


def _json_cmd(fn, req) -> str:
    out, log = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
        try:
            print(json.dumps(fn(req)), file=out)
        except SystemExit as e:
            if e.code not in (0, None):
                print(e.code if isinstance(e.code, str) else f"(exit {e.code})", file=log)
        except Exception as e:
            print(f"Error: {type(e).__name__}: {e}", file=log)
    return json.dumps({"out": out.getvalue(), "log": log.getvalue()})


_COPLAY = {}


def _coplay():
    import os
    from . import deckai
    if "c" not in _COPLAY:
        p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "coplay.json")
        data = None
        if os.path.exists(p):
            data = json.load(open(p))
        elif os.environ.get("GOLDFISH_SITE"):            # web page: fetched the first time advice runs
            try:
                from .net import fetch_json
                data = fetch_json(os.environ["GOLDFISH_SITE"] + "data/coplay.json")
            except Exception:
                data = None
        _COPLAY["c"] = deckai.CoPlay(data=data) if data else None
    return _COPLAY["c"]


def _advice(req: dict) -> dict:
    """Deck-specific gaps, fills and cuts (goldfish/deckai.py)."""
    from . import cli, deckai
    from .suggest import edhrec_cards, fetch_edhrec
    args = cli.build_parser().parse_args(["wincons", "/tmp/deck.txt"])
    deck = cli._load(args)
    db = cli._db(args)
    db.ensure(list(deck.main) + list(deck.commanders), prices=bool(req.get("budget")))
    br = req.get("bracket")
    br = int(br) if str(br or "").isdigit() else None
    v = deckai.DeckView(deck.commanders, dict(deck.main), db, br)
    edh = {}
    if deck.commanders:
        try:
            edh = edhrec_cards(fetch_edhrec(deck.commanders))
            db.ensure(list(edh), prices=bool(req.get("budget")))
        except Exception:
            edh = {}
    budget = float(req["budget"]) if req.get("budget") else None
    protect = set()
    try:                                              # every card in a winning line the simulator knows
        pargs = cli.build_parser().parse_args(["sim", "/tmp/deck.txt", "--workers", "1"] + shlex.split(req.get("args") or "")
                                              + (["--profile", "/tmp/profile.toml"] if (req.get("profile") or "").strip() else []))
        prof = cli._profile(pargs, deck)
        prof.kits += cli._extra_kits(pargs, deck, prof, db)
        sim = cli._sim_for(deck, prof, db, prof.mulligans, args=pargs)
        names = set(deck.main) | set(deck.commanders)

        def walk(x, depth=0):
            if depth > 6:
                return
            if isinstance(x, str):
                if x in names:
                    protect.add(x)
            elif isinstance(x, dict):
                for k, val in x.items():
                    walk(k, depth + 1)
                    walk(val, depth + 1)
            elif isinstance(x, (list, tuple, set, frozenset)):
                for y in x:
                    walk(y, depth + 1)
            elif hasattr(x, "__dict__"):
                walk(vars(x), depth + 1)
        skip = {"keep_if_any", "bottom_first", "rocks", "draw", "reducers", "land_drops", "untappers", "tutors"}
        walk({k: val for k, val in vars(sim.p).items() if k not in skip})
        from . import battle
        win_keys = ("drain", "attack_drain", "burn", "pinger", "slug", "hit_drain", "death_drain", "etb_drain", "token_drain",
                    "landfall_drain", "creature_etb_power", "damage_mult", "double_loss", "clone", "poison", "extra_combat", "mill")
        from .engines import etb_drain
        from .profile import read_drains
        walk(getattr(sim, "_clones", None))
        for n in names:
            c = db.get(n)
            if not c or c.is_land:
                continue
            if any(battle.read(c).get(k) for k in win_keys) or read_drains(c, n in deck.commanders) or etb_drain(c):
                protect.add(n)
    except BaseException as e:
        print(f"(couldn't read the winning lines to protect them: {type(e).__name__}: {e})")
    res = deckai.advise(v, db, edh, _coplay(), budget, search=lambda q: db.search(q, limit=60),
                        nogc=bool(req.get("nogc")), protect=protect, values=req.get("values"))
    res["system"] = deckai.SYSTEM
    return res


def _hand(req: dict) -> dict:
    """Keep or mulligan a seven (dealt at random unless req["hand"] lists the cards)."""
    from . import cli, handcheck
    argv = ["sim", "/tmp/deck.txt", "--workers", "1"]
    if (req.get("profile") or "").strip():
        argv += ["--profile", "/tmp/profile.toml"]
    argv += shlex.split(req.get("args") or "")
    args = cli.build_parser().parse_args(argv)
    deck = cli._load(args)
    prof = cli._profile(args, deck)
    db = cli._db(args)
    prof.kits += cli._extra_kits(args, deck, prof, db)
    sim = cli._sim_for(deck, prof, db, prof.mulligans, args=args)
    return handcheck.check(sim, req.get("hand") or None, int(req.get("games") or 200), req.get("seed"))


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
    if req["command"] in ("advice", "hand"):
        return _json_cmd(_advice if req["command"] == "advice" else _hand, req)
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
