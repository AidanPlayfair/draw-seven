"""Fit the keep-or-cut model's engine head from package labels (tools/engine_packages.py).

    python3 tools/cutnet_packages.py --labels bench/loo/packages.jsonl --out bench/cutnet_packages.json [--save-to F]

Each label is the rules engine's loss when a package of 5-12 cards is replaced by blanks. The head gives each card
a value w·x from the model's card features x; a package's loss is modelled as the sum of its cards' values (ridge
regression on the summed features, the count of cards included). Judged by 5-fold deck-grouped cross-validation on
decks the fit never saw:

  package  within-deck correlation between predicted and measured package loss, after taking out what the number
           of cards alone explains (so it measures which cards, not how many)
  loo      within-deck rank correlation of the per-card values with the 600-game leave-one-out labels, where present

next to the same measures for the current model's keep scores. --save-to writes a copy of data/cutnet.json with the
head in it (blend from --blend) for tools/cutnet_compare.py; nothing is shipped from here."""

import argparse
import json
import os
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish import cli, cutnet, deckai  # noqa: E402
from cutnet_engine import spearman, zs  # noqa: E402


def pearson(a, b):
    n = len(a)
    if n < 3:
        return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    c = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = sum((x - ma) ** 2 for x in a) ** .5
    vb = sum((y - mb) ** 2 for y in b) ** .5
    return c / (va * vb) if va and vb else 0.0


def resid(y, k):
    """y with what a straight line in k explains taken out."""
    n = len(y)
    mk, my = sum(k) / n, sum(y) / n
    vk = sum((x - mk) ** 2 for x in k)
    b = sum((x - mk) * (t - my) for x, t in zip(k, y)) / vk if vk else 0.0
    return [t - my - b * (x - mk) for x, t in zip(k, y)]


