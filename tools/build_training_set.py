"""Build the fine-tuning set for the draw-seven model.

Two tasks, both checked by the simulator or by hand:
  card  card text -> effects JSON (docs/CARD_SCHEMA.md). Targets: the text readers where they read a
        card, hand-checked readings (data/card_effects.json) where they don't; cards the readers miss
        that nobody checked are left out rather than taught as "nothing".
  deck  decklist -> analysis JSON: bracket, winning lines and their share of wins, goldfish speed, role
        counts against the bracket's norms, and advice derived from those numbers.

Held out for the benchmark: a quarter of the hand-checked cards, and every deck whose commander is in
the test split (so test decks are for commanders the model never saw).

    python tools/build_training_set.py CARD_DECK_DIRS... --sims tagbench.json bsim.json --out data/train
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import random
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from goldfish import battle                                  # noqa: E402
from goldfish.cards import CardDB                            # noqa: E402
from goldfish.decklist import parse_text                     # noqa: E402
from goldfish.engines import etb_drain                       # noqa: E402
from goldfish.profile import read_drains                     # noqa: E402
from goldfish.suggest import (BRACKETS, FAST_MANA_GC, NORM_ROLES, deck_bracket, norm_check,  # noqa: E402
                              role_tags)

SCHEMA = open(os.path.join(ROOT, "docs", "CARD_SCHEMA.md")).read()
CARD_SYSTEM = "Read this Magic card for the draw-seven goldfish simulator. Reply with its effects as JSON, or {} if none help win."
DECK_SYSTEM = ("You analyse Magic: The Gathering Commander decks. Given the commander and the list, reply with one JSON "
               "object: the deck's bracket (1-5), how it wins (lines and routes with their share of goldfish wins), "
               "how fast (share of games won by turns 6, 8 and 10 against three 40-life opponents), its role counts "
               "against what decks at its bracket run, and concrete advice.")
STRONG = re.compile(
    r"deals? [^.]*damage to (each opponent|any target|target player|each player|that player|defending player|target opponent)"
    r"|(each opponent|target opponent|target player|defending player|that player) loses [^.]*life"
    r"|creatures you control[^.]* get \+|chosen type get \+|you control get \+"
    r"|(?<!controller )creates? [^.]*creature tokens?|\+1/\+1 counters? on|mills?|poison|toxic|infect|extra turn"
    r"|additional combat|double strike|you win the game|put [^.]*onto the battlefield|equal to (its|~'s) power")


def split(name: str, frac: int = 4) -> bool:
    """Deterministic test split: True for about 1 in `frac`."""
    return int(hashlib.md5(name.encode()).hexdigest(), 16) % frac == 0


def jsonable(x):
    if isinstance(x, dict):
        return {k: jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [jsonable(v) for v in x]
    if isinstance(x, set):
        return sorted(x)
    if isinstance(x, float) and x.is_integer():
        return int(x)
    return x


def card_prompt(c) -> str:
    pt = f"\nPower/toughness: {c.power:g}/{c.toughness:g}" if c.power is not None else ""
    return f"Card: {c.name}\nType: {c.type_line}\nCost: {c.mana_cost}{pt}\nText: {c.oracle}"


def raw_read(c) -> dict:
    """The text readers alone (no hand-checked readings)."""
    return battle._read(c.name, c.type_line or "", c.oracle or "", c.power, c.toughness, tuple(c.keywords or ()),
                        c.mana_cost or "", c.mv)


def deck_target(deck, db, res) -> dict:
    roles = {}
    lands = gc = fast = 0
    for n, q in deck.main.items():
        c = db.get(n)
        if c is None:
            continue
        if c.is_land:
            lands += q
        for r in role_tags(c):
            roles[r] = roles.get(r, 0) + q
        gc += q * bool(c.game_changer)
        fast += q * (n in FAST_MANA_GC)
    games = res["games"]
    lines, two_card = [], 0
    for k, v in sorted(res["by_kit"].items(), key=lambda kv: -kv[1]):
        share = round(v / games, 3)
        if share < 0.01:
            continue
        if k.startswith("Spellbook: "):
            cards = [x.strip() for x in k[len("Spellbook: "):].split(" + ")]
            two_card += len(cards) <= 2
            lines.append({"line": cards, "share": share})
        else:
            lines.append({"route": k.replace(" to lethal", ""), "share": share})
        if len(lines) >= 6:
            break
    b = deck_bracket(gc, fast, two_card)
    bt = res["by_turn"]
    speed = {f"t{t}": round(bt[t - 1], 3) for t in (6, 8, 10) if len(bt) >= t}
    rows = norm_check(roles, lands, b)
    advice = []
    for x in rows:
        if x["verdict"] == "low" and x["role"] in ("interaction", "removal", "ramp", "draw", "lands"):
            advice.append(f"{x['label']}: {x['have']} is below most bracket {b} decks ({x['low']:g}-{x['high']:g}, typical "
                          f"{x['typical']:g}); add about {max(1, round(x['typical'] - x['have']))}.")
        elif x["verdict"] == "high" and x["role"] in ("lands",):
            advice.append(f"Lands: {x['have']} is more than most bracket {b} decks run ({x['high']:g}); cut one or two for spells.")
    if speed.get("t10", 1) < 0.15:
        advice.append("Slow to close: under 15% of goldfish games are won by turn 10. Add finishers or payoffs "
                      "for the main plan before more value cards.")
    if two_card and b < 4:
        advice.append("Has a two-card winning combo, which only brackets 4 and 5 allow.")
    lim = BRACKETS[b]["gc"]
    if lim is not None and gc > lim:
        advice.append(f"{gc} Game Changers is over bracket {b}'s limit of {lim}.")
    return {"bracket": b, "wins": lines, "speed": speed,
            "counts": {x["role"]: x["have"] for x in rows},
            "vs_bracket": {x["role"]: x["verdict"] for x in rows}, "advice": advice}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("decks", nargs="+", help="folders of decklists (*.txt)")
    ap.add_argument("--sims", nargs="*", default=[], help="sim results: tagbench JSON (list) or {path: result}")
    ap.add_argument("--labels", default=os.path.join(ROOT, "data", "card_effects.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "train"))
    ap.add_argument("--empty-share", type=float, default=0.35, help="share of 'nothing' examples among card examples")
    a = ap.parse_args()
    rng = random.Random(7)
    db = CardDB()
    paths = [p for d in a.decks for p in glob.glob(os.path.join(d, "*.txt"))]
    decks = {p: parse_text(open(p).read()) for p in paths}
    names = {n for d in decks.values() for n in set(d.main) | set(d.commanders)}
    db.ensure(names)
    labels = json.load(open(a.labels))
    os.makedirs(a.out, exist_ok=True)

    # ------------------------------------------------------------------ cards
    train, test, empties = [], [], []
    for n in sorted(names):
        c = db.get(n)
        if c is None or c.is_land or not c.oracle:
            continue
        msg = [{"role": "system", "content": CARD_SYSTEM}, {"role": "user", "content": card_prompt(c)}]
        raw = raw_read(c)
        extra = {}
        for d in read_drains(c, False):
            extra.setdefault("drain", []).append({k: v for k, v in d.items() if k not in ("card", "commander")})
        ed = etb_drain(c)
        if ed:
            extra["etb_drain"] = [ed[0], ed[1]]
        if c.name in labels:
            tgt = labels[c.name]
            rec = {"task": "card", "name": c.name, "messages": msg + [{"role": "assistant", "content": json.dumps(jsonable(tgt), separators=(",", ":"))}],
                   "checked": True, "raw": jsonable({**raw, **extra})}
            (test if split(c.name) else train).append(rec)
            continue
        got = {**raw, **extra}
        if not got and STRONG.search(battle.text(c)):
            continue                                   # a reader gap nobody checked: don't teach "nothing"
        rec = {"task": "card", "name": c.name, "messages": msg + [{"role": "assistant", "content": json.dumps(jsonable(got), separators=(",", ":"))}]}
        (empties if not got else train).append(rec)
    rng.shuffle(empties)
    n_full = sum(1 for r in train if r["messages"][-1]["content"] != "{}")
    train += empties[: int(n_full * a.empty_share / (1 - a.empty_share))]

    # ------------------------------------------------------------------ decks
    sims = {}
    for f in a.sims:
        j = json.load(open(f))
        if isinstance(j, list):
            for x in j:
                if x.get("result"):
                    sims[os.path.abspath(os.path.join(os.path.dirname(f), f"tagdecks/{x['slug']}.txt"))] = x["result"]
        else:
            for p, r in j.items():
                if r:
                    sims[os.path.abspath(os.path.join(os.path.dirname(f), p))] = r
    dtrain, dtest = [], []
    for p, d in decks.items():
        res = sims.get(os.path.abspath(p))
        if not res or not d.commanders:
            continue
        tgt = deck_target(d, db, res)
        listing = "\n".join(f"{q} {n}" for n, q in sorted(d.main.items()))
        user = f"Commander: {' + '.join(d.commanders)}\n\n{listing}"
        rec = {"task": "deck", "name": os.path.basename(p), "commander": d.commanders[0],
               "messages": [{"role": "system", "content": DECK_SYSTEM}, {"role": "user", "content": user},
                            {"role": "assistant", "content": json.dumps(tgt, separators=(",", ":"))}]}
        (dtest if split(d.commanders[0], 7) else dtrain).append(rec)
    train += dtrain
    test += dtest
    rng.shuffle(train)
    for name, rows in (("train", train), ("test", test)):
        with open(os.path.join(a.out, f"{name}.jsonl"), "w") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    cnt = lambda rows, t: sum(1 for r in rows if r["task"] == t)
    print(f"train: {cnt(train, 'card')} cards, {cnt(train, 'deck')} decks; test: {cnt(test, 'card')} checked cards, {cnt(test, 'deck')} decks")


if __name__ == "__main__":
    main()
