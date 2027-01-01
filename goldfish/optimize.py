"""Automatic card evaluation and mulligan tuning, using paired simulations.

* best_adds: try each candidate card in your deck (in an empty slot, or in place of the card that
  matters least) and rank candidates by how many more games are set up to win.
* card_values: leave-one-out: replace each card with a blank and measure how much worse the deck gets.
* tune_mulligans: try keep rules and report which wins most.

Every variant plays the same shuffles as the baseline, so small differences are meaningful.
"""

from __future__ import annotations

import math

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
    se: list | None = None      # standard error of each delta (same shuffles, game by game)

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
    sim.disruption = SIM_OPTS.get("disruption", "none")
    sim.keep7, sim.keep6 = keep
    res, _ = run_parallel(sim, games, seed, workers)
    return res


def _delta(a: Result, b: Result) -> list[float]:
    return [y - x for x, y in zip(a.cumulative(), b.cumulative())]


def paired_se(a: Result, b: Result) -> list[float]:
    """Standard error of b - a by turn. Both played the same shuffles, so it's the spread of the
    game-by-game differences, much smaller than two independent runs would give."""
    T = a.max_turn
    n = min(len(a.outcomes), len(b.outcomes))
    if n < 2:
        p = a.cumulative()[-1] if a.games else 0.0
        return [math.sqrt(max(p * (1 - p), 0.01) * 2 / max(1, a.games))] * T
    out = []
    for t in range(1, T + 1):
        s = s2 = 0
        for x, y in zip(a.outcomes[:n], b.outcomes[:n]):
            d = (1 if 0 < y <= t else 0) - (1 if 0 < x <= t else 0)
            s += d
            s2 += d * d
        m = s / n
        var = max(s2 / n - m * m, 0.0)
        out.append(math.sqrt(var / n) if var > 0 else 0.5 / n)
    return out


def sureness(delta: float, se: float) -> str:
    """'clear' (over 2 standard errors), 'likely' (over 1), or 'unclear'."""
    if se <= 0:
        return "clear" if abs(delta) > 0 else "unclear"
    z = abs(delta) / se
    return "clear" if z >= 2 else "likely" if z >= 1 else "unclear"


OBJECTIVES = {
    "reliable": "most games set up by the last turn",
    "fast": "earliest wins (earlier turns count more)",
    "balanced": "the whole curve (every turn counts the same)",
}


def objective_score(delta: list[float], kind: str = "reliable") -> float:
    """One number for a change in the win-by-turn curve, by what the player wants from the deck."""
    T = len(delta)
    if not T:
        return 0.0
    if kind == "fast":
        w = [2 ** t for t in range(T)][::-1]           # turn 1 counts most
        w = [x for x in w]
        return sum(d * x for d, x in zip(delta, w)) / sum(w) * 2
    if kind == "balanced":
        return sum(delta) / T * 1.5
    return delta[T - 1] + 0.25 * delta[max(0, T - 2)]


TOPUP = 8        # up to this many borderline variants get extra games


SCREEN_SE = 0.5  # variants whose short-run change is under this many standard errors keep the short result
SCREEN = True    # test every variant on a sixth of the games first; only the ones that move get the full count


def screened(run, base, variants, games, seed):
    """[(name, Result, delta, full)] for variants [(name, cards)]. run(cards, games) plays a variant and
    base(games) the unchanged deck, both on the same shuffles for a given seed. Most cards change a
    goldfish's results by nothing or almost nothing; a short first pass finds those, and only variants
    whose short-run change is bigger than about one standard error get the full number of games."""
    g0 = min(games, max(150, games // 6))
    if not SCREEN or g0 * 2 > games:
        b = base(games)
        return _topup(run, base, variants, [(n, r, _delta(b, r), True, paired_se(b, r)) for n, r in ((n, run(c, games)) for n, c in variants)], games)
    b0 = base(g0)
    cum = b0.cumulative()
    T = len(cum)
    p = cum[T - 1] if T else 0.0
    se = math.sqrt(max(p * (1 - p), 0.02) * 2 / g0)
    out, full = [], []
    for n, c in variants:
        r0 = run(c, g0)
        d0 = _delta(b0, r0)
        moved = abs(d0[T - 1]) + 0.25 * abs(d0[max(0, T - 2)]) if T else 0.0
        if moved < SCREEN_SE * se:
            out.append((n, r0, d0, False, paired_se(b0, r0)))
        else:
            full.append((n, c))
            out.append(None)
    if full:
        b = base(games)
        res = {n: run(c, games) for n, c in full}
        it = iter(full)
        for i, x in enumerate(out):
            if x is None:
                n, _ = next(it)
                out[i] = (n, res[n], _delta(b, res[n]), True, paired_se(b, res[n]))
    return _topup(run, base, variants, out, games)


def _topup(run, base, variants, out, games):
    """Variants whose change is between one and two standard errors get three times the games."""
    T = len(out[0][2]) if out else 0
    if not T or not TOPUP:
        return out
    cards = dict(variants)
    border = [i for i, (n, r, d, full, se) in enumerate(out) if full and se[T - 1] > 0 and 1 <= abs(d[T - 1]) / se[T - 1] < 2]
    border.sort(key=lambda i: -abs(out[i][2][T - 1]))
    border = border[:TOPUP]
    if not border:
        return out
    g2 = games * 3
    b = base(g2)
    for i in border:
        n = out[i][0]
        r = run(cards[n], g2)
        out[i] = (n, r, _delta(b, r), True, paired_se(b, r))
    return out


def card_values(cards, commander, db: CardDB, profile: Profile, games=2000, seed=1, workers=1,
                include_lands=False, colors=True, progress=None) -> tuple[Result, list[Variant]]:
    """Leave-one-out value of each distinct card (negative delta = the deck is worse without it)."""
    bases = {}

    def base_run(g):
        if g not in bases:
            bases[g] = _run(cards, commander, db, profile, g, seed, workers, colors=colors)
        return bases[g]
    names = sorted({c for c in cards if c != EMPTY})
    variants = []
    for name in names:
        cd = db.get(name)
        if not include_lands and cd and cd.is_land:
            continue
        variant = list(cards)
        variant[variant.index(name)] = EMPTY
        variants.append((name, variant))
    done = [0]

    def run(c, g):
        r = _run(c, commander, db, profile, g, seed, workers, colors=colors)
        if progress and g == games:
            done[0] += 1
            progress(done[0], len(variants), "")
        return r
    out = [Variant(n, r, d, se) for n, r, d, _, se in screened(run, base_run, variants, games, seed)]
    return base_run(games), out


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
    variants = []
    for cand in candidates:
        variant = list(cards)
        variant[slot] = cand
        variants.append((cand, variant))
    bases = {games: base}

    def base_run(g):
        if g not in bases:
            bases[g] = _run(cards, commander, db, profile, g, seed, workers, colors=colors)
        return bases[g]
    out = [Variant(n, r, d, se) for n, r, d, _, se in screened(
        lambda c, g: _run(c, commander, db, profile, g, seed, workers, colors=colors), base_run, variants, games, seed)]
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
