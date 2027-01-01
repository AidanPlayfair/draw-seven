"""Compare the Rust engine (engine/) with the Python rules engine on the same shuffles.

    cargo build --release --manifest-path engine/Cargo.toml
    python3 tools/engine_parity.py --decks 10 --games 40

Both engines use the same random number generator, so game i of each deck starts from the same opening hand.
Prints, per deck, average progress at turns 6 and 8, the win rate, how many games ended identically, and the
time per game for each engine."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish.rules import run  # noqa: E402

BIN = os.path.join(ROOT, "engine", "target", "release", "engine")


def py_games(main, cmd, kw):
    """Per-game results from the Python engine (same seeds as run_games)."""
    out = []
    t0 = time.time()
    for i in range(kw["games"]):
        g, d, pg = run.play_game(main, cmd, kw["turns"], kw["seed"] * 100003 + i, kw["opponents"], kw["life"], True,
                                 kw["draw_first"], None, search=kw["search"], disruption=kw["disruption"],
                                 game_seconds=kw.get("game_seconds"))
        out.append({"won": g.won, "win_turn": g.win_turn, "prog": pg})
    return out, time.time() - t0


def rs_games(main, cmd, kw):
    cfg = dict(deck=main, commanders=cmd, per_game=True, **kw)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(cfg, f)
    t0 = time.time()
    r = subprocess.run([BIN, f.name, ROOT], capture_output=True, text=True)
    dt = time.time() - t0
    os.unlink(f.name)
    if r.returncode != 0:
        raise RuntimeError(r.stderr[-2000:])
    return json.loads(r.stdout), dt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--decks-file", default=os.path.join(ROOT, "bench", "loo", "engine_decks.json"))
    ap.add_argument("--decks", type=int, default=10)
    ap.add_argument("--games", type=int, default=40)
    ap.add_argument("--disruption", type=float, default=0.25)
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "engine_parity.json"))
    a = ap.parse_args()
    decks = json.load(open(a.decks_file))[:a.decks]
    kw = dict(games=a.games, turns=8, seed=7, opponents=3, life=40, draw_first=True, disruption=a.disruption, search=False,
              game_seconds=5.0)
    rows = []
    for d in decks:
        main = [c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in d["commanders"] for _ in range(c.get("q", 1))]
        cmd = d["commanders"]
        pg, pt = py_games(main, cmd, kw)
        try:
            rr, rt = rs_games(main, cmd, kw)
        except RuntimeError as e:
            print("rust failed on", cmd, e)
            rows.append({"commanders": cmd, "error": str(e)[:300]})
            continue
        rg = rr["per_game"]
        sc = lambda gs: sum((g["prog"][5] + g["prog"][7]) / 2 for g in gs) / len(gs)
        same = sum(1 for x, y in zip(pg, rg) if x["won"] == y["won"] and x["win_turn"] == y["win_turn"]
                   and all(abs(p - q) < 1e-9 for p, q in zip(x["prog"], y["prog"])))
        row = {"commanders": cmd, "py_score": round(sc(pg), 4), "rs_score": round(sc(rg), 4),
               "py_wins": sum(g["won"] for g in pg) / len(pg), "rs_wins": sum(g["won"] for g in rg) / len(rg),
               "identical_games": same, "games": len(pg), "py_s_per_game": round(pt / len(pg), 4),
               "rs_s_per_game": round(rt / len(rg), 4)}
        rows.append(row)
        print(json.dumps(row), flush=True)
    ok = [r for r in rows if "error" not in r]
    if ok:
        summ = {"decks": len(ok), "identical_share": round(sum(r["identical_games"] for r in ok) / sum(r["games"] for r in ok), 3),
                "mean_abs_score_diff": round(sum(abs(r["py_score"] - r["rs_score"]) for r in ok) / len(ok), 4),
                "speedup": round(sum(r["py_s_per_game"] for r in ok) / max(1e-9, sum(r["rs_s_per_game"] for r in ok)), 1)}
        print(json.dumps(summ))
        json.dump({"summary": summ, "decks": rows}, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
