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



FORMATS = ("modern", "legacy", "pioneer", "pauper", "vintage", "standard", "premodern")
TEST_FROM = "2024-03"      # 60-card decks from this month on are the test set; training ends two months earlier
TRAIN_TO = "2024-01"


def load_mtgo(root: str, db: BulkDB, cap: int, rng: random.Random, test_cap: int | None = None, gap: bool = True,
              recent_from: str | None = None) -> list[dict]:
    """Constructed tournament decks from MTGODecklistCache (MTGO leagues/challenges, melee.gg, Manatraders,
    TopDeck): every source under ROOT's parent. Identical lists in the same format are kept once."""
    paths = []
    for r in root.split(","):                       # several MTGODecklistCache-style roots, comma-separated
        r = r.rstrip("/")
        base = os.path.dirname(r) if os.path.basename(r) in ("mtgo.com", "mtgo.com_limited_data") else r
        paths += glob.glob(os.path.join(base, "*", "*", "*", "*", "*.json"))
    paths.sort()
    seen = set()
    tr, te = [], []
    for p in paths:
        name = os.path.basename(p).lower()
        if any(w in name for w in ("draft", "sealed", "cube")):
            continue                                   # mtgo.com_limited_data holds constructed events too
        fmt = "premodern" if "premodern" in name else next((f for f in FORMATS if f in name), None)
        if not fmt:
            continue
        parts = p.split(os.sep)
        ym = f"{parts[-4]}-{parts[-3]}"
        if gap and TRAIN_TO <= ym < TEST_FROM:
            continue                                   # gap between training and test months
        try:
            d = json.load(open(p))
        except Exception:
            continue
        for k in d.get("Decks") or []:
            cards = Counter()
            for e in k.get("Mainboard") or []:
                c = db.get(e.get("CardName") or "")
                if c:
                    cards[c.name] += int(e.get("Count") or 1)
            if sum(cards.values()) < 55:
                continue
            key = (fmt, frozenset(cards))
            if key in seen:
                continue
            seen.add(key)
            rec = {"id": f"mtgo:{name}:{k.get('Player')}", "fmt": fmt, "commanders": [], "cards": dict(cards),
                   "bracket": None, "test": ym >= TEST_FROM, "date": ym}
            (te if rec["test"] else tr).append(rec)
    rng.shuffle(tr)
    rng.shuffle(te)
    if recent_from:                                    # every recent deck first, then older ones at random
        tr.sort(key=lambda d: d["date"] < recent_from)
    nt = test_cap if test_cap is not None else max(1, cap // 5)
    return tr[: cap - min(nt, len(te))] + te[:nt]


def load_tournament_commander(root: str, db: BulkDB) -> list[dict]:
    """cEDH and other Commander tournament decks in the same caches (melee.gg, TopDeck): the commander is
    listed in the sideboard."""
    out, seen = [], set()
    for r in root.split(","):
        r = r.rstrip("/")
        base = os.path.dirname(r) if os.path.basename(r) in ("mtgo.com", "mtgo.com_limited_data") else r
        for p in glob.glob(os.path.join(base, "*", "*", "*", "*", "*.json")):
            name = os.path.basename(p).lower()
            if not ("cedh" in name or "commander" in name) or "duel" in name or "pauper" in name or "limited" in p:
                continue
            try:
                d = json.load(open(p))
            except Exception:
                continue
            for k in d.get("Decks") or []:
                cards = Counter()
                for e in k.get("Mainboard") or []:
                    c = db.get(e.get("CardName") or "")
                    if c:
                        cards[c.name] += int(e.get("Count") or 1)
                cmds = [db.get(e.get("CardName") or "") for e in k.get("Sideboard") or []]
                cmds = [c.name for c in cmds if c is not None and ("Legendary" in c.type_line or "Background" in c.type_line)][:2]
                if not cmds or sum(cards.values()) + len(cmds) < 98:
                    continue
                key = frozenset(cards) | frozenset(cmds)
                if key in seen:
                    continue
                seen.add(key)
                out.append({"id": f"tour:{name}:{k.get('Player')}", "src": "tournament", "commanders": cmds, "cards": dict(cards),
                            "bracket": 5 if "cedh" in name else None})
    return out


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

    def draw_free(self, k, deck, rng, n, ok, exclude=()):
        """n plausible cards by popularity alone (for the add task, where popularity is a fair signal)."""
        cand = [(name, x ** 0.5) for name, x in self.lists.get(k, []) if name not in deck["cards"] and name not in exclude
                and ok(self.db.get(name))]
        if not cand:
            return []
        names, w = zip(*cand)
        out = set()
        for _ in range(n * 6):
            out.add(rng.choices(names, weights=w)[0])
            if len(out) >= n:
                break
        return list(out)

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


def add_example(d, db, pool, rng, coplay, vecs, n_hide=4, n_decoys=16):
    """The add task: hide n_hide real nonland cards, judge the rest of the deck, and rank the hidden cards
    above n_decoys popular cards in the deck's colours that it didn't play (same job as the page's fills)."""
    real = [n for n in d["cards"] if db.get(n) and not db.get(n).is_land]
    if len(real) < 20:
        return None
    hidden = rng.sample(real, n_hide)
    ci = set("".join(db.get(c).color_identity for c in d["commanders"] if db.get(c)))
    legal = lambda c: c is not None and set(c.color_identity) <= ci and (c.legalities or {}).get("commander") == "legal"  # noqa: E731
    decoys = pool.draw_free("commander", d, rng, n_decoys, legal)
    if len(decoys) < 4:
        return None
    cards = {n: q for n, q in d["cards"].items() if n not in hidden}
    v = deckai.DeckView(d["commanders"], cards, db, d.get("bracket"))
    ctx = cutnet.DeckCtx(v, "commander", coplay, vecs)
    names = hidden + decoys
    X = [cutnet.features(ctx, db.get(n)) for n in names]
    return {"id": d["id"], "fmt": "commander", "names": names, "X": X, "y": [1.0] * len(hidden) + [0.0] * len(decoys),
            "gate": ctx.gate_input(), "decoys": decoys}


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


def train(train_ex, D, epochs, seed, hidden=24, coplay_drop=0.3, lr=3e-3, experts=True, batch=64):
    """Pairwise ranking loss inside each deck (every mixed-in or dropped card should score below every
    real card), on padded batches of decks."""
    import numpy as np
    import torch
    torch.manual_seed(seed)
    T = len(cutnet.THEMES)
    E = T + 1
    tot_n = sum(len(ex["y"]) for ex in train_ex)
    s1 = np.zeros(D, dtype=np.float64)
    s2 = np.zeros(D, dtype=np.float64)
    for ex in train_ex:
        X = np.asarray(ex["X"], dtype=np.float64)
        s1 += X.sum(0)
        s2 += (X * X).sum(0)
    mu_np = s1 / tot_n
    sd_np = np.sqrt(np.maximum(s2 / tot_n - mu_np ** 2, 0)) + 1e-4
    mu, sd = torch.tensor(mu_np, dtype=torch.float32), torch.tensor(sd_np, dtype=torch.float32)
    W1 = torch.nn.Parameter(torch.randn(E, D, hidden) * 0.1)
    b1 = torch.nn.Parameter(torch.zeros(E, hidden))
    W2 = torch.nn.Parameter(torch.randn(E, hidden) * 0.1)
    b2 = torch.nn.Parameter(torch.zeros(E))
    G = torch.nn.Parameter(torch.tensor([[4.0, 1.0, 1.0]] * T))
    gb = torch.nn.Parameter(torch.full((T,), -1.0))
    opt = torch.optim.Adam([W1, b1, W2, b2, G, gb], lr=lr, weight_decay=1e-4)
    cop = feature_names().index("coplay")
    rng = random.Random(seed)
    order = list(range(len(train_ex)))
    steps = epochs * ((len(order) + batch - 1) // batch)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=lr, total_steps=steps)
    for ep in range(epochs):
        order.sort(key=lambda i: (len(train_ex[i]["y"]) // 8, rng.random()))      # similar sizes together: less padding
        chunks = [order[i: i + batch] for i in range(0, len(order), batch)]
        rng.shuffle(chunks)
        tot, t0 = 0.0, time.time()
        for ch in chunks:
            n = max(len(train_ex[i]["y"]) for i in ch)
            B = len(ch)
            X = np.zeros((B, n, D), dtype=np.float32)
            Y = np.full((B, n), -1.0, dtype=np.float32)               # -1 = padding
            GI = np.zeros((B, T, 3), dtype=np.float32)
            for j, i in enumerate(ch):
                ex = train_ex[i]
                k = len(ex["y"])
                X[j, :k] = ex["X"]
                Y[j, :k] = ex["y"]
                GI[j] = ex["gate"]
                if rng.random() < coplay_drop:
                    X[j, :, cop] = 0.0
                    X[j, :, cop + 1] = 0.0
            X, Y, GI = torch.from_numpy(X), torch.from_numpy(Y), torch.from_numpy(GI)
            Xn = (X - mu) / sd
            h = torch.relu(torch.einsum("bnd,edh->benh", Xn, W1) + b1[None, :, None, :])
            out = torch.einsum("benh,eh->ben", h, W2) + b2[None, :, None]
            g = torch.sigmoid((GI * G[None]).sum(2) + gb[None]) if experts else torch.zeros(B, T)
            sc = out[:, 0] + (g[:, :, None] * out[:, 1:]).sum(1)                 # B x n
            pos, neg = (Y == 1).float(), (Y == 0).float()
            pair = torch.nn.functional.softplus(sc[:, :, None] - sc[:, None, :])  # [b, i(neg), j(pos)]
            m = neg[:, :, None] * pos[:, None, :]
            loss = ((pair * m).sum((1, 2)) / m.sum((1, 2)).clamp(min=1)).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
            sched.step()
            tot += float(loss.detach()) * B
        print(f"  epoch {ep + 1}: loss {tot / len(order):.4f} [{time.time() - t0:.0f}s]", flush=True)
    return {"mu": mu.tolist(), "sd": sd.tolist(), "W1": W1.detach().tolist(), "b1": b1.detach().tolist(),
            "W2": W2.detach().tolist(), "b2": b2.detach().tolist(), "G": G.detach().tolist(), "gb": gb.detach().tolist()}


def spearman(a, b):
    def rank(x):
        o = sorted(range(len(x)), key=lambda i: x[i])
        r = [0.0] * len(x)
        i = 0
        while i < len(o):
            j = i
            while j + 1 < len(o) and x[o[j + 1]] == x[o[i]]:
                j += 1
            for k in range(i, j + 1):
                r[o[k]] = (i + j) / 2
            i = j + 1
        return r
    ra, rb = rank(a), rank(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else 0.0


def eval_loo(loo_dir, db, model, cop_c, cop_6, vecs, rng, alphas=(0.5, 1.0, 2.0)):
    """Simulator ground truth (tools/cutnet_loo.py): per deck, how much slower the goldfish gets without
    each card. Interaction is left out (a goldfish can't value it). For each ranker: rank correlation
    with the slow-down, and for its K lowest-ranked cards (8 Commander, 4 60-card) how often the
    simulator agrees they're expendable (slow-down at or below the deck's median) and how often they're
    among the deck's most important quarter."""
    import glob as _g
    rows = []
    for p in sorted(_g.glob(os.path.join(loo_dir, "values-*.jsonl"))):
        rows += [json.loads(l) for l in open(p)]
    rows = list({r["id"]: r for r in rows}.values())
    if not rows:
        return None
    out = {}
    for kind in ("commander", "60"):
        rs = [r for r in rows if (r["fmt"] == "commander") == (kind == "commander")]
        stats = {}
        for r in rs:
            cop = cop_c if kind == "commander" else cop_6
            v = deckai.DeckView(r["commanders"], r["cards"], db, r.get("bracket") if kind == "commander" else None)
            ctx = cutnet.DeckCtx(v, "commander" if kind == "commander" else r["fmt"], cop, vecs)
            cards = ctx.nonland
            if len(cards) < 10:
                continue
            names = [c.name for c in cards]
            s, _ = model.scores([cutnet.features(ctx, c) for c in cards], ctx.gate_input())
            sb = cutnet.staple_blend(s, cards, cop)
            fo = {c["name"]: c["score"] for c in deckai.cut_scores(v, cop, edh=None, use_model=False)}
            rankers = {"model+staples": dict(zip(names, sb)), "model": dict(zip(names, list(map(float, s)))), "formula": fo,
                       "popularity": {n: -(db.get(n).edhrec_rank or 30000) for n in names},
                       "random": {n: rng.random() for n in names}}
            for al in alphas:
                rankers[f"blend{al:g}"] = dict(zip(names, cutnet.with_formula(sb, [fo.get(n, 0.0) for n in names], al)))
            inter = set(r.get("interaction") or [])
            ev = [n for n in names if n in r["delta"] and n not in inter]
            if len(ev) < (10 if kind == "commander" else 6):
                continue
            dl = [r["delta"][n] for n in ev]
            med = sorted(dl)[len(dl) // 2]
            q75 = sorted(dl)[int(len(dl) * 0.75)]
            K = 8 if kind == "commander" else 4
            for k, sc in rankers.items():
                st = stats.setdefault(k, {"rho": [], "safe": [], "harmful": [], "lost": []})
                st["rho"].append(spearman([sc.get(n, 0.0) for n in ev], dl))
                low = sorted(ev, key=lambda n: sc.get(n, 0.0))[:K]
                st["safe"].append(sum(r["delta"][n] <= med for n in low) / K)
                st["harmful"].append(sum(r["delta"][n] >= q75 and r["delta"][n] > 0 for n in low) / K)
                st["lost"].append(sum(r["delta"][n] for n in low) / max(1e-9, r["base"]))
        out[kind] = {"decks": len(next(iter(stats.values()))["rho"]) if stats else 0,
                     **{k: {m: round(sum(x) / len(x), 4) for m, x in st.items()} for k, st in stats.items()}}
    return out


def feature_names():
    n = [f"role:{r}" for r in cutnet.ROLES] + [f"type:{t}" for t in cutnet.TYPES] + [f"mv{i}" for i in range(8)]
    n += ["mv_printed", "mv_vs_deck", "popularity", "n_colours", "colourless", "game_changer"]
    for t in cutnet.THEMES:
        n += [f"{t}:enabler", f"{t}:payoff"]
    n += ["themes_hit", "theme_strength_hit", "commander_theme", "role_share_mean", "role_share_min", "no_role", "type_share",
          "coplay", "has_coplay", "similarity", "has_similarity", "commander_format", "br1", "br2", "br3", "br4", "br5", "br_unknown"]
    return n


def main():
    global TRAIN_TO, TEST_FROM
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", required=True)
    ap.add_argument("--archidekt", required=True)
    ap.add_argument("--mtgo", required=True)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "cutnet.json"))
    ap.add_argument("--bench", default=os.path.join(ROOT, "bench", "cutnet.json"))
    ap.add_argument("--max60", type=int, default=150000, help="60-card training decks")
    ap.add_argument("--test60", type=int, default=3000)
    ap.add_argument("--testcmd", type=int, default=2000)
    ap.add_argument("--coplay-sample", type=int, default=30000, help="decks per family used to count co-play")
    ap.add_argument("--loo", default=os.path.join(ROOT, "bench", "loo"))
    ap.add_argument("--train-to", default=TRAIN_TO, help="60-card training decks end before this month (YYYY-MM)")
    ap.add_argument("--test-from", default=TEST_FROM, help="60-card test decks start at this month")
    ap.add_argument("--recent-from", default="", help="take every training deck from this month on before older ones")
    ap.add_argument("--task", default="cut", choices=("cut", "add"), help="add: train the add ranker (Commander only)")
    ap.add_argument("--final", action="store_true", help="train on every deck, test months and test commanders included "
                    "(after the benchmark run); skips the evaluation")
    ap.add_argument("--save-coplay", default="", help="pickle the training co-play here (for tools/cutnet_loo scoring)")
    ap.add_argument("--maxcmd", type=int, default=0)
    ap.add_argument("--epochs", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--no-experts", action="store_true", help="ablation: the general expert only")
    ap.add_argument("--ver-weight", type=int, default=8, help="how many times each upgrade pair is seen per epoch")
    ap.add_argument("--coplay60", default="", help="also write co-play data for 60-card decks here")
    ap.add_argument("--coplaycmd", default="", help="also write co-play data for Commander decks here")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    t0 = time.time()
    db = BulkDB(a.bulk)
    test_cmds = first_test_commanders()
    cmd = load_archidekt(a.archidekt, db) + load_averages(db) + load_tournament_commander(a.mtgo, db)
    for d in cmd:
        d["fmt"] = "commander"
        d["test"] = is_test(d["commanders"], test_cmds)
    if a.maxcmd:
        rng.shuffle(cmd)
        cmd = cmd[: a.maxcmd]
    TRAIN_TO, TEST_FROM = a.train_to, a.test_from
    m60 = load_mtgo(a.mtgo, db, a.max60 + a.test60, rng, test_cap=a.test60, gap=not a.final, recent_from=a.recent_from or None)
    tcmd = [d for d in cmd if d["test"]]
    rng.shuffle(tcmd)
    keep_t = {d["id"] for d in tcmd[: a.testcmd]} | {d["id"] for d in tcmd if d.get("src") == "edhrec-average"}
    cmd = [d for d in cmd if not d["test"] or d["id"] in keep_t]
    loo_ids = set()
    for p in glob.glob(os.path.join(a.loo, "values-*.jsonl")):
        loo_ids |= {json.loads(l)["id"] for l in open(p)}
    if loo_ids and not a.final:                        # the simulator test decks stay out of training
        m60 = [d for d in m60 if d["test"] or d["id"] not in loo_ids]
        cmd = [d for d in cmd if d["test"] or d["id"] not in loo_ids]
    if a.final:
        for d in cmd + m60:
            d["test"] = False
    print(f"decks: {len(cmd)} Commander ({sum(d['test'] for d in cmd)} test), {len(m60)} 60-card "
          f"({sum(d['test'] for d in m60)} test) [{time.time() - t0:.0f}s]", flush=True)
    tr_c, tr_6 = [d for d in cmd if not d["test"]], [d for d in m60 if not d["test"]]
    # the page ships each card's top-40 partners only (CoPlay.compact), so train and test on the same
    smp = lambda ds: rng.sample(ds, min(len(ds), a.coplay_sample))  # noqa: E731
    cop_c = deckai.CoPlay(data=deckai.CoPlay([set(d["cards"]) | set(d["commanders"]) for d in smp(tr_c)]).compact())
    print(f"  co-play (Commander) [{time.time() - t0:.0f}s]", flush=True)
    cop_6 = deckai.CoPlay(data=deckai.CoPlay([set(d["cards"]) for d in smp(tr_6)]).compact())
    print(f"  co-play (60-card) [{time.time() - t0:.0f}s]", flush=True)
    if a.save_coplay:
        import pickle
        pickle.dump({"c": cop_c.compact(), "6": cop_6.compact()}, open(a.save_coplay, "wb"))
    vecs = None
    p = os.path.join(ROOT, "data", "cardvec.json")
    if os.path.exists(p):
        vecs = deckai.CardVecs(json.load(open(p)))
    pool_c = DecoyPool(tr_c, db, lambda d: "commander")
    pool_6 = DecoyPool(tr_6, db, lambda d: d["fmt"])
    exs = {"train": [], "test": []}
    if a.task == "add":                                # the add ranker: Commander decks, hidden real cards vs popular decoys
        import numpy as np
        tr = [d for d in cmd if not d["test"] and d.get("src") == "archidekt"]
        rng.shuffle(tr)
        half = len(tr) // 2                            # co-play from one half, examples from the other: a deck's own
        cop_c = deckai.CoPlay(data=deckai.CoPlay([set(d["cards"]) | set(d["commanders"]) for d in tr[:half]]).compact())
        tr = tr[half:]                                 # hidden cards must not be in the co-play counts
        for i, d in enumerate(tr):
            for _ in range(2):
                ex = add_example(d, db, pool_c, rng, cop_c, vecs)
                if ex:
                    ex["X"] = np.asarray(ex["X"], dtype=np.float32)
                    ex["gate"] = np.asarray(ex["gate"], dtype=np.float32)
                    exs["train"].append(ex)
            if i % 2000 == 0:
                print(f"  add examples {i}/{len(tr)} [{time.time() - t0:.0f}s]", flush=True)
        w = train(exs["train"], len(exs["train"][0]["X"][0]), a.epochs, a.seed, coplay_drop=0.0)
        w["meta"] = {"features": feature_names(), "themes": cutnet.THEMES, "trained": time.strftime("%Y-%m-%d"),
                     "task": "add", "train_examples": len(exs["train"]), "final": bool(a.final)}
        json.dump(w, open(a.out, "w"))
        print(f"wrote {a.out} [{time.time() - t0:.0f}s]")
        return
    for i, d in enumerate(cmd + m60):
        is_c = d["fmt"] == "commander"
        ex = make_example(d, db, pool_c if is_c else pool_6, rng, cop_c if is_c else cop_6, vecs, 8 if is_c else 4)
        if ex:
            import numpy as np
            ex["X"] = np.asarray(ex["X"], dtype=np.float32)
            ex["gate"] = np.asarray(ex["gate"], dtype=np.float32)
            if not d["test"]:
                ex.pop("v", None)                      # only the test decks need the DeckView (formula baseline)
            exs["test" if d["test"] else "train"].append(ex)
        if i % 5000 == 0:
            print(f"  examples {i}/{len(cmd) + len(m60)} [{time.time() - t0:.0f}s]", flush=True)
    vers = version_examples([d for d in cmd if d.get("src") == "edhrec-average"], db, cop_c, vecs)
    for e in vers:
        import numpy as np
        e["X"] = np.asarray(e["X"], dtype=np.float32)
        e["gate"] = np.asarray(e["gate"], dtype=np.float32)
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
    if a.final:
        w["meta"]["final"] = "trained on every deck; held-out results are in bench/cutnet.json from the benchmark run"
        json.dump(w, open(a.out, "w"))
        if a.coplay60:
            json.dump(deckai.CoPlay([set(d["cards"]) for d in smp(m60)]).compact(), open(a.coplay60, "w"))
        print(f"wrote {a.out} [{time.time() - t0:.0f}s]")
        return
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
            Xn = ex["X"].copy()
            Xn[:, ci] = 0.0
            Xn[:, ci + 1] = 0.0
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
    lo = eval_loo(a.loo, db, model, cop_c, cop_6, vecs, rng)
    if lo:
        res["simulator_leave_one_out"] = lo
        print("leave-one-out", json.dumps(lo, indent=1), flush=True)
    res["setup"] = {"decoys": "8 per Commander deck, 4 per 60-card deck; popular nonland cards in the deck's colours "
                              "(Commander) or format and colours (60-card) that the deck didn't play",
                    "metric": "cut precision = share of the K lowest-scored cards that are decoys (K = number of decoys); "
                              "auc = chance a real card scores above a decoy",
                    "split": f"Commander: by commander (test commanders never in training); 60-card: train before {TRAIN_TO}, test from {TEST_FROM}",
                    "simulator_leave_one_out": "tools/cutnet_loo.py: each nonland card of held-out decks replaced by a blank, "
                                               "goldfished on the same shuffles; rho = rank correlation of the keep score with the "
                                               "slow-down; safe = share of the K lowest-ranked cards whose removal costs no more than the "
                                               "deck's median card; harmful = share among the deck's most important quarter; lost = their "
                                               "summed slow-down relative to the deck's speed (interaction excluded)",
                    "upgrade_cuts": "EDHREC average decks of held-out commanders: in each bracket's list, the cards the next "
                                    "bracket's list drops should rank lowest (K = number dropped)",
                    "formula": "goldfish.deckai.cut_scores with co-play from the training decks, no EDHREC data",
                    "train_decks": len(exs["train"])}
    json.dump(w, open(a.out, "w"))
    if a.coplay60:                                 # the page's co-play data for 60-card decks
        json.dump(deckai.CoPlay([set(d["cards"]) for d in smp(m60)]).compact(), open(a.coplay60, "w"))
    if a.coplaycmd:
        json.dump(deckai.CoPlay([set(d["cards"]) | set(d["commanders"]) for d in smp([d for d in cmd if d.get("src") == "archidekt"])]).compact(),
                  open(a.coplaycmd, "w"))
        print(f"wrote {a.coplay60} ({os.path.getsize(a.coplay60) // 1024} KB)")
    os.makedirs(os.path.dirname(a.bench), exist_ok=True)
    json.dump(res, open(a.bench, "w"), indent=1)
    print(f"wrote {a.out} ({os.path.getsize(a.out) // 1024} KB) and {a.bench} [{time.time() - t0:.0f}s]")


if __name__ == "__main__":
    main()
