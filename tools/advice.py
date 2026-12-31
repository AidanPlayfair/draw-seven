"""Deck-advice benchmarks and training data for the on-device model (goldfish/deckai.py).

    python tools/advice.py cases  --bulk ORACLE.jsonl.gz --archidekt DIR --out bench/advice      # test cases + prompts
    python tools/advice.py train  --bulk ORACLE.jsonl.gz --archidekt DIR --out data/advice       # training examples
    python tools/advice.py score  --bulk ORACLE.jsonl.gz --cases bench/advice --answers A.json --out R.json

Everything is split by commander: a commander's decks are either all test or all training, and the
test split also keeps every commander the first model was benchmarked on (data/train/test.jsonl).

Benchmarks (each against baselines: EDHREC's most-played cards, a random legal card, the no-model ranker):
  masked    a real deck loses 3-6 cards that do one job; is that gap found, and are the cards (or ones
            real players of that commander use) suggested back? Also how many hits are outside EDHREC's top 50.
  fill      the simulator plays the gutted deck refilled by each method (how close to the original speed).
  history   Archidekt decks whose owners added cards weeks after building: are those later adds predicted?
  versions  EDHREC average decks, core -> optimized for the same commander: adds and cuts predicted?
  counts    removal/protection/ramp/draw/... for a real deck at its stated bracket, its own counts hidden.
  mulligan  keep or mulligan, labelled by the simulator playing the exact hand against the deck's average.
  explain   a description of how the deck wins, checked against the simulator's winning lines.
"""

from __future__ import annotations

import argparse
import glob
import gzip
import hashlib
import json
import math
import os
import random
import re
import sys
import time
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))
from goldfish import deckai  # noqa: E402
from goldfish.cards import Card  # noqa: E402
from goldfish.suggest import edhrec_cards, fetch_edhrec, role_tags  # noqa: E402

DAY = 86400


# --------------------------------------------------------------------------- card data
class BulkDB:
    """Every card on Scryfall (oracle bulk file), looked up by full or front-face name."""

    def __init__(self, path: str):
        self.by = {}
        op = gzip.open if path.endswith(".gz") else open
        with op(path, "rt") as f:
            first = f.read(1)
            f.seek(0)
            rows = json.load(f) if first == "[" else (json.loads(l) for l in f)
            for d in rows:
                if d.get("layout") in ("art_series", "token", "double_faced_token", "emblem") or "paper" not in (d.get("games") or ["paper"]):
                    continue
                c = Card.from_scryfall(d)
                if c.name in self.by and (self.by[c.name].edhrec_rank or 9e9) <= (c.edhrec_rank or 9e9):
                    continue
                self.by[c.name] = c
        for n, c in list(self.by.items()):
            if " // " in n:
                self.by.setdefault(n.split(" // ")[0], c)
        self.low = {k.lower(): v for k, v in self.by.items()}

    def get(self, name):
        return self.by.get(name) or self.low.get((name or "").lower())

    def pool(self):
        seen = set()
        for c in self.by.values():
            if c.name in seen or (c.legalities or {}).get("commander") != "legal":
                continue
            seen.add(c.name)
            yield c


# --------------------------------------------------------------------------- decks
def load_archidekt(dirpath: str, db: BulkDB) -> list[dict]:
    out = []
    for p in sorted(glob.glob(os.path.join(dirpath, "*.json"))):
        d = json.load(open(p))
        cmds = [db.get(n).name for n in d["commanders"] if db.get(n)]
        if not cmds:
            continue
        cards, added = Counter(), {}
        for c in d["cards"]:
            if c.get("deleted") or "Commander" in (c.get("cats") or []):
                continue
            k = db.get(c["name"])
            if not k:
                continue
            cards[k.name] += c["q"]
            added[k.name] = c.get("added") or ""
        if sum(cards.values()) + len(cmds) < 98:
            continue
        out.append({"id": f"arch{d['id']}", "src": "archidekt", "commanders": cmds, "cards": dict(cards), "bracket": d.get("bracket"),
                    "created": d.get("created") or "", "added": added, "name": d.get("name") or ""})
    return out


def load_averages(db: BulkDB) -> list[dict]:
    """EDHREC average decks by bracket (data/train/*.jsonl), name 'commander-slug__bracket.txt'."""
    out = []
    for split in ("train", "test"):
        p = os.path.join(ROOT, "data", "train", f"{split}.jsonl")
        if not os.path.exists(p):
            continue
        for line in open(p):
            r = json.loads(line)
            if r["task"] != "deck":
                continue
            u = r["messages"][1]["content"]
            m = re.match(r"Commander: (.*)\n", u)
            cmds = [db.get(x.strip()).name for x in (m.group(1).split(" + ") if m else []) if db.get(x.strip())]
            cards = Counter()
            for q, n in re.findall(r"^(\d+) (.+)$", u, re.M):
                k = db.get(n)
                if k and k.name not in cmds:
                    cards[k.name] += int(q)
            br = r["name"].rsplit("__", 1)[-1].replace(".txt", "") if "__" in r["name"] else None
            out.append({"id": "avg:" + r["name"], "src": "edhrec-average", "commanders": cmds, "cards": dict(cards),
                        "bracket": {"exhibition": 1, "core": 2, "upgraded": 3, "optimized": 4, "cedh": 5}.get(br), "level": br,
                        "family": r["name"].split("__")[0], "split_hint": split})
    return out


