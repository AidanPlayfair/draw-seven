"""Rules engine benchmark: how much of real decks it runs exactly, and its win rates next to the simulator.

    python3 tools/engine_bench.py --archidekt corpus/archidekt --decks 12 --games 60 --out bench/engine.json

Coverage is weighted by how often each card is played in the Archidekt decks (a card in every deck counts
every time). The win-rate comparison plays the example decks, high-power (bracket 5) decks and random decks."""

import argparse
import collections
import json
import os
import random
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish import cli  # noqa: E402
from goldfish.sim import run_parallel  # noqa: E402
from goldfish.rules import run_games, coverage  # noqa: E402
from goldfish.rules.run import script_gaps  # noqa: E402
from goldfish.rules import carddata  # noqa: E402


def both(path, games, fmt=None, T=None):
    a = cli.build_parser().parse_args(["sim", path, "--workers", "1"] + (["--format", fmt] if fmt else []))
    deck = cli._load(a)
    db = cli._db(a)
    prof = cli._profile(a, deck)
    prof.kits += cli._extra_kits(a, deck, prof, db)
    if T:
        prof.max_turn = T
    sim = cli._sim_for(deck, prof, db, prof.mulligans, args=a)
    fast, _ = run_parallel(sim, 1000, 1, 1)
    combos, cards = cli._engine_inputs(a, deck, prof, db, sim)
    main = [n for n, k in deck.main.items() for _ in range(k)]
    r = run_games(main, deck.commanders, games=games, turns=prof.max_turn, opponents=sim.fmt.opponents if sim.fmt.multiplayer else 1,
                  life=prof.life or sim.fmt.life, on_play=sim.on_play, draw_first=sim.fmt.multiplayer, combos=combos, cards=cards)
    return fast.cumulative()[:prof.max_turn], r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--archidekt", required=True)
    ap.add_argument("--decks", type=int, default=12)
    ap.add_argument("--games", type=int, default=60)
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "engine.json"))
    a = ap.parse_args()
    files = sorted(os.listdir(a.archidekt))
    decks = []
    for f in files:
        try:
            decks.append(json.load(open(os.path.join(a.archidekt, f))))
        except ValueError:
            pass
    # ---- coverage, weighted by play count
    cnt = collections.Counter()
    for d in decks:
        for c in d.get("cards", []):
            if not c.get("deleted"):
                cnt[c["name"]] += 1
        for c in d.get("commanders", []):
            cnt[c] += 1
    tot = sum(cnt.values())
    full = part = miss = 0
    gap_w = collections.Counter()
    for n, k in cnt.items():
        cd = carddata.card_def(n)
        if cd is None:
            miss += k
            continue
        gaps = script_gaps(cd)
        if gaps:
            part += k
            for x in gaps:
                gap_w[x] += k
        else:
            full += k
    cov = {"cards_in_decks": tot, "distinct": len(cnt), "exact": round(full / tot, 4), "partial": round(part / tot, 4),
           "no_script": round(miss / tot, 4), "top_gaps": [[g, round(w / tot, 4)] for g, w in gap_w.most_common(25)]}
    print("coverage (share of card slots in real decks):", cov["exact"], "exact,", cov["partial"], "partly,", cov["no_script"], "no script")
    # ---- win rates next to the simulator
    rng = random.Random(a.seed)
    hi = [d for d in decks if d.get("bracket") == 5 and sum(c.get("q", 1) for c in d["cards"]) >= 95]
    lo = [d for d in decks if d.get("bracket") in (2, 3) and sum(c.get("q", 1) for c in d["cards"]) >= 95]
    rng.shuffle(hi)
    rng.shuffle(lo)
    rows = []
    sets = [("example", os.path.join(ROOT, "examples", f + ".txt"), None) for f in ("uugguu", "tayam", "tannuk", "druid-combo-60")]
    for d in hi[:a.decks]:
        sets.append(("bracket 5", d, None))
    for d in lo[:a.decks // 2]:
        sets.append(("bracket 2-3", d, None))
    for kind, src, fmt in sets:
        if isinstance(src, dict):
            lines = [f'{c.get("q", 1)} {c["name"]}' for c in src["cards"] if not c.get("deleted") and c["name"] not in src["commanders"]]
            path = tempfile.mktemp(suffix=".txt")
            open(path, "w").write("\n".join(lines + ["", "Commander"] + [f"1 {c}" for c in src["commanders"]]))
            name = " + ".join(src["commanders"])
        else:
            path, name = src, os.path.basename(src)[:-4]
        t0 = time.time()
        try:
            fast, r = both(path, a.games, fmt, T=8)
        except Exception as e:                              # noqa: BLE001
            print("  skipped", name, e)
            continue
        cv = coverage(set(r.unsupported) | set())
        rows.append({"set": kind, "deck": name, "fast": [round(x, 3) for x in fast], "engine": [round(x, 3) for x in r.wins_by_turn],
                     "games": r.games, "sec_per_game": round(r.seconds / max(1, r.games), 3),
                     "not_exact": sorted(r.unsupported)[:20]})
        print(f"  {kind:12} {name[:40]:40} T6 {100 * fast[5]:5.1f}% vs {100 * r.wins_by_turn[5]:5.1f}%   "
              f"T8 {100 * fast[7]:5.1f}% vs {100 * r.wins_by_turn[7]:5.1f}%  ({time.time() - t0:.0f}s)", flush=True)
    summ = {}
    for kind in ("example", "bracket 5", "bracket 2-3"):
        rs = [x for x in rows if x["set"] == kind]
        if rs:
            summ[kind] = {"decks": len(rs), "fast_T6": round(sum(x["fast"][5] for x in rs) / len(rs), 3),
                          "engine_T6": round(sum(x["engine"][5] for x in rs) / len(rs), 3),
                          "fast_T8": round(sum(x["fast"][7] for x in rs) / len(rs), 3),
                          "engine_T8": round(sum(x["engine"][7] for x in rs) / len(rs), 3),
                          "sec_per_game": round(sum(x["sec_per_game"] for x in rs) / len(rs), 3)}
    json.dump({"coverage": cov, "summary": summ, "decks": rows, "games_per_deck": a.games}, open(a.out, "w"), indent=1)
    print(json.dumps(summ, indent=1))


if __name__ == "__main__":
    main()
