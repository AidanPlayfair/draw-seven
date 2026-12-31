"""Train and benchmark the keep-or-cut mixture of theme experts (goldfish/cutnet.py).

Task: a strong player's deck gets a few plausible cards it didn't play mixed in (decoys: cards other
decks in its colours / format play, picked by popularity). A cut ranker should put the decoys at the
bottom. Measured on held-out decks: Commander decks whose commander never appears in training, and
60-card MTGO Challenge decks from later months than the training ones.

    python3 tools/cutnet_train.py --bulk oracle.jsonl.gz --archidekt corpus/archidekt \
        --mtgo MTGODecklistCache/Tournaments/mtgo.com --out data/cutnet.json --bench bench/cutnet.json
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import random
import re
import sys
import time
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from advice import BulkDB, first_test_commanders, is_test, load_archidekt, load_averages  # noqa: E402
from goldfish import cutnet, deckai  # noqa: E402

FORMATS = ("modern", "legacy", "pioneer", "pauper", "vintage", "standard")


def load_mtgo(root: str, db: BulkDB, cap: int, rng: random.Random) -> list[dict]:
    out = []
    for p in sorted(glob.glob(os.path.join(root, "*", "*", "*", "*.json"))):
        fmt = next((f for f in FORMATS if f"/{f}-" in p), None)
        if not fmt:
            continue
        month = int(p.split(os.sep)[-3])
        try:
            d = json.load(open(p))
        except Exception:
            continue
        for k in d.get("Decks") or []:
            cards = Counter()
            for e in k.get("Mainboard") or []:
                c = db.get(e["CardName"])
                if c:
                    cards[c.name] += int(e["Count"])
            if sum(cards.values()) < 55:
                continue
            out.append({"id": f"mtgo:{os.path.basename(p)}:{k.get('Player')}", "fmt": fmt, "commanders": [], "cards": dict(cards),
                        "bracket": None, "test": month >= 5})
    rng.shuffle(out)
    seen, uniq = set(), []
    for d in out:                                  # identical 75s from the same archetype say the same thing twice
        key = (d["fmt"], tuple(sorted(n for n in d["cards"])))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(d)
    tr = [d for d in uniq if not d["test"]][: int(cap * 0.75)]
    te = [d for d in uniq if d["test"]][: cap - len(tr)]
    return tr + te


def colours_of(deck, db):
    s = set()
    for n in deck["cards"]:
        c = db.get(n)
        if c and not c.is_land:
            s |= set(c.colors or "")
    return s


class DecoyPool:
    """Plausible cards a deck didn't play: popular nonland cards from the training decks of the same kind."""

    def __init__(self, decks, db, key):
        self.db = db
        self.freq = {}
        for d in decks:
            f = self.freq.setdefault(key(d), Counter())
            for n in d["cards"]:
                c = db.get(n)
                if c and not c.is_land:
                    f[n] += 1
        self.lists = {k: [(n, x) for n, x in f.items() if x >= 3] for k, f in self.freq.items()}

    def draw(self, k, deck, rng, n, ok):
        """n decoys, each matched in popularity (EDHREC rank) to a random real card of the deck, so that
        popularity alone can't tell them apart: the test is about fit."""
        import math
        lr = lambda c: math.log((c.edhrec_rank if c and c.edhrec_rank else 30000))  # noqa: E731
        cand = [(name, x ** 0.5, lr(self.db.get(name))) for name, x in self.lists.get(k, [])
                if name not in deck["cards"] and ok(self.db.get(name))]
        if not cand:
            return []
        real = [self.db.get(m) for m in deck["cards"]]
        real = [c for c in real if c is not None and not c.is_land]
        out = set()
        tries = 0
        while len(out) < n and tries < n * 20:
            tries += 1
            r = lr(rng.choice(real)) if real else None
            near = [(nm, w) for nm, w, l in cand if r is None or abs(l - r) < 0.3] or [(nm, w) for nm, w, _ in cand]
            names, w = zip(*near)
            out.add(rng.choices(names, weights=w)[0])
        return list(out)


