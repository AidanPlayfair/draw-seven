"""Do the tool's ratings match real results? Compares goldfish speed with tournament match records.

    python3 tools/calibrate.py --mtgo data60b/MTGODecklistCache --decks 600 --out bench/calibration.json

For 60-card decks with round-by-round standings (melee.gg events), it plays each list in the simulator and
compares its speed (games set up to win by turn 4, summed with turn 3 and 5) with the player's match win rate:
  * overall: rank correlation across all decks of a format;
  * same deck, different versions: pairs of lists sharing at least 50 of 60 main-deck cards. If the tool is
    useful for comparing versions, the faster list should have the better record more than half the time.
A goldfish ignores interaction, so weak agreement is expected; the point is to know how weak."""

import argparse
import glob
import json
import os
import random
import sys
import tempfile
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish import cli  # noqa: E402
from goldfish.sim import run_parallel  # noqa: E402

FORMATS = {"Modern": "modern", "Pioneer": "pioneer", "Legacy": "legacy", "Standard": "standard", "Pauper": "pauper"}


def load(mtgo, n, rng):
    out = []
    for p in glob.glob(os.path.join(mtgo, "Tournaments", "melee.gg", "202[56]", "**", "*.json"), recursive=True):
        try:
            d = json.load(open(p))
        except ValueError:
            continue
        fmt = FORMATS.get((d.get("Tournament") or {}).get("Formats", ""))
        if not fmt:
            continue
        st = {s["Player"]: s for s in d.get("Standings") or []}
        for dk in d.get("Decks") or []:
            s = st.get(dk.get("Player"))
            if not s:
                continue
            games = s.get("Wins", 0) + s.get("Losses", 0) + s.get("Draws", 0)
            if games < 4:
                continue
            main = {c["CardName"]: c["Count"] for c in dk.get("Mainboard") or []}
            if sum(main.values()) < 60:
                continue
            out.append({"fmt": fmt, "main": main, "wr": s["Wins"] / games, "rounds": games})
    rng.shuffle(out)
    return out[:n]


def speed(deck, games):
    lines = [f"{k} {n}" for n, k in deck["main"].items()]
    path = tempfile.mktemp(suffix=".txt")
    open(path, "w").write("\n".join(lines))
    try:
        a = cli.build_parser().parse_args(["sim", path, "--workers", "1", "--format", deck["fmt"], "--auto-wincons"])
        d = cli._load(a)
        db = cli._db(a)
        prof = cli._profile(a, d)
        prof.kits += cli._extra_kits(a, d, prof, db)
        prof.max_turn = 6
        sim = cli._sim_for(d, prof, db, prof.mulligans, args=a)
        res, _ = run_parallel(sim, games, 1, 1)
        c = res.cumulative()
        return c[2] + c[3] + c[4]
    finally:
        os.unlink(path)


def spearman(x, y):
    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(v):
            j = i
            while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
                j += 1
            for k in range(i, j + 1):
                r[order[k]] = (i + j) / 2
            i = j + 1
        return r
    a, b = ranks(x), ranks(y)
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((p - ma) * (q - mb) for p, q in zip(a, b))
    va = sum((p - ma) ** 2 for p in a) ** 0.5
    vb = sum((q - mb) ** 2 for q in b) ** 0.5
    return cov / (va * vb) if va and vb else 0.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mtgo", required=True)
    ap.add_argument("--decks", type=int, default=600)
    ap.add_argument("--games", type=int, default=400)
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "calibration.json"))
    a = ap.parse_args()
    rng = random.Random(5)
    decks = load(a.mtgo, a.decks, rng)
    print(f"{len(decks)} decks with standings", file=sys.stderr)
    done = []
    for i, d in enumerate(decks):
        try:
            d["speed"] = speed(d, a.games)
            done.append(d)
        except Exception as e:                             # noqa: BLE001
            print("  skipped:", e, file=sys.stderr)
        if i % 50 == 0:
            print(f"  {i}/{len(decks)}", file=sys.stderr, flush=True)
    out = {"decks": len(done), "formats": {}}
    for fmt in sorted({d["fmt"] for d in done}):
        ds = [d for d in done if d["fmt"] == fmt]
        if len(ds) < 20:
            continue
        rho = spearman([d["speed"] for d in ds], [d["wr"] for d in ds])
        # same deck, different versions
        agree = total = 0
        for i in range(len(ds)):
            for j in range(i + 1, len(ds)):
                x, y = ds[i], ds[j]
                shared = sum((Counter(x["main"]) & Counter(y["main"])).values())
                if shared < 50 or abs(x["speed"] - y["speed"]) < 0.05 or x["wr"] == y["wr"]:
                    continue
                total += 1
                agree += (x["speed"] > y["speed"]) == (x["wr"] > y["wr"])
        out["formats"][fmt] = {"decks": len(ds), "spearman_speed_vs_match_wr": round(rho, 3),
                               "version_pairs": total, "faster_version_did_better": round(agree / total, 3) if total else None}
        print(fmt, out["formats"][fmt], flush=True)
    json.dump(out, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