def main():
    import numpy as np
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", default=os.path.join(ROOT, "bench", "loo", "packages.jsonl"))
    ap.add_argument("--decks-file", default=os.path.join(ROOT, "bench", "loo", "engine_decks.json"))
    ap.add_argument("--loo", default=os.path.join(ROOT, "bench", "loo", "engine600.jsonl"))
    ap.add_argument("--out", default=os.path.join(ROOT, "bench", "cutnet_packages.json"))
    ap.add_argument("--lam", type=float, default=30.0)
    ap.add_argument("--save-to")
    ap.add_argument("--blend", type=float, default=0.25)
    a = ap.parse_args()
    rows = [json.loads(l) for l in open(a.labels) if l.strip()]
    rows = [r for r in rows if r.get("packages")]
    txt = open(a.decks_file).read()
    dl = json.loads(txt) if txt.lstrip().startswith("[") else [json.loads(l) for l in txt.splitlines() if l.strip()]
    by_id = {d.get("id"): d for d in dl}
    loo = {}
    if os.path.exists(a.loo):
        for l in open(a.loo):
            r = json.loads(l)
            if r.get("values"):
                loo[r["id"]] = r["values"]
    db = cli._db(cli.build_parser().parse_args(["wincons", "/dev/null"]))
    model = cutnet.load()
    decks = []
    for r in rows:
        d = by_id.get(r["id"])
        if d is None:
            continue
        names = sorted({c["name"] for c in d["cards"] if not c.get("deleted") and c["name"] not in r["commanders"]})
        db.ensure(names + r["commanders"])
        v = deckai.DeckView(r["commanders"], {n: 1 for n in names}, db, r.get("bracket"))
        ctx = cutnet.DeckCtx(v, "commander")
        cs = ctx.nonland
        if len(cs) < 15:
            continue
        X = {c.name: cutnet.features(ctx, c) for c in cs}
        s, _ = model.scores([X[c.name] for c in cs], ctx.gate_input())
        keep = dict(zip([c.name for c in cs], zs(list(s))))
        pk = [p for p in r["packages"] if all(n in X for n in p["cut"])]
        if len(pk) < 10:
            continue
        decks.append({"id": r["id"], "X": X, "keep": keep, "pk": pk, "loo": loo.get(r["id"])})
    D = len(next(iter(decks[0]["X"].values())))
    print(len(decks), "decks,", sum(len(d["pk"]) for d in decks), "packages,", D, "features")

    def rows_of(d):
        S = [list(np.sum([d["X"][n] for n in p["cut"]], axis=0)) + [float(len(p["cut"]))] for p in d["pk"]]
        return S, [p["loss"] for p in d["pk"]]

    rng = random.Random(3)
    idx = list(range(len(decks)))
    rng.shuffle(idx)
    folds = [idx[i::5] for i in range(5)]
    res = {"package": {"count_only_raw": [], "model": [], "head": [], "model+head": []}, "loo": {"model": [], "head": [], "model+head": []}}
    for f in folds:
        Xtr, ytr = [], []
        for i in idx:
            if i in f:
                continue
            S, y = rows_of(decks[i])
            Xtr += S
            ytr += y
        Xtr, ytr = np.array(Xtr), np.array(ytr)
        mu, sd = Xtr.mean(0), Xtr.std(0) + 1e-9
        sd[-1] = 1.0
        mu[-1] = 0.0
        Z = (Xtr - mu) / sd
        w = np.linalg.solve(Z.T @ Z + a.lam * np.eye(Z.shape[1]), Z.T @ (ytr - ytr.mean()))
        for i in f:
            d = decks[i]
            S, y = rows_of(d)
            k = [s[-1] for s in S]
            pred = list(((np.array(S) - mu) / sd) @ w)
            mk = [sum(d["keep"][n] for n in p["cut"]) for p in d["pk"]]
            ry = resid(y, k)
            res["package"]["count_only_raw"].append(pearson(k, y))
            res["package"]["model"].append(pearson(resid(mk, k), ry))
            res["package"]["head"].append(pearson(resid(pred, k), ry))
            names = sorted(d["X"])
            hv = dict(zip(names, zs(list(((np.array([d["X"][n] + [1.0] for n in names]) - mu) / sd) @ w))))
            comb = {n: d["keep"][n] + hv[n] for n in names}
            res["package"]["model+head"].append(pearson(resid([sum(comb[n] for n in p["cut"]) for p in d["pk"]], k), ry))
            if d["loo"]:
                ln = [n for n in names if n in d["loo"]]
                if len(ln) >= 15:
                    yl = [d["loo"][n] for n in ln]
                    res["loo"]["model"].append(spearman([d["keep"][n] for n in ln], yl))
                    res["loo"]["head"].append(spearman([hv[n] for n in ln], yl))
                    res["loo"]["model+head"].append(spearman([comb[n] for n in ln], yl))
    summ = {g: {k: round(float(sum(v) / len(v)), 4) if v else None for k, v in m.items()} for g, m in res.items()}
    print(json.dumps(summ, indent=1))
    out = {"decks": len(decks), "packages": sum(len(d["pk"]) for d in decks), "cv": summ, "lam": a.lam}
    if a.save_to:
        Xall, yall = [], []
        for d in decks:
            S, y = rows_of(d)
            Xall += S
            yall += y
        Xall, yall = np.array(Xall), np.array(yall)
        mu, sd = Xall.mean(0), Xall.std(0) + 1e-9
        sd[-1], mu[-1] = 1.0, 0.0
        Z = (Xall - mu) / sd
        w = np.linalg.solve(Z.T @ Z + a.lam * np.eye(Z.shape[1]), Z.T @ (yall - yall.mean()))
        # per-card value = ((x - mu) / sd) . w_x + w_k  ->  [x, 1] . W for cutnet.engine_blend
        wx = w[:-1] / sd[:-1]
        w1 = w[-1] - float((mu[:-1] / sd[:-1]) @ w[:-1])
        data = json.load(open(os.path.join(ROOT, "data", "cutnet.json")))
        data["engine_head"] = {"w": [round(float(x), 7) for x in list(wx) + [w1]], "blend": a.blend, "decks": len(decks),
                               "labels": "packages"}
        json.dump(data, open(a.save_to, "w"), separators=(",", ":"))
        out["saved_to"] = a.save_to
    json.dump(out, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
