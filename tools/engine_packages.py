"""Package labels for the keep-or-cut model: what the rules engine loses when several cards go at once.

    python3 tools/engine_packages.py --packages 40 --games 300 --workers 2 --out bench/loo/packages.jsonl

Taking one card of 99 out moves a goldfish by less than a few hundred games can measure (tools/engine_loo.py
labels agree with themselves at about 0.18 between seeds). Here each label is a package: 5-12 random nonland
cards replaced by a blank card that can't be played, scored on the same shuffles as the full list. A package
loses far more than one card, so the labels are much less noisy, and a model of per-card values can still be fit
from them: the loss of a package is modelled as the sum of its cards' values (tools/cutnet_packages.py).

Score: average share of the way to lethal by turns 6 and 8, opponents interacting ('typical'), as engine_loo.py.
--seed-check N replays the first N decks' packages on new shuffles to measure how reliable the labels are."""

import argparse
import json
import os
import random
import sys
import time
from multiprocessing import Pool

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish.rules import run_games  # noqa: E402
from goldfish.rules import carddata  # noqa: E402

BLANK = "Blank Card (draw-seven)"
DISRUPT = 0.25


def score(r):
    return (r.progress_by_turn[5] + r.progress_by_turn[7]) / 2


def one_deck(job):
    d, games, seed, npk, pk_seed = job
    main = [c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in d["commanders"] for _ in range(c.get("q", 1))]
    cmd = d["commanders"]
    kw = dict(games=games, turns=8, seed=seed, opponents=3, life=40, draw_first=True, disruption=DISRUPT, search=False,
              time_limit=20.0, game_seconds=1.5)
    t0 = time.time()
    probe = run_games(main, cmd, **dict(kw, games=6))
    if probe.seconds / 6 > 0.05:
        return {"id": d.get("id"), "commanders": cmd, "skipped": round(probe.seconds / 6, 3)}
    base = score(run_games(main, cmd, **kw))
    pool = sorted(n for n in set(main) if (cd := carddata.card_def(n)) is not None and "land" not in cd.types)
    rng = random.Random(pk_seed * 7919 + (d.get("id") or 0))
    pkgs = []
    for _ in range(npk):
        k = rng.randint(5, 12)
        cut = sorted(rng.sample(pool, min(k, len(pool))))
        v = list(main)
        for n in cut:
            v[v.index(n)] = BLANK
        pkgs.append({"cut": cut, "loss": round(base - score(run_games(v, cmd, **kw)), 5)})
    return {"id": d.get("id"), "commanders": cmd, "bracket": d.get("bracket"), "base": round(base, 5), "packages": pkgs,
            "games": games, "seed": seed, "seconds": round(time.time() - t0)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--decks-file", default=os.path.join(ROOT, "bench", "loo", "engine_decks.json"))
    ap.add_argument("--packages", type=int, default=40)
    ap.add_argument("--games", type=int, default=300)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--seed-check", type=int, default=0, help="replay the first N decks' packages with --seed + 1")
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "loo", "packages.jsonl"))
    a = ap.parse_args()
    txt = open(a.decks_file).read()
    decks = json.loads(txt) if txt.lstrip().startswith("[") else [json.loads(l) for l in txt.splitlines() if l.strip()]
    if a.limit:
        decks = decks[:a.limit]
    seed = a.seed
    if a.seed_check:
        decks = decks[:a.seed_check]
        seed = a.seed + 1
    jobs = [(d, a.games, seed, a.packages, a.seed) for d in decks]
    t0 = time.time()
    with open(a.out, "w") as f, Pool(a.workers) as p:
        for i, r in enumerate(p.imap(one_deck, jobs), 1):
            f.write(json.dumps(r) + "\n")
            f.flush()
            print(f"{i}/{len(jobs)} {r['commanders']} {int(time.time() - t0)}s", flush=True)


if __name__ == "__main__":
    main()
