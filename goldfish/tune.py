"""Mana-base tests: how many lands, and how often each colour is there by each turn."""

from __future__ import annotations

import random
from collections import Counter

from .sim import EMPTY, run_parallel
from . import optimize as opt

BASIC = {"W": "Plains", "U": "Island", "B": "Swamp", "R": "Mountain", "G": "Forest", "C": "Wastes"}


def colour_needs(cards, db) -> Counter:
    need = Counter()
    for n in cards:
        c = db.get(n)
        if c is None or c.is_land:
            continue
        for ch in (c.mana_cost or ""):
            if ch in "WUBRG":
                need[ch] += 1
    return need


def land_sweep(deck, prof, db, sim_for, games=2000, seed=1, span=3):
    """Win rate with the land count changed by -span..+span: lands are added as basics in the colour the
    spells need most (replacing the least valuable spells), and removed starting with basics."""
    base_cards = [n for n, k in deck.main.items() for _ in range(k)]
    vals = {}
    base_sim = sim_for(deck)
    base, _ = run_parallel(base_sim, games, seed, 1)
    # least valuable spells to swap out first: cards the simulator never counts get cut first
    spells = [n for n in dict.fromkeys(base_cards) if db.get(n) is not None and not db.get(n).is_land]
    roles = base_sim.roles
    spells.sort(key=lambda n: (bool(roles.get(n)), db.get(n).mv or 0), reverse=False)
    need = colour_needs(base_cards, db)
    order_cols = [c for c, _ in need.most_common()] or ["C"]
    lands = [n for n in base_cards if db.get(n) is not None and db.get(n).is_land]
    basics = [n for n in lands if n in BASIC.values()]
    out = []
    for d in range(-span, span + 1):
        cards = list(base_cards)
        if d > 0:
            cuts = [s for s in spells if s not in deck.commanders][:d]
            for i, cut in enumerate(cuts):
                cards[cards.index(cut)] = BASIC[order_cols[i % len(order_cols)]]
        elif d < 0:
            pool = basics + [x for x in lands if x not in basics]
            for x in pool[:(-d)]:
                cards[cards.index(x)] = EMPTY
        if d == 0:
            r = base
        else:
            dk = type(deck)(commanders=list(deck.commanders), main=Counter(cards), name=deck.name)
            sim = sim_for(dk)
            r, _ = run_parallel(sim, games, seed, 1)
        T = r.max_turn
        se = opt.paired_se(base, r)
        out.append({"lands": len(lands) + d, "change": d, "by_turn": r.cumulative(), "se": se,
                    "score": opt.objective_score([y - x for x, y in zip(base.cumulative(), r.cumulative())])})
    return out


def colour_odds(deck, db, sim, games=4000, seed=1, turns=(1, 2, 3, 4, 5)):
    """Chance of having a land (or mana rock/dork in hand) for each colour the spells need by each turn."""
    cards = [n for n, k in deck.main.items() for _ in range(k)]
    need = colour_needs(cards, db)
    rng = random.Random(seed)
    have = {c: Counter() for c in need}
    for _ in range(games):
        order, hsz = sim.deal(rng)
        if sim.on_play:
            hsz -= 1
        for t in turns:
            seen = order[: hsz + t]
            lands = [db.get(n) for n in seen if db.get(n) is not None and db.get(n).is_land][:t]
            prod = set()
            for c in lands:
                prod |= set(c.produced or "")
            for col in need:
                if col in prod:
                    have[col][t] += 1
    return {col: {str(t): round(have[col][t] / games, 3) for t in turns} for col in need}, dict(need)
