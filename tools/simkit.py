"""Small helpers for running the simulator from tools: a deck as text, a goldfish result, a fixed-hand test."""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from goldfish import cli  # noqa: E402

TMP = os.environ.get("SIMKIT_TMP", "/tmp/simkit")


def deck_file(commanders: list[str], cards: dict[str, int], tag: str = "") -> str:
    os.makedirs(TMP, exist_ok=True)
    body = "Commander\n" + "".join(f"1 {c}\n" for c in commanders) + "\nDeck\n" + "".join(f"{q} {n}\n" for n, q in sorted(cards.items()))
    h = hashlib.md5(body.encode()).hexdigest()[:12]
    path = os.path.join(TMP, f"{tag}{h}.txt")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(body)
    return path


def summarise(res: dict) -> dict:
    bt = res.get("by_turn") or []
    fw = {int(k): v for k, v in (res.get("first_win") or {}).items()}
    t8 = bt[7] if len(bt) >= 8 else (bt[-1] if bt else 0.0)
    g = res.get("games") or 1
    # mean finishing turn with losses counted as turn 11 (so slower and never-winning both score worse)
    won = sum(fw.values())
    mean = (sum(t * w for t, w in fw.items()) + 11 * max(0, g - won)) / g
    return {"t8": round(t8, 4), "mean_turn": round(mean, 3), "games": g}


def goldfish(commanders, cards, games: int = 400, seed: int = 7, turns: int = 10) -> dict | None:
    path = deck_file(commanders, cards)
    args = cli.build_parser().parse_args(["sim", path, "--json", "--turns", str(turns), "--games", str(games), "--seed", str(seed),
                                          "--workers", "1", "--auto-wincons"])
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            args.fn(args)
        except SystemExit:
            return None
        except Exception:                                        # noqa: BLE001  network hiccup
            return None
    try:
        return summarise(json.loads(out.getvalue().strip().splitlines()[-1])["result"])
    except Exception:                                            # noqa: BLE001
        return None


def build_sim(commanders, cards, turns: int = 10):
    """The Simulator object for a deck (for fixed-hand tests)."""
    path = deck_file(commanders, cards)
    args = cli.build_parser().parse_args(["sim", path, "--json", "--turns", str(turns), "--workers", "1", "--auto-wincons"])
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        deck = cli._load(args)
        prof = cli._profile(args, deck)
        prof.max_turn = turns
        db = cli._db(args)
        prof.kits += cli._extra_kits(args, deck, prof, db)
        if not any(not k.engine for k in prof.kits) and not prof.thresholds:
            return None
        return cli._sim_for(deck, prof, db, prof.mulligans, args=args)


def hand_value(sim, hand: list[str], games: int = 300, seed: int = 11) -> float:
    """Mean finishing turn (losses = 11) when this exact 7 is kept."""
    rng = random.Random(seed)
    idx_by_name: dict[str, list[int]] = {}
    for i, n in enumerate(sim.cards):
        idx_by_name.setdefault(n, []).append(i)
    take = []
    for n in hand:
        pool = [i for i in idx_by_name.get(n, []) if i not in take]
        if not pool:
            return float("nan")
        take.append(pool[0])
    rest = [i for i in range(len(sim.cards)) if i not in take]
    old = sim.mulligans
    sim.mulligans = 0
    tot = 0.0
    try:
        for _ in range(games):
            rng.shuffle(rest)
            t, _k = sim.play(rng, index_order=take + rest)
            tot += t if t else 11
    finally:
        sim.mulligans = old
    return tot / games


def deck_value(sim, games: int = 600, seed: int = 13) -> float:
    """Mean finishing turn with the deck's normal mulligan policy (what a mulligan leads to, roughly)."""
    rng = random.Random(seed)
    tot = 0.0
    for _ in range(games):
        t, _k = sim.play(rng)
        tot += t if t else 11
    return tot / games