def is_test(cmds: list[str], test_cmds: set[str]) -> bool:
    key = " + ".join(sorted(cmds))
    return key in test_cmds or int(hashlib.md5(key.encode()).hexdigest(), 16) % 5 == 0


def first_test_commanders() -> set[str]:
    p = os.path.join(ROOT, "data", "train", "test.jsonl")
    out = set()
    for line in open(p):
        r = json.loads(line)
        if r["task"] == "deck" and r.get("commander"):
            out.add(" + ".join(sorted(x.strip() for x in r["commander"].split(" + "))))
    return out


# --------------------------------------------------------------------------- EDHREC baseline
_EDH: dict = {}


def edhrec_for(cmds: list[str]) -> dict[str, dict]:
    key = tuple(sorted(cmds))
    if key not in _EDH:
        try:
            _EDH[key] = edhrec_cards(fetch_edhrec(list(key), cache_hours=24 * 365))
        except Exception:                                        # noqa: BLE001
            _EDH[key] = {}
        time.sleep(0.05)
    return _EDH[key]


def edhrec_rank(cmds, v, gap=None, k=20, exclude=()):
    """EDHREC's most-included cards for the commander that are legal here (and do the gap's job, if given)."""
    room = deckai.gc_room_for(v)
    out = []
    for n, info in sorted(edhrec_for(cmds).items(), key=lambda x: -x[1]["inclusion"]):
        c = v.db.get(n)
        if not c or n in exclude or deckai.legal_for(c, v, None, room):
            continue
        if gap and not deckai.fits(c, gap, v):
            continue
        out.append(c.name)
        if len(out) >= k:
            break
    return out


# --------------------------------------------------------------------------- shortlists
class Pool:
    """Fitting-card search over the whole card pool, cached per gap signature."""

    def __init__(self, db: BulkDB):
        self.cards = [c for c in db.pool() if not ("Basic" in c.type_line and "Land" in c.type_line)]
        self.cache: dict = {}

    def fitting(self, v, gap):
        key = (gap["id"], frozenset(v.ci), v.tribe, gap.get("color"))
        if key not in self.cache:
            self.cache[key] = [c for c in self.cards if deckai.fits(c, gap, v) and set(c.color_identity) <= v.ci]
        return self.cache[key]


def shortlist(v, gap, pool: Pool, coplay, cmds, n_rules=12, n_edh=8, exclude=()):
    """What the model chooses from: the no-model ranker's best, plus EDHREC's most-played that fit."""
    ex = set(exclude)
    ranked = deckai.candidates(v, gap, pool.fitting(v, gap), coplay, k=60, exclude=ex, edh=edhrec_for(cmds))
    names = [c["name"] for c in ranked[:n_rules]]
    for n in edhrec_rank(cmds, v, gap, k=40, exclude=ex):
        if len(names) >= n_rules + n_edh:
            break
        if n not in names:
            names.append(n)
    for c in ranked[n_rules:]:
        if len(names) >= n_rules + n_edh:
            break
        if c["name"] not in names:
            names.append(c["name"])
    info = {c["name"]: c for c in ranked}
    out = []
    for n in names:
        c = v.db.get(n)
        out.append(info.get(n) or {"name": n, "mv": c.mv, "type": c.type_line, "text": re.sub(r"\s+", " ", c.oracle or "")[:220],
                                    "score": -9, "why": []})
    rng = random.Random(hash((v.commanders[0], gap["id"])) & 0xffff)
    shuffled = out[:]
    rng.shuffle(shuffled)                                   # the model sees them in no particular order
    return out, shuffled


# --------------------------------------------------------------------------- case generators
def mask_targets(v) -> list[dict]:
    """Jobs in this deck with enough cards to hide some."""
    out = []
    for k in v.themes:
        n = sum(q for c, q in v.nonland if v.hits.get(c.name, {}).get(k) in ("payoff", "both"))
        if n >= 5:
            out.append({"id": f"payoff:{k}", "kind": "payoff", "theme": k, "need": 3, "why": f"{deckai.theme_label(k)} payoffs"})
        n = sum(q for c, q in v.nonland if v.hits.get(c.name, {}).get(k) in ("enabler", "both"))
        if n >= 8 and k not in ("spells", "enchantments", "draw"):
            out.append({"id": f"enabler:{k}", "kind": "enabler", "theme": k, "need": 3, "why": f"cards that feed {deckai.theme_label(k)}"})
    for r in ("removal", "ramp", "draw", "protection", "recursion"):
        if v.roles[r] >= (6 if r in ("removal", "ramp", "draw") else 4):
            out.append({"id": f"role:{r}", "kind": "role", "role": r, "need": 3, "why": deckai.ROLE_LABEL[r]})
    return out


