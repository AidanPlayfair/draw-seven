"""Measure what decks at each Commander bracket run: removal, wipes, counterspells, ramp, draw,
tutors, lands, Game Changers, average mana value. Input: EDHREC average decks saved as
<commander>__<bracket>.txt (exhibition, core, upgraded, optimized, cedh). Output: data/bracket_norms.json.

    python tools/bracket_norms.py DECK_DIR data/bracket_norms.json
"""

from __future__ import annotations

import glob
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from goldfish.cards import CardDB              # noqa: E402
from goldfish.decklist import parse_text       # noqa: E402
from goldfish.suggest import role_tags         # noqa: E402

BRACKET = {"exhibition": 1, "core": 2, "upgraded": 3, "optimized": 4, "cedh": 5}
ROLES = ["removal", "board wipe", "counterspell", "ramp", "draw", "tutor", "protection", "recursion"]


def counts(deck, db):
    out = {r: 0 for r in ROLES}
    out["lands"] = out["game changers"] = 0
    mvs = []
    for n, q in deck.main.items():
        c = db.get(n)
        if c is None:
            continue
        if c.is_land:
            out["lands"] += q
            continue
        mvs.append(c.mv)
        tags = role_tags(c)
        for r in ROLES:
            out[r] += q * (r in tags)
        out["game changers"] += q * bool(c.game_changer)
    out["interaction"] = out["removal"] + out["board wipe"] + out["counterspell"]
    out["avg mana value"] = round(sum(mvs) / max(1, len(mvs)), 2)
    return out


def main(src, dst):
    db = CardDB()
    decks = []
    for p in glob.glob(os.path.join(src, "*__*.txt")):
        b = os.path.basename(p)[:-4].split("__")[1]
        decks.append((BRACKET[b], parse_text(open(p).read())))
    db.ensure({n for _, d in decks for n in d.main})
    by = {}
    for b, d in decks:
        by.setdefault(b, []).append(counts(d, db))
    norms = {}
    for b, rows in sorted(by.items()):
        keys = rows[0].keys()
        q = lambda k, f: round(statistics.quantiles([r[k] for r in rows], n=4)[f], 1) if len(rows) > 3 else rows[0][k]
        norms[str(b)] = {"decks": len(rows), **{k: {"low": q(k, 0), "typical": round(statistics.median(r[k] for r in rows), 1),
                                                    "high": q(k, 2)} for k in keys}}
    json.dump(norms, open(dst, "w"), indent=1)
    for b, n in norms.items():
        print(b, n["decks"], {k: v["typical"] for k, v in n.items() if k != "decks"})


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
