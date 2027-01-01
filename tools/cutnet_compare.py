"""Score several keep-or-cut models on the same held-out decks (tools/cutnet_train.py setup).

    python3 tools/cutnet_compare.py --bulk oracle.jsonl.gz --archidekt corpus/archidekt \
        --mtgo MTGODecklistCache/Tournaments/mtgo.com --coplay CO.pkl --models old=a.json new=b.json --out R.json
"""

from __future__ import annotations

import argparse
import json
import os
import pickle
import random
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from advice import BulkDB, first_test_commanders, is_test, load_archidekt, load_averages  # noqa: E402
from cutnet_train import DecoyPool, eval_loo, load_mtgo, make_example, prec_at_k, version_examples  # noqa: E402
from goldfish import cutnet, deckai  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", required=True)
    ap.add_argument("--archidekt", required=True)
    ap.add_argument("--mtgo", required=True)
    ap.add_argument("--coplay", required=True)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--test60", type=int, default=3000)
    ap.add_argument("--testcmd", type=int, default=2000)
    ap.add_argument("--loo", default=os.path.join(ROOT, "bench", "loo"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--train-to", default=None)
    ap.add_argument("--test-from", default=None)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    db = BulkDB(a.bulk)
    tc = first_test_commanders()
    cmd = load_archidekt(a.archidekt, db) + load_averages(db)
    for d in cmd:
        d["fmt"] = "commander"
        d["test"] = is_test(d["commanders"], tc)
    import cutnet_train
    if a.train_to:
        cutnet_train.TRAIN_TO = a.train_to
    if a.test_from:
        cutnet_train.TEST_FROM = a.test_from
    m60 = load_mtgo(a.mtgo, db, 60000 + a.test60, rng, test_cap=a.test60)
    cp = pickle.load(open(a.coplay, "rb"))
    cop_c, cop_6 = deckai.CoPlay(data=cp["c"]), deckai.CoPlay(data=cp["6"])
    vecs = deckai.CardVecs(json.load(open(os.path.join(ROOT, "data", "cardvec.json"))))
    pool_c = DecoyPool([d for d in cmd if not d["test"]], db, lambda d: "commander")
    pool_6 = DecoyPool([d for d in m60 if not d["test"]], db, lambda d: d["fmt"])
    tcmd = [d for d in cmd if d["test"] and d.get("src") == "archidekt"]
    rng.shuffle(tcmd)
    tests = tcmd[: a.testcmd] + [d for d in m60 if d["test"]]
    exs = []
    for d in tests:
        is_c = d["fmt"] == "commander"
        ex = make_example(d, db, pool_c if is_c else pool_6, rng, cop_c if is_c else cop_6, vecs, 8 if is_c else 4)
        if ex:
            exs.append(ex)
    vers = [e for e in version_examples([d for d in cmd if d.get("src") == "edhrec-average"], db, cop_c, vecs) if e["test"]]
    models = {}
    for spec in a.models:
        k, p = spec.split("=", 1)
        models[k] = cutnet.CutNet(json.load(open(p)))
    res = {}
    for kind in ("commander", "60"):
        te = [ex for ex in exs if (ex["fmt"] == "commander") == (kind == "commander")]
        cop = cop_c if kind == "commander" else cop_6
        rows = {k: [] for k in models}
        rows["formula"], rows["popularity"] = [], []
        for ex in te:
            cards = [db.get(n) for n in ex["names"]]
            fo = {c["name"]: c["score"] for c in deckai.cut_scores(ex["v"], cop, edh=None, use_model=False)}
            fl = [fo.get(n, 0.0) for n in ex["names"]]
            for k, m in models.items():
                s, _ = m.scores(ex["X"], ex["gate"])
                s = cutnet.engine_blend(m, ex["X"], s)
                sb = cutnet.staple_blend(s, cards, cop)
                rows[k].append(prec_at_k(dict(zip(ex["names"], sb)), ex))
                for al in (0.5, 1.0, 2.0):
                    rows.setdefault(f"{k}+formula{al:g}", []).append(prec_at_k(dict(zip(ex["names"], cutnet.with_formula(sb, fl, al))), ex))
            rows["formula"].append(prec_at_k(fo, ex))
            rows["popularity"].append(prec_at_k({n: -(db.get(n).edhrec_rank or 30000) for n in ex["names"]}, ex))
        res[kind] = {"decks": len(te), **{k: round(sum(x) / max(1, len(x)), 4) for k, x in rows.items()}}
        print(kind, res[kind], flush=True)
    rows = {k: [] for k in models}
    rows["formula"] = []
    for ex in vers:
        cards = [db.get(n) for n in ex["names"]]
        fo = {c["name"]: c["score"] for c in deckai.cut_scores(ex["v"], cop_c, edh=None, use_model=False)}
        fl = [fo.get(n, 0.0) for n in ex["names"]]
        rows["formula"].append(prec_at_k(fo, ex))
        for k, m in models.items():
            s, _ = m.scores(ex["X"], ex["gate"])
            s = cutnet.engine_blend(m, ex["X"], s)
            sb = cutnet.staple_blend(s, cards, cop_c)
            rows[k].append(prec_at_k(dict(zip(ex["names"], sb)), ex))
            for al in (0.5, 1.0, 2.0):
                rows.setdefault(f"{k}+formula{al:g}", []).append(prec_at_k(dict(zip(ex["names"], cutnet.with_formula(sb, fl, al))), ex))
    res["upgrade_cuts"] = {"pairs": len(vers), **{k: round(sum(x) / max(1, len(x)), 4) for k, x in rows.items()}}
    print("upgrade", res["upgrade_cuts"], flush=True)
    res["leave_one_out"] = {}
    for k, m in models.items():
        res["leave_one_out"][k] = eval_loo(a.loo, db, m, cop_c, cop_6, vecs, random.Random(1))
        print("loo", k, json.dumps(res["leave_one_out"][k]), flush=True)
    json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