def make_masked(deck, db, rng):
    v = deckai.DeckView(deck["commanders"], deck["cards"], db, deck.get("bracket"))
    t = mask_targets(v)
    if not t:
        return None
    rng.shuffle(t)
    for target in t:
        fitting = [c.name for c, q in v.nonland if deckai.fits(c, target, v) and c.name not in v.commanders]
        if len(fitting) >= 5:
            break
    else:
        return None
    k = max(3, min(6, len(fitting) // 2))
    removed = rng.sample(sorted(fitting), k)
    cards = {n: q for n, q in deck["cards"].items() if n not in removed}
    return {"type": "masked", "deck": deck["id"], "commanders": deck["commanders"], "bracket": v.bracket, "cards": cards,
            "removed": removed, "target": target, "full": deck["cards"]}


def make_history(deck, db):
    if deck["src"] != "archidekt" or not deck.get("created"):
        return None
    t0 = time.mktime(time.strptime(deck["created"][:19], "%Y-%m-%dT%H:%M:%S"))
    late = []
    for n, a in deck["added"].items():
        if not a:
            continue
        t = time.mktime(time.strptime(a[:19], "%Y-%m-%dT%H:%M:%S"))
        c = db.get(n)
        if t - t0 > 21 * DAY and c and not c.is_land:
            late.append(n)
    if not (4 <= len(late) <= 30):
        return None
    cards = {n: q for n, q in deck["cards"].items() if n not in late}
    return {"type": "history", "deck": deck["id"], "commanders": deck["commanders"], "bracket": deck.get("bracket"),
            "cards": cards, "added": sorted(late)}


def make_versions(avg: list[dict]):
    fam = defaultdict(dict)
    for d in avg:
        if d.get("level"):
            fam[d["family"]][d["level"]] = d
    out = []
    for f, lv in fam.items():
        lo = lv.get("core") or lv.get("exhibition")
        hi = lv.get("optimized") or lv.get("upgraded")
        if not lo or not hi:
            continue
        adds = sorted(set(hi["cards"]) - set(lo["cards"]))
        cuts = sorted(set(lo["cards"]) - set(hi["cards"]))
        if len(adds) < 5:
            continue
        out.append({"type": "versions", "deck": lo["id"], "commanders": lo["commanders"], "bracket": lo["bracket"],
                    "target_bracket": hi["bracket"], "cards": lo["cards"], "added": adds, "cut": cuts, "split_hint": lo["split_hint"]})
    return out


def make_counts(deck, db):
    if not deck.get("bracket"):
        return None
    v = deckai.DeckView(deck["commanders"], deck["cards"], db, deck["bracket"])
    target = {r: v.roles[r] for r in deckai.COUNT_ROLES if r != "lands"}
    target["lands"] = v.lands
    hide = {n for n, q in deck["cards"].items() if (role_tags(db.get(n)) & set(deckai.COUNT_ROLES))}
    return {"type": "counts", "deck": deck["id"], "commanders": deck["commanders"], "bracket": deck["bracket"],
            "cards": {n: q for n, q in deck["cards"].items() if n not in hide and not db.get(n).is_land},
            "target": target}


def make_mulligans(deck, rng, hands=4, games=160):
    """Hands labelled by the simulator: keep if keeping it finishes no slower than the deck's average."""
    import simkit
    try:
        sim = simkit.build_sim(deck["commanders"], deck["cards"])
    except Exception:                                            # noqa: BLE001
        return []
    if sim is None:
        return []
    base = simkit.deck_value(sim, games * 2, seed=5)
    if base >= 10.9:
        return []                                                # the deck never wins: nothing to learn
    real = [c for c in sim.cards if c != "(empty slot)"]
    out = []
    for i in range(hands):
        hand = rng.sample(real, 7)
        val = simkit.hand_value(sim, hand, games, seed=100 + i)
        if math.isnan(val):
            continue
        out.append({"type": "mulligan", "deck": deck["id"], "commanders": deck["commanders"], "bracket": deck.get("bracket"),
                    "cards": deck["cards"], "hand": hand, "keep_turn": round(val, 3), "deck_turn": round(base, 3),
                    "keep": val <= base + 0.15})
    return out


def make_explain(deck, games=500):
    import simkit
    try:
        sim = simkit.build_sim(deck["commanders"], deck["cards"])
    except Exception:                                            # noqa: BLE001
        return None
    if sim is None:
        return None
    res = sim.run(games, seed=3)
    wins = sum(res.by_kit.values())
    if wins < games * 0.15:
        return None
    lines = []
    kits = {k.name: k for k in sim.p.kits}
    have = set(sim.cards) | set(deck["commanders"])
    for name, w in res.by_kit.most_common(4):
        k = kits.get(name)
        cards = []
        if k:
            for slot in k.slots:
                pick = next((n for n in slot if n in have), None)
                if pick:
                    cards.append(pick)
        if not cards:
            cards = _threshold_cards(name, sim, deck)
        lines.append({"name": name, "cards": cards, "share": round(w / wins, 3), "route": name})
    turns = sorted(t for t, n in res.first_win.items() for _ in range(n))
    speed = {"median": turns[len(turns) // 2] if turns else None, "t8": round(sum(n for t, n in res.first_win.items() if t <= 8) / games, 3)}
    return {"type": "explain", "deck": deck["id"], "commanders": deck["commanders"], "bracket": deck.get("bracket"),
            "cards": deck["cards"], "lines": lines, "speed": speed}


_ROUTE_KEYS = {
    "poison": ("poison", "proliferate"),
    "commander damage": ("gear", "self_pump", "pump"),
    "mill": ("mill", "mill_mult"),
    "damage": ("drain", "attack_drain", "burn", "pinger", "slug", "hit_drain", "death_drain", "etb_drain", "token_drain",
               "landfall_drain", "creature_etb_power", "damage_mult", "double_loss", "anthem", "tokens", "extra_combat"),
}


def _threshold_cards(route: str, sim, deck) -> list[str]:
    """For wins by totals (damage, poison, mill), the deck's cards that push that total."""
    from goldfish import battle
    keys = next((v for k, v in _ROUTE_KEYS.items() if k in route), _ROUTE_KEYS["damage"])
    scored = []
    for n in dict.fromkeys(list(deck["commanders"]) + list(deck["cards"])):
        c = sim.db.get(n)
        if not c or c.is_land:
            continue
        try:
            e = battle.read(c)
        except Exception:                                        # noqa: BLE001
            continue
        hit = [k for k in keys if e.get(k)]
        if hit:
            scored.append((n in deck["commanders"], len(hit), -(c.edhrec_rank or 99999), n))
    scored.sort(reverse=True)
    return [x[3] for x in scored[:4]]


# --------------------------------------------------------------------------- prompts for each case
def prompts_for(case, db, pool, coplay):
    """[(prompt id, {system, user}, extra)] for one case."""
    v = deckai.DeckView(case["commanders"], case["cards"], db, case.get("bracket"))
    out = []
    if case["type"] == "masked":
        gaps = deckai.find_gaps(v)
        case["gaps"] = [g["id"] for g in gaps]
        if gaps:
            out.append((f"{case['id']}/gaps", deckai.gap_prompt(v, gaps[:8]), {"ids": [g["id"] for g in gaps[:8]]}))
        tgt = dict(case["target"])
        det = next((g for g in gaps if g["id"] == tgt["id"]), None)
        tgt["why"] = det["why"] if det else f"this deck is short of {tgt['why']}"
        ranked, shown = shortlist(v, tgt, pool, coplay, case["commanders"])
        case["shortlist"] = [c["name"] for c in ranked]
        out.append((f"{case['id']}/rank", deckai.rank_prompt(v, tgt, shown, pick=8), {"allowed": case["shortlist"]}))
    elif case["type"] in ("history", "versions"):
        gaps = deckai.find_gaps(v)[:4]
        case["gaps"] = [g["id"] for g in gaps]
        case["shortlists"] = {}
        for g in gaps:
            ranked, shown = shortlist(v, g, pool, coplay, case["commanders"], n_rules=8, n_edh=6)
            case["shortlists"][g["id"]] = [c["name"] for c in ranked]
            out.append((f"{case['id']}/rank/{g['id']}", deckai.rank_prompt(v, g, shown, pick=5), {"allowed": case["shortlists"][g["id"]]}))
        if case["type"] == "versions":
            cuts = deckai.cut_scores(v, coplay)[:20]
            case["cut_list"] = [c["name"] for c in cuts]
            rng = random.Random(len(case["cut_list"]))
            shown = cuts[:]
            rng.shuffle(shown)
            out.append((f"{case['id']}/cuts", deckai.cut_prompt(v, shown, pick=8), {"allowed": case["cut_list"]}))
    elif case["type"] == "counts":
        out.append((f"{case['id']}/counts", deckai.counts_prompt(v, case["bracket"], hide_roles=True), {}))
    elif case["type"] == "mulligan":
        out.append((f"{case['id']}/mull", deckai.mull_prompt(v, case["hand"]), {}))
    elif case["type"] == "explain":
        out.append((f"{case['id']}/explain", deckai.explain_prompt(v, case["lines"], case["speed"]), {}))
    return out


# --------------------------------------------------------------------------- building
def load_all(a):
    db = BulkDB(a.bulk)
    arch = load_archidekt(a.archidekt, db) if a.archidekt else []
    avg = load_averages(db)
    test_cmds = first_test_commanders()
    return db, arch, avg, test_cmds


def coplay_for(decks):
    return deckai.CoPlay([set(d["cards"]) | set(d["commanders"]) for d in decks])


def build(a, split: str):
    db, arch, avg, test_cmds = load_all(a)
    want_test = split == "test"
    mine = [d for d in arch if is_test(d["commanders"], test_cmds) == want_test]
    # co-play statistics only ever come from training decks (real ones and averages)
    train_decks = [d for d in arch + avg if not is_test(d["commanders"], test_cmds)]
    coplay = coplay_for(train_decks)
    pool = Pool(db)
    rng = random.Random(42 if want_test else 7)
    cases = []
    lim = a.limit or 10 ** 9
    for d in mine:
        if sum(1 for c in cases if c["type"] == "masked") < lim:
            c = make_masked(d, db, rng)
            if c:
                cases.append(c)
        h = make_history(d, db)
        if h and sum(1 for c in cases if c["type"] == "history") < lim:
            cases.append(h)
        k = make_counts(d, db)
        if k and sum(1 for c in cases if c["type"] == "counts") < lim:
            cases.append(k)
    for c in make_versions([d for d in avg if is_test(d["commanders"], test_cmds) == want_test]):
        cases.append(c)
    sim_decks = [d for d in mine if d.get("bracket") and d["bracket"] >= 2]
    rng.shuffle(sim_decks)
    for d in sim_decks[: a.sim_decks]:
        cases += make_mulligans(d, rng, hands=a.hands)
        e = make_explain(d)
        if e:
            cases.append(e)
        print(f"sim {d['id']}: {sum(1 for c in cases if c['type'] == 'mulligan')} hands", file=sys.stderr, flush=True)
    for i, c in enumerate(cases):
        c["id"] = f"{c['type']}{i}"
    prompts = []
    for c in cases:
        for pid, p, extra in prompts_for(c, db, pool, coplay):
            prompts.append({"id": pid, "system": p["system"], "user": p["user"], **extra})
    return db, coplay, cases, prompts


def cmd_cases(a):
    db, coplay, cases, prompts = build(a, "test")
    os.makedirs(a.out, exist_ok=True)
    json.dump(cases, open(os.path.join(a.out, "cases.json"), "w"))
    with open(os.path.join(a.out, "prompts.jsonl"), "w") as f:
        for p in prompts:
            f.write(json.dumps(p) + "\n")
    print(json.dumps(Counter(c["type"] for c in cases)), len(prompts), "prompts")


def cmd_train(a):
    """Training examples: the same tasks on training commanders, with the answers real decks give."""
    db, coplay, cases, prompts = build(a, "train")
    byid = {p["id"]: p for p in prompts}
    out = []
    for c in cases:
        if c["type"] == "masked":
            p = byid.get(f"{c['id']}/rank")
            hit = [n for n in c["shortlist"] if n in c["removed"]]
            if p and hit:
                v = deckai.DeckView(c["commanders"], c["full"], db, c.get("bracket"))
                why = {n: _why_line(n, c["target"], v, db) for n in hit}
                ans = {"picks": [{"card": n, "why": why[n]} for n in hit[:8]]}
                out.append(_ex("rank", p, ans))
            g = byid.get(f"{c['id']}/gaps")
            if g and c["target"]["id"] in g["ids"]:
                order = [c["target"]["id"]] + [i for i in g["ids"] if i != c["target"]["id"]]
                out.append(_ex("gaps", g, {"order": order}))
        elif c["type"] in ("history", "versions"):
            for gid, names in (c.get("shortlists") or {}).items():
                hit = [n for n in names if n in c["added"]]
                p = byid.get(f"{c['id']}/rank/{gid}")
                if p and hit:
                    out.append(_ex("rank", p, {"picks": [{"card": n, "why": "real builders added this to the deck later"} for n in hit[:5]]}))
            p = byid.get(f"{c['id']}/cuts")
            if p:
                hit = [n for n in c.get("cut_list", []) if n in c.get("cut", [])]
                if hit:
                    out.append(_ex("cuts", p, {"cuts": [{"card": n, "why": "stronger versions of this deck cut it"} for n in hit[:8]]}))
        elif c["type"] == "counts":
            p = byid.get(f"{c['id']}/counts")
            if p:
                out.append(_ex("counts", p, c["target"]))
        elif c["type"] == "mulligan":
            p = byid.get(f"{c['id']}/mull")
            if p:
                d = c["deck_turn"] - c["keep_turn"]
                why = (f"this hand wins about {abs(d):.1f} turns {'faster' if d > 0 else 'slower'} than a fresh seven")
                out.append(_ex("mull", p, {"keep": c["keep"], "why": why}))
        elif c["type"] == "explain":
            p = byid.get(f"{c['id']}/explain")
            if p:
                v = deckai.DeckView(c["commanders"], c["cards"], db, c.get("bracket"))
                out.append(_ex("explain", p, {"text": deckai.template_explain(v, c["lines"], c["speed"])}))
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "advice_train.jsonl"), "w") as f:
        for r in out:
            f.write(json.dumps(r) + "\n")
    json.dump(coplay.compact(), open(os.path.join(a.out, "coplay.json"), "w"))
    print(json.dumps(Counter(r["task"] for r in out)))


def _why_line(n, target, v, db):
    c = db.get(n)
    h = deckai.theme_hits(c, v.tribe)
    base_label = deckai.theme_label(target.get("theme", "")) if target.get("theme") else deckai.ROLE_LABEL.get(target.get("role"), "")
    also = [deckai.theme_label(t) for t in v.themes if t in h and t != target.get("theme") and deckai.theme_label(t) != base_label]
    base = {"payoff": f"pays off the deck's {deckai.theme_label(target.get('theme', ''))}",
            "enabler": f"feeds the deck's {deckai.theme_label(target.get('theme', ''))}",
            "role": f"adds {deckai.ROLE_LABEL.get(target.get('role'), target.get('role'))}"}.get(target["kind"], "fills the gap")
    return base + (f" and also helps {', '.join(also)}" if also else "") + (f"; {c.mv:g} mana" if c.mv <= 2 else "")


def _ex(task, p, answer):
    return {"task": task, "messages": [{"role": "system", "content": p["system"]}, {"role": "user", "content": p["user"]},
                                        {"role": "assistant", "content": json.dumps(answer)}]}


# --------------------------------------------------------------------------- scoring
def recall(got, want):
    return len(set(got) & set(want)) / max(1, len(set(want)))


def cmd_score(a):
    db = BulkDB(a.bulk)
    cp = os.path.join(a.cases, "cases.json")
    cases = json.load(gzip.open(cp + ".gz", "rt") if not os.path.exists(cp) else open(cp))
    answers = json.load(open(a.answers)) if a.answers else {}            # {tag: {prompt id: text}}
    tags = ["rules", "edhrec", "random"] + list(answers)
    rng = random.Random(9)
    # real players of each test commander (for "plausible" picks)
    played = defaultdict(Counter)
    if a.archidekt:
        for d in load_archidekt(a.archidekt, db):
            played[" + ".join(sorted(d["commanders"]))].update(d["cards"])
    R = defaultdict(lambda: defaultdict(list))
    fills = []
    for c in cases:
        v = deckai.DeckView(c["commanders"], c["cards"], db, c.get("bracket"))
        key = " + ".join(sorted(c["commanders"]))
        edh_top50 = set(edhrec_rank(c["commanders"], v, None, k=50))
        if c["type"] == "masked":
            ids = c.get("gaps") or []
            tgt = c["target"]["id"]
            for t in tags:
                if t == "rules":
                    order = ids
                elif t in answers and f"{c['id']}/gaps" in answers[t]:
                    order = deckai.parse_order(answers[t][f"{c['id']}/gaps"], ids)
                else:
                    continue
                R["gap_found_top3"][t].append(tgt in order[:3])
                R["gap_found_top1"][t].append(tgt in order[:1])
            picks = _picks(c, "rank", tags, answers, v, c["target"], c.get("shortlist") or [], rng, k=8)
            others = played[key].copy()
            for n in c["removed"]:
                others[n] -= 1                                   # this deck's own copy doesn't count
            for t, got in picks.items():
                R["masked_exact@8"][t].append(recall(got, c["removed"]))
                R["masked_plausible@8"][t].append(sum(1 for n in got if others[n] > 0 or n in c["removed"]) / max(1, len(got)))
                hits = [n for n in got if n in c["removed"] or others[n] > 0]
                R["hits_outside_edhrec_top50"][t].append(sum(1 for n in hits if n not in edh_top50) / max(1, len(hits)) if hits else 0)
            R["shortlist_contains_removed"]["shortlist"].append(recall(c.get("shortlist") or [], c["removed"]))
            if len(fills) < a.fill_decks:
                fills.append((c, {t: got[: len(c["removed"])] for t, got in picks.items()}))
        elif c["type"] in ("history", "versions"):
            got_by = defaultdict(list)
            for gid, names in (c.get("shortlists") or {}).items():
                g = {"id": gid}
                for t, got in _picks(c, f"rank/{gid}", tags, answers, v, g, names, rng, k=5).items():
                    got_by[t] += got
            for t in tags:
                got_by.setdefault(t, [])
            got_by["edhrec"] = edhrec_rank(c["commanders"], v, None, k=20)
            for t, got in got_by.items():
                R[f"{c['type']}_adds_recall@20"][t].append(recall(got[:20], c["added"]))
            if c["type"] == "versions":
                cl = c.get("cut_list") or []
                cut_by = {"rules": cl[:8], "random": rng.sample(sorted(c["cards"]), 8)}
                inc = edhrec_for(c["commanders"])
                nonland = [n for n in c["cards"] if not db.get(n).is_land]
                cut_by["edhrec"] = sorted(nonland, key=lambda n: (inc.get(n) or {}).get("inclusion", 0))[:8]
                for t in answers:
                    if f"{c['id']}/cuts" in answers[t]:
                        cut_by[t] = [p["card"] for p in deckai.parse_picks(answers[t][f"{c['id']}/cuts"], cl, "cuts")][:8]
                for t, got in cut_by.items():
                    R["versions_cut_precision@8"][t].append(len(set(got) & set(c["cut"])) / max(1, len(got)))
        elif c["type"] == "counts":
            norm = deckai_norm(c["bracket"])
            preds = {"rules": norm}
            for t in answers:
                if f"{c['id']}/counts" in answers[t]:
                    preds[t] = deckai.parse_counts(answers[t][f"{c['id']}/counts"])
            for t, p in preds.items():
                if p is None:
                    R["counts_parsed"][t].append(0)
                    continue
                R["counts_parsed"][t].append(1)
                R["counts_mean_abs_error"][t].append(sum(abs(p[r] - c["target"][r]) for r in deckai.COUNT_ROLES) / len(deckai.COUNT_ROLES))
                R["counts_removal_abs_error"][t].append(abs(p["removal"] - c["target"]["removal"]))
        elif c["type"] == "mulligan":
            calls = {"rules": _rule_keep(c, db)}
            for t in answers:
                if f"{c['id']}/mull" in answers[t]:
                    calls[t] = deckai.parse_keep(answers[t][f"{c['id']}/mull"])
            for t, k in calls.items():
                if k is None:
                    R["mull_agree"][t].append(0)
                    continue
                R["mull_agree"][t].append(k == c["keep"])
                # turns lost: keeping a bad hand costs (keep - deck); mulliganing a good one costs (deck - keep)
                lost = max(0.0, c["keep_turn"] - c["deck_turn"]) if k else max(0.0, c["deck_turn"] - c["keep_turn"])
                R["mull_turns_lost"][t].append(lost)
        elif c["type"] == "explain":
            texts = {"rules": deckai.template_explain(v, c["lines"], c["speed"])}
            for t in answers:
                if f"{c['id']}/explain" in answers[t]:
                    d = deckai._json(answers[t][f"{c['id']}/explain"]) or {}
                    texts[t] = d.get("text") or ""
            for t, txt in texts.items():
                f = deckai.faithful(txt, v, c["lines"])
                R["explain_faithful"][t].append(f["ok"])
                R["explain_covers_top_lines"][t].append(f["covers_top_lines"])
    out = {m: {t: round(sum(map(float, xs)) / len(xs), 3) for t, xs in by.items() if xs} for m, by in R.items()}
    nc = os.path.join(ROOT, "bench", "new_cards.json")
    if os.path.exists(nc):
        out["new_cards"] = _new_cards(json.load(open(nc))["cards"], db, answers)
    out["n"] = dict(Counter(c["type"] for c in cases))
    if a.fill_decks and fills:
        out["fill_speed"] = _fill(fills, db, a.fill_games)
    if getattr(a, "blind", None) and a.blind_model in answers:
        _blind(cases, answers[a.blind_model], db, a.blind)
    json.dump(out, open(a.out, "w"), indent=1)
    print(json.dumps(out, indent=1))


def _blind(cases, ans, db, path, n=40):
    """Pairs for web/rate.html: the model's picks vs EDHREC's for the same gap, sides shuffled."""
    rng = random.Random(4)
    items = []
    for c in cases:
        if c["type"] != "masked" or f"{c['id']}/rank" not in ans:
            continue
        v = deckai.DeckView(c["commanders"], c["cards"], db, c.get("bracket"))
        k = 5
        ai = deckai.parse_picks(ans[f"{c['id']}/rank"], c.get("shortlist") or [])[:k]
        edh = edhrec_rank(c["commanders"], v, c["target"], k=k)
        if len(ai) < 3 or len(edh) < 3 or {p["card"] for p in ai} == set(edh):
            continue
        a_is = rng.choice(["ai", "edhrec"])
        L = {"ai": ai, "edhrec": [{"card": n, "why": ""} for n in edh]}
        if a_is == "ai":
            for p in L["ai"]:
                p["why"] = ""                                    # reasons would give the AI away
        else:
            for p in L["ai"]:
                p["why"] = ""
        items.append({"id": c["id"], "commanders": c["commanders"], "bracket": c.get("bracket"),
                      "themes": ", ".join(deckai.theme_label(t) for t in v.themes), "gap": c["target"]["why"],
                      "a": L[a_is], "b": L["edhrec" if a_is == "ai" else "ai"], "a_is": a_is})
    rng.shuffle(items)
    json.dump({"items": items[:n]}, open(path, "w"))


def _new_cards(gold, db, answers):
    """Fresh cards (released after all training data): rules engine, each model, and rules first + vetted model."""
    from goldfish import aireads, battle
    import bench_impact as B
    battle._read.cache_clear()
    rules = {n: json.loads(json.dumps(battle.read(db.get(n)), default=list)) if db.get(n) else {} for n in gold}
    res = {"rules": B.card_behaviour(rules, gold)}
    for t, ans in answers.items():
        got = {n: ans.get("newcard/" + n) for n in gold}
        if not any(got.values()):
            continue
        parsed = {n: aireads.parse_answer(x) if x else None for n, x in got.items()}
        res[t] = B.card_behaviour({n: v for n, v in parsed.items()}, gold)
        combo = {}
        for n in gold:
            if rules[n]:
                combo[n] = rules[n]
            else:
                e = parsed.get(n) or {}
                combo[n] = aireads.vet(e, db.get(n).oracle if db.get(n) else "")[0] if e else {}
        res["rules+" + t] = B.card_behaviour(combo, gold)
    return res


def deckai_norm(bracket):
    from goldfish.suggest import bracket_norms
    n = bracket_norms().get(str(bracket or 3)) or {}
    return {r: (n.get(r) or {}).get("typical", 0) for r in deckai.COUNT_ROLES}


def _rule_keep(c, db):
    lands = sum(1 for n in c["hand"] if db.get(n) and db.get(n).is_land)
    return 2 <= lands <= 5


def _picks(c, suffix, tags, answers, v, gap, allowed, rng, k):
    out = {}
    for t in tags:
        if t == "rules":
            out[t] = allowed[:k]                                 # shortlist order = the no-model ranker (then EDHREC fill)
        elif t == "edhrec":
            if gap.get("kind"):
                out[t] = edhrec_rank(c["commanders"], v, gap, k=k)
            else:
                out[t] = [n for n in allowed if n in edhrec_for(c["commanders"])][:k]
        elif t == "random":
            out[t] = rng.sample(allowed, min(k, len(allowed))) if allowed else []
        elif f"{c['id']}/{suffix}" in answers.get(t, {}):
            out[t] = [p["card"] for p in deckai.parse_picks(answers[t][f"{c['id']}/{suffix}"], allowed)][:k]
    return out


def _fill(fills, db, games):
    import simkit
    res = defaultdict(list)
    for c, by in fills:
        full = simkit.goldfish(c["commanders"], c["full"], games)
        if not full:
            continue
        for t, got in by.items():
            cards = dict(c["cards"])
            for n in got:
                cards[n] = 1
            r = simkit.goldfish(c["commanders"], cards, games)
            if r:
                res[t].append(r["mean_turn"] - full["mean_turn"])
        print(f"fill {c['id']}", file=sys.stderr, flush=True)
    return {t: {"turns_slower_than_original": round(sum(x) / len(x), 3), "decks": len(x)} for t, x in res.items()}


def cmd_prefs(a):
    """Preference pairs judged by the simulator, for theme gaps only (a goldfish can't value interaction).

    A training deck loses some payoff/enabler cards; two refills from the same shortlist are played out
    (the no-model ranker's picks vs EDHREC's most-played picks for that gap) and the faster refill is
    the preferred answer to the same prompt. Pairs closer than --margin turns (default 0.3; both refills play the same shuffles) are dropped.
    """
    import simkit
    db, arch, avg, test_cmds = load_all(a)
    train = [d for d in arch if not is_test(d["commanders"], test_cmds) and (d.get("bracket") or 0) >= 3]
    coplay = coplay_for([d for d in arch + avg if not is_test(d["commanders"], test_cmds)])
    pool = Pool(db)
    rng = random.Random(21)
    rng.shuffle(train)
    out_path = os.path.join(a.out, "advice_prefs.jsonl")
    os.makedirs(a.out, exist_ok=True)
    done = 0
    with open(out_path, "a") as f:
        for d in train:
            if done >= (a.limit or 300):
                break
            c = make_masked(d, db, rng)
            if not c or c["target"]["kind"] == "role":
                continue
            full = simkit.goldfish(c["commanders"], c["full"], 150)
            if not full or full["mean_turn"] > 9.5:
                continue                                         # decks that rarely win can't tell refills apart
            v = deckai.DeckView(c["commanders"], c["cards"], db, c.get("bracket"))
            tgt = dict(c["target"])
            tgt["why"] = f"this deck is short of {tgt['why']}"
            ranked, shown = shortlist(v, tgt, pool, coplay, c["commanders"])
            names = [x["name"] for x in ranked]
            k = len(c["removed"])
            a_set = names[:k]
            b_set = [n for n in edhrec_rank(c["commanders"], v, tgt, k=40) if n in names][:k]
            if len(b_set) < k or set(a_set) == set(b_set):
                continue
            ra = simkit.goldfish(c["commanders"], {**c["cards"], **{n: 1 for n in a_set}}, a.games)
            rb = simkit.goldfish(c["commanders"], {**c["cards"], **{n: 1 for n in b_set}}, a.games)
            if not ra or not rb or abs(ra["mean_turn"] - rb["mean_turn"]) < a.margin or min(ra["mean_turn"], rb["mean_turn"]) >= 10.9:
                continue
            good, bad = (a_set, b_set) if ra["mean_turn"] < rb["mean_turn"] else (b_set, a_set)
            p = deckai.rank_prompt(v, tgt, shown, pick=k)
            fmt = lambda xs: json.dumps({"picks": [{"card": n, "why": _why_line(n, tgt, v, db)} for n in xs]})
            f.write(json.dumps({"prompt": [{"role": "system", "content": p["system"]}, {"role": "user", "content": p["user"]}],
                                "chosen": fmt(good), "rejected": fmt(bad), "turns": [ra["mean_turn"], rb["mean_turn"]]}) + "\n")
            f.flush()
            done += 1
            print(f"pair {done}: {ra['mean_turn']:.2f} vs {rb['mean_turn']:.2f}", file=sys.stderr, flush=True)


def cmd_tune(a):
    """Fit the no-model ranker's weights on masked TRAINING decks (never the test commanders)."""
    db, arch, avg, test_cmds = load_all(a)
    train = [d for d in arch if not is_test(d["commanders"], test_cmds)]
    rng = random.Random(3)
    rng.shuffle(train)
    fit_decks = train[: a.limit or 300]
    others = train[a.limit or 300:] + [d for d in avg if not is_test(d["commanders"], test_cmds)]
    coplay = coplay_for(others)                       # co-play from decks other than the ones we fit on
    pool = Pool(db)
    rows = []
    for d in fit_decks:
        c = make_masked(d, db, rng)
        if not c:
            continue
        v = deckai.DeckView(c["commanders"], c["cards"], db, c.get("bracket"))
        cands = deckai.candidates(v, c["target"], pool.fitting(v, c["target"]), coplay, k=150, edh=edhrec_for(c["commanders"]))
        rows.append(([x["f"] for x in cands], [x["name"] in c["removed"] for x in cands], len(c["removed"])))
    print(len(rows), "masked training decks", file=sys.stderr)
    keys = list(deckai.WEIGHTS)

    def score(w):
        tot = 0.0
        for fs, hit, n in rows:
            order = sorted(range(len(fs)), key=lambda i: -sum(w[k] * fs[i][k] for k in keys))[:8]
            tot += sum(hit[i] for i in order) / n
        return tot / max(1, len(rows))
    w = dict(deckai.WEIGHTS)
    best = score(w)
    for rnd in range(4):
        for k in keys:
            for step in (-1.0, -0.5, -0.25, 0.25, 0.5, 1.0, 2.0):
                t = dict(w)
                t[k] = max(0.0, w[k] + step)
                s = score(t)
                if s > best + 1e-4:
                    best, w = s, t
        print(f"round {rnd}: recall@8 {best:.3f} {w}", file=sys.stderr, flush=True)
    json.dump({"weights": w, "train_recall@8": round(best, 3), "decks": len(rows)}, open(a.out, "w"), indent=1)
    print(json.dumps(w))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("cases", "train", "score", "tune", "prefs"):
        s = sub.add_parser(name)
        s.add_argument("--bulk", required=True)
        s.add_argument("--archidekt")
        s.add_argument("--out", required=True)
        s.add_argument("--limit", type=int, default=0)
        s.add_argument("--sim-decks", type=int, default=40)
        s.add_argument("--hands", type=int, default=4)
        if name == "prefs":
            s.add_argument("--games", type=int, default=500)
            s.add_argument("--margin", type=float, default=0.3, help="turns apart for a pair to count")
        if name == "score":
            s.add_argument("--cases", required=True)
            s.add_argument("--answers")
            s.add_argument("--fill-decks", type=int, default=40)
            s.add_argument("--fill-games", type=int, default=300)
            s.add_argument("--blind", help="write web/rate.html's pairs here")
            s.add_argument("--blind-model", default="draw-seven-qwen3-4b-v2")
    a = ap.parse_args()
    {"cases": cmd_cases, "train": cmd_train, "score": cmd_score, "tune": cmd_tune, "prefs": cmd_prefs}[a.cmd](a)


if __name__ == "__main__":
    main()
