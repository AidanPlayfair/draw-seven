"""Simulator ground truth for cut rankers: take a card out, play the deck, see how much slower it gets.

For held-out decks (Commander decks of test commanders, 60-card Challenge decks from the test months)
every nonland card is replaced by a blank and the deck is goldfished on the same shuffles as the full
list. The drop in speed (wins by each turn plus lethal progress by each turn, summed) is the card's
value to the deck's goldfish speed.

    python3 tools/cutnet_loo.py --bulk oracle.jsonl.gz --archidekt corpus/archidekt \
        --mtgo MTGODecklistCache/Tournaments/mtgo.com --out bench/loo --decks 50 --part 0/2

Writes OUT/values-PART.jsonl: {"id", "fmt", "commanders", "cards", "bracket", "base", "delta": {card: value}}.
Cards that don't speed up a goldfish (removal, counterspells, wipes, protection) are marked "interaction".
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from advice import BulkDB, first_test_commanders, is_test, load_archidekt  # noqa: E402
from cutnet_train import load_mtgo  # noqa: E402
from goldfish import cli  # noqa: E402
from goldfish.sim import EMPTY, run_parallel  # noqa: E402
from goldfish.suggest import role_tags  # noqa: E402

INTERACTION = {"removal", "counterspell", "board wipe", "protection"}


def pick(a, db, rng):
    tc = first_test_commanders()
    cmd = [d for d in load_archidekt(a.archidekt, db) if is_test(d["commanders"], tc)]
    rng.shuffle(cmd)
    seen, out_c = set(), []
    for d in cmd:
        k = tuple(sorted(d["commanders"]))
        if k in seen:
            continue
        seen.add(k)
        d["fmt"] = "commander"
        out_c.append(d)
        if len(out_c) >= a.decks:
            break
    m60 = [d for d in load_mtgo(a.mtgo, db, 100000, rng) if d["test"]]
    rng.shuffle(m60)
    per = {}
    out_6 = []
    for d in m60:                                   # spread over formats
        if per.get(d["fmt"], 0) >= max(1, a.decks // 5):
            continue
        per[d["fmt"]] = per.get(d["fmt"], 0) + 1
        out_6.append(d)
        if len(out_6) >= a.decks:
            break
    return out_c + out_6


def speed(sim, games, seed, T):
    """Wins by each turn, summed over turns 1..T, plus the same for the damage race's lethal progress
    (capped at 1): the progress term moves even when a slow deck wins no games by turn T."""
    res, _ = run_parallel(sim, games, seed, 1)
    wins = sum(res.cumulative()[:T])
    prog = 0.0
    for g in range(games):
        order, hsz = sim.deal(random.Random(seed * 100003 + g))
        p = sim.damage_by_turn(order, hsz, T)["progress"]
        prog += sum(min(1.0, x) for x in p[:T])
    return wins + prog / games


def values_for(d, db_bulk, games, seed):
    lines = [f"{q} {n}" for n, q in d["cards"].items()]
    if d["commanders"]:
        lines += [""] + [f"1 {c}" for c in d["commanders"]]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("\n".join(lines))
        path = f.name
    fmt_arg = [] if d["fmt"] == "commander" else ["--format", d["fmt"]]
    a = cli.build_parser().parse_args(["sim", path, "--workers", "1"] + fmt_arg)
    deck = cli._load(a)
    db = cli._db(a)
    prof = cli._profile(a, deck)
    prof.kits += cli._extra_kits(a, deck, prof, db)
    T = 8 if d["fmt"] == "commander" else 6
    prof.max_turn = T
    base_sim = cli._sim_for(deck, prof, db, prof.mulligans, args=a)
    b = speed(base_sim, games, seed, T)
    out, kinds = {}, {}
    for n in sorted(set(deck.main)):
        c = db.get(n) or db_bulk.get(n)
        if c is None or c.is_land:
            continue
        sim = cli._sim_for(deck, prof, db, prof.mulligans, swap=([n], [EMPTY]), args=a)
        out[n] = round(b - speed(sim, games, seed, T), 4)
        if role_tags(c) & INTERACTION:
            kinds[n] = "interaction"
    os.unlink(path)
    return {"id": d["id"], "fmt": d["fmt"], "commanders": d["commanders"], "cards": d["cards"], "bracket": d.get("bracket"),
            "base": round(b, 4), "turns": T, "games": games, "delta": out, "interaction": sorted(kinds)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", required=True)
    ap.add_argument("--archidekt", required=True)
    ap.add_argument("--mtgo", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "loo"))
    ap.add_argument("--decks", type=int, default=50, help="per format family (Commander, 60-card)")
    ap.add_argument("--games", type=int, default=400)
    ap.add_argument("--part", default="0/1")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--timeout", type=int, default=400, help="seconds per deck before it's skipped")
    a = ap.parse_args()
    k, n = map(int, a.part.split("/"))
    rng = random.Random(a.seed)
    db = BulkDB(a.bulk)
    decks = pick(a, db, rng)[k::n]
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, f"values-{k}.jsonl")
    done = set()
    if os.path.exists(path):
        done = {json.loads(l)["id"] for l in open(path)}
    t0 = time.time()
    for i, d in enumerate(decks):
        if d["id"] in done:
            continue
        import signal

        def _late(*_):
            raise TimeoutError(f"over {a.timeout}s")
        signal.signal(signal.SIGALRM, _late)
        signal.alarm(a.timeout)
        try:
            r = values_for(d, db, a.games, a.seed)
            signal.alarm(0)
        except SystemExit as e:
            print(f"skip {d['id']}: {e}", flush=True)
            continue
        except Exception as e:                       # noqa: BLE001
            signal.alarm(0)
            print(f"skip {d['id']}: {type(e).__name__}: {e}", flush=True)
            continue
        with open(path, "a") as f:
            f.write(json.dumps(r) + "\n")
        print(f"{i + 1}/{len(decks)} {d['fmt']} {d['commanders'] or ''} base {r['base']:.2f} [{time.time() - t0:.0f}s]", flush=True)


if __name__ == "__main__":
    main()