def make_example(d, db, pool, rng, coplay, vecs, n_decoys):
    if d.get("fmt", "commander") == "commander":
        ci = set("".join(db.get(c).color_identity for c in d["commanders"] if db.get(c)))
        legal = lambda c: c is not None and set(c.color_identity) <= ci and (c.legalities or {}).get("commander") == "legal"  # noqa: E731
        decoys = pool.draw("commander", d, rng, n_decoys, legal)
    else:
        cols = colours_of(d, db)
        legal = lambda c: c is not None and set(c.colors or "") <= cols and (c.legalities or {}).get(d["fmt"]) == "legal"  # noqa: E731
        decoys = pool.draw(d["fmt"], d, rng, n_decoys, legal)
    if len(decoys) < 2:
        return None
    cards = dict(d["cards"])
    for n in decoys:
        cards[n] = 1
    v = deckai.DeckView(d["commanders"], cards, db, d.get("bracket") if d.get("fmt", "commander") == "commander" else None)
    fmt = d.get("fmt", "commander")
    ctx = cutnet.DeckCtx(v, "commander" if fmt == "commander" else fmt, coplay, vecs)
    names = [c.name for c in ctx.nonland]
    X = [cutnet.features(ctx, c) for c in ctx.nonland]
    y = [0.0 if n in decoys else 1.0 for n in names]
    if sum(y) < 5 or sum(1 for t in y if t == 0) < 2:
        return None
    return {"id": d["id"], "fmt": fmt, "names": names, "X": X, "y": y, "gate": ctx.gate_input(), "v": v, "decoys": decoys}


def version_examples(avg, db, coplay, vecs):
    """EDHREC average decks of one commander at rising brackets: the cards an upgrade drops are real cuts.
    One example per (lower, higher) pair: in the lower deck, dropped cards are 0 and kept cards 1."""
    fam = {}
    for d in avg:
        if d.get("bracket"):
            fam.setdefault(d["family"], []).append(d)
    out = []
    for f, ds in fam.items():
        ds = sorted(ds, key=lambda d: d["bracket"])
        for lo, hi in zip(ds, ds[1:]):
            v = deckai.DeckView(lo["commanders"], lo["cards"], db, lo["bracket"])
            ctx = cutnet.DeckCtx(v, "commander", coplay, vecs)
            names = [c.name for c in ctx.nonland]
            cuts = [n for n in names if n not in hi["cards"]]
            if len(cuts) < 3 or len(cuts) > len(names) * 0.6:
                continue
            out.append({"id": f"ver:{lo['id']}", "fmt": "commander", "names": names, "X": [cutnet.features(ctx, c) for c in ctx.nonland],
                        "y": [0.0 if n in cuts else 1.0 for n in names], "gate": ctx.gate_input(), "v": v, "decoys": cuts,
                        "test": lo["test"]})
    return out


def baseline_scores(ex, coplay):
    cs = deckai.cut_scores(ex["v"], coplay, edh=None, use_model=False)
    return {c["name"]: c["score"] for c in cs}


def prec_at_k(scores: dict, ex) -> float:
    k = sum(1 for t in ex["y"] if t == 0)
    order = sorted(ex["names"], key=lambda n: scores.get(n, 0.0))[:k]
    return sum(1 for n in order if n in ex["decoys"]) / k


def auc(scores, ex) -> float:
    pos = [scores.get(n, 0.0) for n, t in zip(ex["names"], ex["y"]) if t == 1]
    neg = [scores.get(n, 0.0) for n, t in zip(ex["names"], ex["y"]) if t == 0]
    return sum((p > q) + 0.5 * (p == q) for p in pos for q in neg) / (len(pos) * len(neg))


