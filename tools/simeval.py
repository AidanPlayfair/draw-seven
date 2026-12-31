"""Does card similarity help the no-model ranker find a deck's missing cards?

Fits the ranker's weights on masked TRAINING decks with and without a similarity input, then scores
both on the held-out test cases (commanders never seen in fitting). Also runs every setup with
EDHREC data switched off, which is the situation in formats EDHREC doesn't cover.

    python3 tools/simeval.py --bulk oracle.jsonl.gz --archidekt corpus/ --cases bench/advice \
        --vectors lsa=/tmp/vec_lsa.json neural=/tmp/vec_neural.json --out bench/similarity.json
"""
import argparse
import gzip
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from advice import (BulkDB, Pool, coplay_for, edhrec_for, edhrec_rank, first_test_commanders, is_test,  # noqa: E402
                    load_archidekt, load_averages, make_masked)
from goldfish import deckai  # noqa: E402

K = 8


def rows_for(cases, db, pool, coplay, use_edh, k=150):
    rows = []
    for c in cases:
        v = deckai.DeckView(c["commanders"], c["cards"], db, c.get("bracket"))
        edh = edhrec_for(c["commanders"]) if use_edh else None
        cands = deckai.candidates(v, c["target"], pool.fitting(v, c["target"]), coplay, k=k, edh=edh)
        top50 = set(edhrec_rank(c["commanders"], v, None, k=50))
        rows.append(([x["f"] for x in cands], [x["name"] in c["removed"] for x in cands],
                     [x["name"] not in top50 for x in cands], len(c["removed"])))
    return rows


def evaluate(rows, w):
    keys = list(w)
    rec, outside = 0.0, []
    for fs, hit, out, n in rows:
        order = sorted(range(len(fs)), key=lambda i: -sum(w[k] * fs[i][k] for k in keys))[:K]
        rec += sum(hit[i] for i in order) / n
        h = [i for i in order if hit[i]]
        if h:
            outside.append(sum(out[i] for i in h) / len(h))
    return rec / max(1, len(rows)), sum(outside) / max(1, len(outside))


def fit(rows, w, keys):
    best = evaluate(rows, w)[0]
    for _ in range(4):
        for k in keys:
            for step in (-1.0, -0.5, -0.25, 0.25, 0.5, 1.0, 2.0):
                t = dict(w)
                t[k] = max(0.0, w[k] + step)
                s = evaluate(rows, t)[0]
                if s > best + 1e-4:
                    best, w = s, t
    return w, best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", required=True)
    ap.add_argument("--archidekt", required=True)
    ap.add_argument("--cases", required=True)
    ap.add_argument("--vectors", nargs="*", default=[])
    ap.add_argument("--fit-decks", type=int, default=300)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    db = BulkDB(a.bulk)
    arch, avg, test_cmds = load_archidekt(a.archidekt, db), load_averages(db), first_test_commanders()
    train = [d for d in arch if not is_test(d["commanders"], test_cmds)]
    rng = random.Random(3)
    rng.shuffle(train)
    fit_decks = train[: a.fit_decks]
    coplay_fit = coplay_for(train[a.fit_decks:] + [d for d in avg if not is_test(d["commanders"], test_cmds)])
    coplay_test = coplay_for([d for d in arch + avg if not is_test(d["commanders"], test_cmds)])
    fit_cases = [c for c in (make_masked(d, db, rng) for d in fit_decks) if c]
    cases = json.load(gzip.open(os.path.join(a.cases, "cases.json.gz"), "rt"))
    test_cases = [c for c in cases if c["type"] == "masked"]
    pool = Pool(db)
    vecs = {"none": None}
    for spec in a.vectors:
        name, path = spec.split("=", 1)
        vecs[name] = deckai.CardVecs(json.load(open(path)))
    out = {"fit_decks": len(fit_cases), "test_decks": len(test_cases), "k": K, "runs": {}}
    for use_edh in (True, False):
        for vname, vec in vecs.items():
            deckai.VECS = vec
            base = dict(deckai.WEIGHTS)
            if not use_edh:
                base["edh_inc"] = base["edh_syn"] = 0.0
            keys = [k for k in base if (vec or k != "sim") and (use_edh or not k.startswith("edh"))]
            if vec:
                base["sim"] = 1.0
            w, train_rec = fit(rows_for(fit_cases, db, pool, coplay_fit, use_edh), base, keys)
            rec, outside = evaluate(rows_for(test_cases, db, pool, coplay_test, use_edh), w)
            tag = f"{vname}{'' if use_edh else ' (no EDHREC)'}"
            out["runs"][tag] = {"weights": w, "train_recall@8": round(train_rec, 3), "test_recall@8": round(rec, 3),
                                "hits_outside_edhrec_top50": round(outside, 3)}
            print(tag, out["runs"][tag], flush=True)
            json.dump(out, open(a.out, "w"), indent=1)
    deckai.VECS = None


if __name__ == "__main__":
    main()
