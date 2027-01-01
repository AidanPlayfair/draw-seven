"""The Rust build of the rules engine (engine/ in the repo), used when it's available.

It is a line-by-line port of this package and plays the same games: with the same seed every game ends the same
way (tools/engine_parity.py checks this), about 15-40 times faster. Natively it's the `engine` binary built with
`cargo build --release --manifest-path engine/Cargo.toml`; in the browser it's the WebAssembly build the page
loads as `self.drawSevenEngine`. Set GOLDFISH_ENGINE=python to always use the Python engine."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter

from . import carddata
from .run import EngineResult

ROOT = carddata.ROOT
BIN = os.environ.get("GOLDFISH_ENGINE_BIN") or os.path.join(ROOT, "engine", "target", "release", "engine")


def _js():
    if sys.platform != "emscripten":
        return None
    try:
        import js                                             # noqa: PLC0415  (Pyodide)
        eng = getattr(js, "drawSevenEngine", None)
        return eng if eng else None
    except Exception:                                         # noqa: BLE001
        return None


def available() -> bool:
    if os.environ.get("GOLDFISH_ENGINE", "").lower() == "python":
        return False
    return _js() is not None or os.path.exists(BIN)


def _card_json(c) -> dict:
    return {"name": c.name, "type_line": c.type_line or "", "mana_cost": c.mana_cost or "", "power": c.power,
            "toughness": c.toughness, "keywords": list(c.keywords or []), "produced": list(c.produced or [])}


def _combos_json(combos) -> list:
    out = []
    for c in combos or []:
        if not c:
            continue
        out.append([sorted(x) if isinstance(x, (set, list, tuple, frozenset)) else x for x in c])
    return out


def _scripts_for(names) -> dict:
    """Script texts for these cards (the browser has no files: the Python side already fetched the shards)."""
    out = {}
    for n in set(names):
        t = carddata.script_text(n)
        if t:
            out[carddata.norm(n)] = t
    return out


def _tokens_json() -> str:
    carddata._load_tokens()
    return json.dumps(carddata._TOK)


def run_games(deck, commanders=(), games=100, turns=8, seed=1, opponents=3, life=40, on_play=True, draw_first=False,
              combos=None, time_limit=None, logs=0, cards=None, search=True, progress=None, disruption=0.0, priors=None,
              game_seconds=None, keep_all=False, force_mull=0, keep_rule=None, per_game=False) -> EngineResult:
    cfg = {"deck": list(deck), "commanders": list(commanders), "games": games, "turns": turns, "seed": seed,
           "opponents": opponents, "life": life, "on_play": on_play, "draw_first": draw_first,
           "combos": _combos_json(combos), "search": search, "disruption": disruption or 0.0, "priors": priors or {},
           "logs": logs, "cards": {n: _card_json(c) for n, c in (cards or {}).items() if c is not None}}
    if keep_all:
        cfg["keep_all"] = True
    if force_mull:
        cfg["force_mull"] = int(force_mull)
    if keep_rule:
        cfg["keep_rule"] = {k: int(v) for k, v in keep_rule.items()}
    if per_game:
        cfg["per_game"] = True
    if time_limit:
        cfg["time_limit"] = time_limit
    if game_seconds:
        cfg["game_seconds"] = game_seconds
    t0 = time.time()
    eng = _js()
    if eng is not None:
        names = list(deck) + list(commanders)
        raw = str(eng.run(json.dumps(cfg), json.dumps(_scripts_for(names)), _tokens_json()))
    else:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(cfg, f)
        try:
            r = subprocess.run([BIN, f.name, ROOT], capture_output=True, text=True)
        finally:
            os.unlink(f.name)
        if r.returncode != 0:
            raise RuntimeError("rules engine (rust) failed: " + r.stderr[-500:])
        raw = r.stdout
    d = json.loads(raw)
    if d.get("error"):
        raise RuntimeError(d["error"])
    res = EngineResult(games=d["games"], turns=d["turns"])
    res.wins_by_turn = d["wins_by_turn"]
    res.damage_by_turn = d["damage_by_turn"]
    res.progress_by_turn = d["progress_by_turn"]
    res.how = Counter(d.get("how") or {})
    res.unsupported = {k: set(v) for k, v in (d.get("unsupported") or {}).items()}
    res.losses = d.get("losses", 0)
    res.seconds = time.time() - t0
    res.logs = d.get("logs") or []
    res.stall = d.get("stall") or {}
    res.dead = dict(sorted((d.get("dead") or {}).items(), key=lambda kv: (-kv[1], kv[0])))
    res.per_game = d.get("per_game") or []
    res.engine = "rust"
    if progress:
        progress(res.games, games)
    return res