def train(train_ex, D, epochs, seed, hidden=24, coplay_drop=0.3, lr=3e-3, experts=True):
    import torch
    torch.manual_seed(seed)
    T = len(cutnet.THEMES)
    E = T + 1
    allX = torch.tensor([x for ex in train_ex for x in ex["X"]], dtype=torch.float32)
    mu, sd = allX.mean(0), allX.std(0) + 1e-4
    W1 = torch.nn.Parameter(torch.randn(E, D, hidden) * 0.1)
    b1 = torch.nn.Parameter(torch.zeros(E, hidden))
    W2 = torch.nn.Parameter(torch.randn(E, hidden) * 0.1)
    b2 = torch.nn.Parameter(torch.zeros(E))
    G = torch.nn.Parameter(torch.tensor([[4.0, 1.0, 1.0]] * T))
    gb = torch.nn.Parameter(torch.full((T,), -1.0))
    params = [W1, b1, W2, b2, G, gb]
    opt = torch.optim.Adam(params, lr=lr, weight_decay=1e-4)
    cop = None
    for i, nm in enumerate(feature_names()):
        if nm == "coplay":
            cop = i
    tens = [(torch.tensor(ex["X"], dtype=torch.float32), torch.tensor(ex["y"]), torch.tensor(ex["gate"], dtype=torch.float32))
            for ex in train_ex]
    rng = random.Random(seed)
    for ep in range(epochs):
        rng.shuffle(tens)
        tot = 0.0
        for bi in range(0, len(tens), 32):
            loss = 0.0
            for X, y, gi in tens[bi: bi + 32]:
                if cop is not None and rng.random() < coplay_drop:
                    X = X.clone()
                    X[:, cop] = 0.0
                    X[:, cop + 1] = 0.0
                Xn = (X - mu) / sd
                h = torch.relu(torch.einsum("nd,edh->enh", Xn, W1) + b1[:, None, :])
                out = torch.einsum("enh,eh->en", h, W2) + b2[:, None]
                g = torch.sigmoid((gi * G).sum(1) + gb) if experts else torch.zeros(T)
                s = out[0] + (g[:, None] * out[1:]).sum(0)
                pos, neg = s[y == 1], s[y == 0]
                loss = loss + torch.nn.functional.softplus(neg[:, None] - pos[None, :]).mean()
            loss = loss / len(tens[bi: bi + 32])
            opt.zero_grad()
            loss.backward()
            opt.step()
            tot += float(loss.detach()) * len(tens[bi: bi + 32])
        print(f"  epoch {ep + 1}: loss {tot / len(tens):.4f}", flush=True)
    return {"mu": mu.tolist(), "sd": sd.tolist(), "W1": W1.detach().tolist(), "b1": b1.detach().tolist(),
            "W2": W2.detach().tolist(), "b2": b2.detach().tolist(), "G": G.detach().tolist(), "gb": gb.detach().tolist()}


