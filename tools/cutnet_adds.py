"""Does the keep-or-cut model also pick better cards to ADD? Benchmark on the masked decks.

bench/advice/cases.json.gz "masked" cases: a real deck of a held-out commander lost 3-6 cards that do one job.
The candidates are every legal card that does that job (the page's candidate search); each ranker orders them
and recall@8 = share of the removed cards in its top 8. Rankers: the page's current no-model ranker
(deckai._score, fitted weights), the theme-expert model scoring each candidate in the deck's context,
the model with the staple bonus, and blends. Run with and without EDHREC data.

    python3 tools/cutnet_adds.py --bulk oracle.jsonl.gz --archidekt corpus/archidekt --model M.json \
        --coplay CO.pkl --out bench/cutnet_adds.json
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import pickle
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from advice import BulkDB, Pool, edhrec_for  # noqa: E402
from goldfish import cutnet, deckai  # noqa: E402

K = 8


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", required=True)
    ap.add_argument("--model", required=True, help="a model trained with the test commanders held out")
    ap.add_argument("--add-model", default="", help="an add ranker (tools/cutnet_train.py --task add)")
    ap.add_argument("--coplay", required=True, help="training co-play pickle from tools/cutnet_train.py --save-coplay")
    ap.add_argument("--cases", default=os.path.join(ROOT, "bench", "advice"))
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "cutnet_adds.json"))
    ap.add_argument("--k", type=int, default=150, help="candidates per case")
    a = ap.parse_args()
    db = BulkDB(a.bulk)
    model = cutnet.CutNet(json.load(open(a.model)))
    addm = cutnet.CutNet(json.load(open(a.add_model))) if a.add_model else None
    cop = deckai.CoPlay(data=pickle.load(open(a.coplay, "rb"))["c"])
    vecs = deckai.CardVecs(json.load(open(os.path.join(ROOT, "data", "cardvec.json"))))
    deckai.VECS = vecs
    cases = [c for c in json.load(gzip.open(os.path.join(a.cases, "cases.json.gz"), "rt")) if c["type"] == "masked"]
    pool = Pool(db)
    out = {"cases": len(cases), "k": K, "runs": {}}
    for use_edh in (True, False):
        rec = {}
        for i, c in enumerate(cases):
            v = deckai.DeckView(c["commanders"], c["cards"], db, c.get("bracket"))
            edh = edhrec_for(c["commanders"]) if use_edh else None
            cands = deckai.candidates(v, c["target"], pool.fitting(v, c["target"]), cop, k=a.k, edh=edh)
            if not cands:
                continue
            names = [x["name"] for x in cands]
            cards = [db.get(n) for n in names]
            ctx = cutnet.DeckCtx(v, "commander", cop, vecs)
            s, _ = model.scores([cutnet.features(ctx, cd) for cd in cards], ctx.gate_input())
            ms = [float(x) for x in s]
            sb = cutnet.staple_blend(s, cards, cop)
            cur = [x["score"] for x in cands]
            rankers = {"current": cur, "model": ms, "model+staples": sb}
            for w in (0.5, 1.0, 2.0):
                rankers[f"current+model{w:g}"] = [x + w * y for x, y in zip(cutnet.zs(cur), cutnet.zs(sb))]
            if addm is not None:
                sa = [float(x) for x in addm.scores([cutnet.features(ctx, cd) for cd in cards], ctx.gate_input())[0]]
                rankers["add model"] = sa
                for w in (0.5, 1.0, 2.0):
                    rankers[f"current+add{w:g}"] = [x + w * y for x, y in zip(cutnet.zs(cur), cutnet.zs(sa))]
            removed = set(c["removed"])
            for k, sc in rankers.items():
                top = sorted(range(len(names)), key=lambda j: -sc[j])[:K]
                rec.setdefault(k, []).append(sum(names[j] in removed for j in top) / len(removed))
            if i % 100 == 0:
                print(f"  {'EDHREC' if use_edh else 'no EDHREC'} {i}/{len(cases)}", flush=True)
        tag = "with EDHREC" if use_edh else "no EDHREC"
        out["runs"][tag] = {k: round(sum(x) / len(x), 4) for k, x in rec.items()}
        out["runs"][tag]["cases"] = len(next(iter(rec.values())))
        print(tag, out["runs"][tag], flush=True)
        json.dump(out, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
