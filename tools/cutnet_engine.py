"""Teach the keep-or-cut model what the rules engine measures (tools/engine_loo.py labels).

    python3 tools/cutnet_engine.py --labels bench/loo/engine.jsonl --out bench/cutnet_engine.json [--save]

Fits an 'engine head': a ridge regression from the model's card features to the engine's leave-one-out value
(z-scored within each deck), and picks how much of it to blend into the model's keep score. Both are judged by
deck-grouped cross-validation: the mean within-deck rank correlation with the engine's values on decks the fit
never saw. --save writes the head into data/cutnet.json if the blend helps."""

import argparse
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish import cli, cutnet, deckai  # noqa: E402


def zs(xs):
    m = sum(xs) / len(xs)
    sd = (sum((x - m) ** 2 for x in xs) / len(xs)) ** 0.5 or 1.0
    return [(x - m) / sd for x in xs]


def spearman(a, b):
    def rk(v):
        o = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for k, i in enumerate(o):
            r[i] = k
        return r
    ra, rb = rk(a), rk(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    c = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** .5
    vb = sum((y - mb) ** 2 for y in rb) ** .5
    return c / (va * vb) if va and vb else 0.0


def ridge(X, y, lam):
    import numpy as np
    X = np.array(X)
    y = np.array(y)
    A = X.T @ X + lam * np.eye(X.shape[1])
    return np.linalg.solve(A, X.T @ y)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default=os.path.join(ROOT, "bench", "loo", "engine.jsonl"))
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "cutnet_engine.json"))
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args()
    import numpy as np
    rows = [json.loads(l) for l in open(a.labels)]
    args = cli.build_parser().parse_args(["wincons", "/dev/null"])
    db = cli._db(args)
    model = cutnet.load()
    decks = []
    for r in rows:
        vals = r["values"]
        names = list(vals)
        db.ensure(names + r["commanders"])
        cards = {n: 1 for n in names}
        v = deckai.DeckView(r["commanders"], cards, db, r.get("bracket"))
        ctx = cutnet.DeckCtx(v, "commander")
        cs = [c for c in ctx.nonland if c.name in vals]
        if len(cs) < 15:
            continue
        X = [cutnet.features(ctx, c) for c in cs]
        s, _ = model.scores(X, ctx.gate_input())
        y = zs([vals[c.name] for c in cs])
        decks.append({"X": X, "y": y, "model": zs(list(s)), "names": [c.name for c in cs]})
    print(len(decks), "decks with labels")
    rng = random.Random(3)
    idx = list(range(len(decks)))
    rng.shuffle(idx)
    folds = [idx[i::5] for i in range(5)]
    res = {w: [] for w in (0.0, 0.25, 0.5, 1.0, 2.0, "head")}
    for f in folds:
        train = [decks[i] for i in idx if i not in f]
        Xtr = [x + [1.0] for d in train for x in d["X"]]
        ytr = [t for d in train for t in d["y"]]
        w = ridge(Xtr, ytr, 10.0)
        for i in f:
            d = decks[i]
            head = zs(list(np.array([x + [1.0] for x in d["X"]]) @ w))
            res["head"].append(spearman(head, d["y"]))
            for bw in (0.0, 0.25, 0.5, 1.0, 2.0):
                res[bw].append(spearman([m + bw * h for m, h in zip(d["model"], head)], d["y"]))
    summ = {str(k): round(sum(v) / len(v), 4) for k, v in res.items()}
    print("mean within-deck rank correlation with engine values (held-out decks):", summ)
    best = max((k for k in res if k != "head"), key=lambda k: sum(res[k]))
    out = {"decks": len(decks), "cv": summ, "best_blend": best}
    if a.save and best and best > 0:
        Xall = [x + [1.0] for d in decks for x in d["X"]]
        yall = [t for d in decks for t in d["y"]]
        w = ridge(Xall, yall, 10.0)
        p = os.path.join(ROOT, "data", "cutnet.json")
        data = json.load(open(p))
        data["engine_head"] = {"w": [round(float(x), 6) for x in w], "blend": best, "decks": len(decks)}
        json.dump(data, open(p, "w"), separators=(",", ":"))
        out["saved"] = True
    json.dump(out, open(a.out, "w"), indent=1)
    print(json.dumps(out))


if __name__ == "__main__":
    main()
