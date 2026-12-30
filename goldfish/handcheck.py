"""Keep or mulligan a specific seven: the simulator plays that exact hand against the deck's average."""

from __future__ import annotations

import random

EMPTY = "(empty slot)"


def hand_value(sim, hand: list[str], games: int = 200, seed: int = 11) -> float | None:
    """Mean finishing turn (a game with no win by the last turn counts as one turn past it)."""
    cap = sim.p.max_turn + 1
    rng = random.Random(seed)
    idx: dict[str, list[int]] = {}
    for i, n in enumerate(sim.cards):
        idx.setdefault(n, []).append(i)
    take = []
    for n in hand:
        free = [i for i in idx.get(n, []) if i not in take]
        if not free:
            return None
        take.append(free[0])
    rest = [i for i in range(len(sim.cards)) if i not in take]
    old, sim.mulligans = sim.mulligans, 0
    tot = 0.0
    try:
        for _ in range(games):
            rng.shuffle(rest)
            t, _k = sim.play(rng, index_order=take + rest)
            tot += t if t else cap
    finally:
        sim.mulligans = old
    return tot / games


def deck_value(sim, games: int = 400, seed: int = 13) -> float:
    cap = sim.p.max_turn + 1
    rng = random.Random(seed)
    return sum((sim.play(rng)[0] or cap) for _ in range(games)) / games


def check(sim, hand: list[str] | None = None, games: int = 200, seed: int | None = None) -> dict:
    rng = random.Random(seed)
    real = [c for c in sim.cards if c != EMPTY]
    hand = hand or rng.sample(real, 7)
    k = hand_value(sim, hand, games)
    if k is None:
        return {"hand": hand, "error": "Some of those cards aren't in the deck."}
    d = deck_value(sim, games * 2)
    return {"hand": hand, "keep_turn": round(k, 2), "deck_turn": round(d, 2), "keep": k <= d + 0.15,
            "lands": sum(1 for c in hand if sim.is_land.get(c, False)), "games": games}
