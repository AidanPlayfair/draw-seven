"""Automatic card evaluation and mulligan tuning, using paired simulations.

* best_adds: try each candidate card in your deck (in an empty slot, or in place of the card that
  matters least) and rank candidates by how many more games are set up to win.
* card_values: leave-one-out: replace each card with a blank and measure how much worse the deck gets.
* tune_mulligans: try keep rules and report which wins most.

Every variant plays the same shuffles as the baseline, so small differences are meaningful.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

from .cards import CardDB
from .profile import Profile
from .sim import EMPTY, Result, Simulator, run_parallel, wilson


@dataclass
class Variant:
    label: str
    result: Result
    delta: list[float]          # change in cumulative win rate per turn vs baseline (fraction)

    def gain(self, turn: int) -> float:
        return self.delta[turn - 1]


SIM_OPTS: dict = {}     # format, play/draw etc., set by the caller (see cli.py)


def _run(cards, commander, db, profile, games, seed, workers, mulligans=3, colors=True,
         keep=(3, 2), lands=None) -> Result:
    p = profile
    if lands:
        p = Profile(**{**profile.__dict__, "min_lands": lands[0], "max_lands": lands[1]})
    sim = Simulator(cards, commander, db, p, mulligans=mulligans, fmt=SIM_OPTS.get("fmt"))
    sim.check_colors = colors
    if "on_play" in SIM_OPTS:
        sim.on_play = SIM_OPTS["on_play"]
    sim.extra_hand = set(SIM_OPTS.get("extra_hand", ()))
    sim.keep7, sim.keep6 = keep
    res, _ = run_parallel(sim, games, seed, workers)
    return res


def _delta(a: Result, b: Result) -> list[float]:
    return [y - x for x, y in zip(a.cumulative(), b.cumulative())]


def card_values(cards, commander, db: CardDB, profile: Profile, games=2000, seed=1, workers=1,
                include_lands=False, colors=True, progress=None) -> tuple[Result, list[Variant]]:
    """Leave-one-out value of each distinct card (negative delta = the deck is worse without it)."""
    base = _run(cards, commander, db, profile, games, seed, workers, colors=colors)
    out = []
    names = sorted({c for c in cards if c != EMPTY})
    for i, name in enumerate(names):
        cd = db.get(name)
        if not include_lands and cd and cd.is_land:
            continue
        variant = list(cards)
        variant[variant.index(name)] = EMPTY
        r = _run(variant, commander, db, profile, games, seed, workers, colors=colors)
        out.append(Variant(name, r, _delta(base, r)))
        if progress:
            progress(i + 1, len(names), name)
    return base, out


def best_adds(cards, commander, db: CardDB, profile: Profile, candidates: list[str], games=2000, seed=1,
              workers=1, replace: str | None = None, colors=True, progress=None) -> tuple[Result, list[Variant], str | None]:
    """Try each candidate. Goes into an empty slot if there is one, else replaces `replace`."""
    base = _run(cards, commander, db, profile, games, seed, workers, colors=colors)
    if EMPTY in cards:
        slot, replaced = cards.index(EMPTY), None
    elif len(cards) < (SIM_OPTS["fmt"].deck_size if SIM_OPTS.get("fmt") else 99):
        cards = list(cards) + [EMPTY] * ((SIM_OPTS["fmt"].deck_size if SIM_OPTS.get("fmt") else 99) - len(cards))
        slot, replaced = cards.index(EMPTY), None
    else:
        if not replace or replace not in cards:
            raise ValueError("The deck is full: say which card the candidates replace (--replace).")
        slot, replaced = cards.index(replace), replace
    out = []
    for i, cand in enumerate(candidates):
        variant = list(cards)
        variant[slot] = cand
        r = _run(variant, commander, db, profile, games, seed, workers, colors=colors)
        out.append(Variant(cand, r, _delta(base, r)))
        if progress:
            progress(i + 1, len(candidates), cand)
    return base, out, replaced


MULL_GRID = {
    "mulligans": [0, 1, 2, 3],                      # 0 = keep any 7; 3 = free 7, then 6, then 5
    "keep7": [1, 2, 3],                             # 1 = right land count, 2 = key card, 3 = both
    "lands": [(2, 4), (1, 4), (2, 5), (3, 5), (2, 3)],
}


def tune_mulligans(cards, commander, db, profile, games=2000, seed=1, workers=1, colors=True,
                   progress=None) -> list[tuple[dict, Result]]:
    combos = list(itertools.product(MULL_GRID["mulligans"], MULL_GRID["keep7"], MULL_GRID["lands"]))
    out = []
    for i, (m, k7, lands) in enumerate(combos):
        if m == 0 and (k7, lands) != (3, (profile.min_lands, profile.max_lands)):
            continue  # with no mulligans the keep rule doesn't matter: run it once
        if k7 == 2 and lands != (profile.min_lands, profile.max_lands):
            continue  # "key card only" ignores the land range
        r = _run(cards, commander, db, profile, games, seed, workers, mulligans=m, colors=colors,
                 keep=(k7, min(2, k7)), lands=lands)
        out.append(({"mulligans": m, "keep7": k7, "min_lands": lands[0], "max_lands": lands[1]}, r))
        if progress:
            progress(i + 1, len(combos), f"{m} mulligans, keep score {k7}, lands {lands[0]}-{lands[1]}")
    return out


def describe_keep(cfg: dict) -> str:
    if cfg["mulligans"] == 0:
        return "never mulligan"
    rule = {1: f"{cfg['min_lands']}-{cfg['max_lands']} lands",
            2: "a key card",
            3: f"{cfg['min_lands']}-{cfg['max_lands']} lands and a key card"}[cfg["keep7"]]
    depth = {1: "free 7 only", 2: "down to 6", 3: "down to 5"}[cfg["mulligans"]]
    return f"keep 7s with {rule}; mulligan {depth}"


def ci_text(p: float, n: int) -> str:
    lo, hi = wilson(p, n)
    return f"{p:.1%} ({lo:.1%}–{hi:.1%})"