def feature_names():
    n = [f"role:{r}" for r in cutnet.ROLES] + [f"type:{t}" for t in cutnet.TYPES] + [f"mv{i}" for i in range(8)]
    n += ["mv_printed", "mv_vs_deck", "popularity", "n_colours", "colourless", "game_changer"]
    for t in cutnet.THEMES:
        n += [f"{t}:enabler", f"{t}:payoff"]
    n += ["themes_hit", "theme_strength_hit", "commander_theme", "role_share_mean", "role_share_min", "no_role", "type_share",
          "coplay", "has_coplay", "similarity", "has_similarity", "commander_format", "br1", "br2", "br3", "br4", "br5", "br_unknown"]
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", required=True)
    ap.add_argument("--archidekt", required=True)
    ap.add_argument("--mtgo", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "cutnet.json"))
    ap.add_argument("--bench", default=os.path.join(ROOT, "bench", "cutnet.json"))
    ap.add_argument("--max60", type=int, default=5000)
    ap.add_argument("--maxcmd", type=int, default=0)
    ap.add_argument("--epochs", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--no-experts", action="store_true", help="ablation: the general expert only")
    ap.add_argument("--ver-weight", type=int, default=8, help="how many times each upgrade pair is seen per epoch")
    ap.add_argument("--coplay60", default="", help="also write co-play data for 60-card decks here")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    t0 = time.time()
    db = BulkDB(a.bulk)
    test_cmds = first_test_commanders()
    cmd = load_archidekt(a.archidekt, db) + load_averages(db)
    for d in cmd:
        d["fmt"] = "commander"
        d["test"] = is_test(d["commanders"], test_cmds)
    if a.maxcmd:
        rng.shuffle(cmd)
        cmd = cmd[: a.maxcmd]
    m60 = load_mtgo(a.mtgo, db, a.max60, rng)
    print(f"decks: {len(cmd)} Commander ({sum(d['test'] for d in cmd)} test), {len(m60)} 60-card "
          f"({sum(d['test'] for d in m60)} test) [{time.time() - t0:.0f}s]", flush=True)
    tr_c, tr_6 = [d for d in cmd if not d["test"]], [d for d in m60 if not d["test"]]
    # the page ships each card's top-40 partners only (CoPlay.compact), so train and test on the same
    cop_c = deckai.CoPlay(data=deckai.CoPlay([set(d["cards"]) | set(d["commanders"]) for d in tr_c]).compact())
    cop_6 = deckai.CoPlay(data=deckai.CoPlay([set(d["cards"]) for d in tr_6]).compact())
    vecs = None
    p = os.path.join(ROOT, "data", "cardvec.json")
    if os.path.exists(p):
        vecs = deckai.CardVecs(json.load(open(p)))
    pool_c = DecoyPool(tr_c, db, lambda d: "commander")
    pool_6 = DecoyPool(tr_6, db, lambda d: d["fmt"])
    exs = {"train": [], "test": []}
    for i, d in enumerate(cmd + m60):
        is_c = d["fmt"] == "commander"
        ex = make_example(d, db, pool_c if is_c else pool_6, rng, cop_c if is_c else cop_6, vecs, 8 if is_c else 4)
        if ex:
            exs["test" if d["test"] else "train"].append(ex)
        if i % 1000 == 0:
            print(f"  examples {i}/{len(cmd) + len(m60)} [{time.time() - t0:.0f}s]", flush=True)
    vers = version_examples([d for d in cmd if d.get("src") == "edhrec-average"], db, cop_c, vecs)
    exs["train"] += [e for e in vers if not e["test"]] * a.ver_weight
    vtest = [e for e in vers if e["test"]]
    print(f"upgrade pairs: {len(vers) - len(vtest)} train, {len(vtest)} test", flush=True)
    D = len(exs["train"][0]["X"][0])
    assert D == len(feature_names()), (D, len(feature_names()))
    print(f"train {len(exs['train'])}, test {len(exs['test'])}, {D} features", flush=True)
    w = train(exs["train"], D, a.epochs, a.seed, experts=not a.no_experts)
    if a.no_experts:
        w["gb"] = [-30.0] * len(cutnet.THEMES)
    w["meta"] = {"features": feature_names(), "themes": cutnet.THEMES, "trained": time.strftime("%Y-%m-%d"),
                 "train_decks": len(exs["train"])}
    model = cutnet.CutNet(w)
    res = {}
    for kind in ("commander", "60"):
        te = [ex for ex in exs["test"] if (ex["fmt"] == "commander") == (kind == "commander")]
        cop = cop_c if kind == "commander" else cop_6
        rows = {"shipped": [], "model": [], "model_no_coplay": [], "formula": [], "formula_no_coplay": [], "popularity": [], "random": []}
        ci = feature_names().index("coplay")
        aucs = {"model": [], "formula": [], "popularity": []}
        by_theme = {}
        for ex in te:
            s, g = model.scores(ex["X"], ex["gate"])
            ms = dict(zip(ex["names"], s.tolist()))
            rows["shipped"].append(prec_at_k(dict(zip(ex["names"], cutnet.staple_blend(s, [db.get(n) for n in ex["names"]], cop))), ex))
            bs = baseline_scores(ex, cop)
            ps = {n: (-(db.get(n).edhrec_rank or 30000)) for n in ex["names"]}
            Xn = [list(x) for x in ex["X"]]
            for x in Xn:
                x[ci] = x[ci + 1] = 0.0
            rows["formula_no_coplay"].append(prec_at_k(baseline_scores(ex, None), ex))
            rows["model_no_coplay"].append(prec_at_k(dict(zip(ex["names"], model.scores(Xn, ex["gate"])[0].tolist())), ex))
            rs = {n: rng.random() for n in ex["names"]}
            for k, sc in (("model", ms), ("formula", bs), ("popularity", ps), ("random", rs)):
                rows[k].append(prec_at_k(sc, ex))
                if k in aucs:
                    aucs[k].append(auc(sc, ex))
            for t in ex["v"].themes:
                t = "tribe" if t.startswith("tribe:") else t
                b = by_theme.setdefault(t, {"model": [], "formula": [], "n": 0})
                b["model"].append(prec_at_k(ms, ex))
                b["formula"].append(prec_at_k(bs, ex))
                b["n"] += 1
        res[kind] = {"decks": len(te), "cut_precision": {k: round(sum(x) / max(1, len(x)), 4) for k, x in rows.items()},
                     "auc": {k: round(sum(x) / max(1, len(x)), 4) for k, x in aucs.items()},
                     "by_theme": {t: {"decks": b["n"], "model": round(sum(b["model"]) / b["n"], 3),
                                      "formula": round(sum(b["formula"]) / b["n"], 3)} for t, b in sorted(by_theme.items()) if b["n"] >= 15}}
        print(kind, json.dumps(res[kind], indent=1), flush=True)
    rows = {"shipped": [], "model": [], "formula": [], "popularity": [], "random": []}
    for ex in vtest:
        s0 = model.scores(ex["X"], ex["gate"])[0]
        ms = dict(zip(ex["names"], s0.tolist()))
        rows["shipped"].append(prec_at_k(dict(zip(ex["names"], cutnet.staple_blend(s0, [db.get(n) for n in ex["names"]], cop_c))), ex))
        for k, sc in (("model", ms), ("formula", baseline_scores(ex, cop_c)),
                      ("popularity", {n: -(db.get(n).edhrec_rank or 30000) for n in ex["names"]}),
                      ("random", {n: rng.random() for n in ex["names"]})):
            rows[k].append(prec_at_k(sc, ex))
    res["upgrade_cuts"] = {"pairs": len(vtest), "cut_precision": {k: round(sum(x) / max(1, len(x)), 4) for k, x in rows.items()}}
    print("upgrade cuts", res["upgrade_cuts"], flush=True)
    res["setup"] = {"decoys": "8 per Commander deck, 4 per 60-card deck; popular nonland cards in the deck's colours "
                              "(Commander) or format and colours (60-card) that the deck didn't play",
                    "metric": "cut precision = share of the K lowest-scored cards that are decoys (K = number of decoys); "
                              "auc = chance a real card scores above a decoy",
                    "split": "Commander: by commander (test commanders never in training); 60-card: train Jan-Apr 2024, test May-Jun 2024",
                    "upgrade_cuts": "EDHREC average decks of held-out commanders: in each bracket's list, the cards the next "
                                    "bracket's list drops should rank lowest (K = number dropped)",
                    "formula": "goldfish.deckai.cut_scores with co-play from the training decks, no EDHREC data",
                    "train_decks": len(exs["train"])}
    json.dump(w, open(a.out, "w"))
    if a.coplay60:                                 # the page's co-play data for 60-card decks: every deck loaded
        json.dump(deckai.CoPlay([set(d["cards"]) for d in m60]).compact(), open(a.coplay60, "w"))
        print(f"wrote {a.coplay60} ({os.path.getsize(a.coplay60) // 1024} KB)")
    os.makedirs(os.path.dirname(a.bench), exist_ok=True)
    json.dump(res, open(a.bench, "w"), indent=1)
    print(f"wrote {a.out} ({os.path.getsize(a.out) // 1024} KB) and {a.bench} [{time.time() - t0:.0f}s]")


if __name__ == "__main__":
    main()
