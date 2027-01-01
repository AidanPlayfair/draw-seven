"""Leave-one-out card values under the rules engine, as training labels for the keep-or-cut model.

    python3 tools/engine_loo.py --archidekt corpus/archidekt --decks 60 --games 40 --workers 2 --out bench/loo/engine.jsonl

For each deck, every nonland card is taken out (replaced by nothing) and the deck is played on the same shuffles
as the full list, with opponents interacting ('typical'), so removal and protection count. The value is the drop
in average progress toward lethal by turns 6 and 8 (smoother than win/loss at this many games)."""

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

DISRUPT = 0.25
TIME_LIMIT = 6.0


def score(r):
    return (r.progress_by_turn[5] + r.progress_by_turn[7]) / 2


def one_deck(job):
    global TIME_LIMIT
    d, games, seed = job[:3]
    if len(job) > 3:
        TIME_LIMIT = job[3]
    main = [c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in d["commanders"] for _ in range(c.get("q", 1))]
    cmd = d["commanders"]
    kw = dict(games=games, turns=8, seed=seed, opponents=3, life=40, draw_first=True, disruption=DISRUPT, search=False,
              time_limit=TIME_LIMIT, game_seconds=1.5)             # a variant stuck in long loops stops early (at least 10 games)
    t0 = time.time()
    probe = run_games(main, cmd, **dict(kw, games=6))
    if probe.seconds / 6 > 0.12:                       # too slow to label (long loops): skip
        return {"id": d.get("id"), "commanders": cmd, "skipped": round(probe.seconds / 6, 2)}
    base = score(run_games(main, cmd, **kw))
    out = {}
    for n in sorted(set(main)):
        cd = carddata.card_def(n)
        if cd is None or "land" in cd.types:
            continue
        v = list(main)
        v[v.index(n)] = "__empty__"
        v = [x for x in v if x != "__empty__"] + ["Wastes"]          # keep the count: a blank colourless land slot
        out[n] = round(base - score(run_games(v, cmd, **kw)), 4)
    return {"id": d.get("id"), "commanders": cmd, "bracket": d.get("bracket"), "base": round(base, 4), "values": out,
            "games": games, "seconds": round(time.time() - t0)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--archidekt")
    ap.add_argument("--decks", type=int, default=60)
    ap.add_argument("--games", type=int, default=40)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "loo", "engine.jsonl"))
    ap.add_argument("--decks-file", help="JSON list of decks (bench/loo/engine_decks.json) instead of --archidekt")
    ap.add_argument("--shard", default="0/1", help="i/n: label every n-th deck starting at i (for several machines)")
    ap.add_argument("--time-limit", type=float, default=6.0, help="seconds per variant before it stops early")
    ap.add_argument("--seed", type=int, default=7, help="shuffle seed (a second seed measures how repeatable the labels are)")
    ap.add_argument("--limit", type=int, default=0, help="only the first N decks")
    a = ap.parse_args()
    global TIME_LIMIT
    TIME_LIMIT = a.time_limit
    done = set()
    if os.path.exists(a.out):
        done = {json.loads(l)["id"] for l in open(a.out)}
    skip_ids = set()
    decks = []
    files = []
    if a.decks_file:
        si, sn = (int(x) for x in a.shard.split("/"))
        decks = [d for k, d in enumerate(json.load(open(a.decks_file))) if k % sn == si and d.get("id") not in done]
    else:
        files = sorted(os.listdir(a.archidekt))
        random.Random(11).shuffle(files)
    for f in files:
        try:
            d = json.load(open(os.path.join(a.archidekt, f)))
        except ValueError:
            continue
        if d.get("id") in done or d.get("bracket") not in (2, 3, 4) or sum(c.get("q", 1) for c in d.get("cards", [])) < 95:
            continue
        decks.append(d)
        if len(decks) >= a.decks:
            break
    with Pool(a.workers) as pool, open(a.out, "a") as f:
        for i, r in enumerate(pool.imap_unordered(one_deck, [(d, a.games, a.seed, TIME_LIMIT) for d in (decks[:a.limit] if a.limit else decks)])):
            if "skipped" in r:
                print("skipped (slow)", r["commanders"], r["skipped"], flush=True)
                continue
            f.write(json.dumps(r) + "\n")
            f.flush()
            print(f"{i + 1}/{len(decks)} {r['commanders']} {r['seconds']}s", flush=True)


if __name__ == "__main__":
    main()
