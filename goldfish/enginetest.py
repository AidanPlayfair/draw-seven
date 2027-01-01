"""Testing deck changes with the rules engine: paired games, stopped once the answer is clear.

Each change is played on the same shuffles as the current list (same seeds, so the same opening hands and draws
where the lists agree), in batches. After each batch the difference and its standard error are updated; testing
stops when the change is clearly better or worse (|difference| > 2.6 standard errors), when it clearly makes no
real difference (95% range within ±0.5 points), or at the game cap. Batches of the current list are shared by every
change tested with the same seed, so they are only played once.

Score per game: share of the way to lethal by the last turn (1 for a win), the same measure the engine reports as
progress. Wins by the last turn are reported next to it."""

from __future__ import annotations

import math
from collections import Counter

from .rules import run_games

BATCH = 100
MIN_GAMES = 200
Z_STOP = 2.6
NEGLIGIBLE = 0.005


class Bench:
    def __init__(self, deck, prof, db, sim, args=None, priors=None):
        from . import cli
        self.deck, self.prof, self.db, self.sim = deck, prof, db, sim
        self.combos, self.cards = cli._engine_inputs(args, deck, prof, db, sim)
        self.opps = sim.fmt.opponents if sim.fmt.multiplayer else 1
        self.life = prof.life or sim.fmt.life
        self.turns = prof.max_turn
        self.priors = priors if priors is not None else cli._model_priors(deck, db)
        from .sim import DISRUPTION
        d = getattr(sim, "disruption", "none")
        self.disruption = DISRUPTION.get(d, 0.0) if isinstance(d, str) else float(d or 0.0)
        self.engine = "python"
        self._base: dict = {}

    def main_list(self, main: dict | None = None) -> list[str]:
        return [n for n, k in (main if main is not None else self.deck.main).items() for _ in range(k)]

    def ensure_cards(self, names):
        for n in names:
            if n not in self.cards:
                c = self.db.get(n)
                if c is not None:
                    self.cards[n] = c

    def run(self, main_list, games, seed, **opts):
        r = run_games(main_list, self.deck.commanders, games=games, turns=self.turns, seed=seed, opponents=self.opps,
                      life=self.life, on_play=self.sim.on_play, draw_first=self.sim.fmt.multiplayer, combos=self.combos,
                      cards=self.cards, disruption=self.disruption, priors=self.priors, per_game=True, **opts)
        self.engine = r.engine
        return r

    def _batch(self, main_list, key, seed, k, opts):
        if key is not None and (key, seed, k) in self._base:
            return self._base[(key, seed, k)]
        r = self.run(main_list, BATCH, seed * 1000 + k, **opts)
        if key is not None:
            self._base[(key, seed, k)] = r
        return r

    def score(self, pg) -> float:
        return pg["prog"][self.turns - 1] if pg["prog"] else 0.0

    def won(self, pg) -> float:
        return 1.0 if pg["won"] and pg["win_turn"] is not None and pg["win_turn"] <= self.turns else 0.0

    def paired(self, variant_main: dict, seed: int = 1, max_games: int = 1500, base_main: dict | None = None,
               base_key: str = "current", base_opts: dict | None = None, opts: dict | None = None) -> dict:
        """The change from base_main (default: the current list) to variant_main."""
        base_list = self.main_list(base_main)
        var_list = self.main_list(variant_main)
        self.ensure_cards(set(var_list))
        diffs, wdiffs = [], []
        a_score = b_score = 0.0
        stall_a, stall_b = Counter(), Counter()
        k = 0
        verdict = "no clear difference"
        while len(diffs) < max_games:
            ra = self._batch(base_list, base_key, seed, k, base_opts or {})
            rb = self._batch(var_list, None, seed, k, opts or {})
            for x, y in zip(ra.per_game, rb.per_game):
                sa, sb = self.score(x), self.score(y)
                a_score += sa
                b_score += sb
                diffs.append(sb - sa)
                wdiffs.append(self.won(y) - self.won(x))
                stall_a.update(s for s in x["stall"] if s)
                stall_b.update(s for s in y["stall"] if s)
            k += 1
            n = len(diffs)
            d, se = _mean_se(diffs)
            if n >= MIN_GAMES and se > 0 and abs(d) > Z_STOP * se:
                break
            if n >= MIN_GAMES and 1.96 * se < NEGLIGIBLE:
                break
        n = len(diffs)
        d, se = _mean_se(diffs)
        wd, wse = _mean_se(wdiffs)
        if d > 1.96 * se and se > 0:
            verdict = "better"
        elif d < -1.96 * se and se > 0:
            verdict = "worse"
        return {"games": n, "gain": round(d, 5), "se": round(se, 5), "win_gain": round(wd, 5), "win_se": round(wse, 5),
                "base": round(a_score / max(1, n), 5), "new": round(b_score / max(1, n), 5), "verdict": verdict,
                "stalls_per_game": {"current": {s: round(v / max(1, n), 3) for s, v in stall_a.items()},
                                    "new": {s: round(v / max(1, n), 3) for s, v in stall_b.items()}},
                "engine": self.engine}


def _mean_se(xs):
    n = len(xs)
    if n == 0:
        return 0.0, 0.0
    m = sum(xs) / n
    if n < 2:
        return m, 0.0
    v = sum((x - m) ** 2 for x in xs) / (n - 1)
    return m, math.sqrt(v / n)


def apply(main: dict, add: list[str], cut: list[str]) -> dict:
    """A copy of the main deck with these cards added and cut (one copy each). Cuts of missing cards are skipped."""
    new = dict(main)
    for c in cut:
        if new.get(c):
            new[c] -= 1
            if new[c] <= 0:
                del new[c]
    for a in add:
        new[a] = new.get(a, 0) + 1
    return new
