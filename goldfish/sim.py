"""Goldfish simulator: how often does a deck have a win set up by each turn, with nobody interacting?

Model (deliberately simple, see README "What the model does and doesn't do"):
  * Multiplayer Commander: you draw on turn 1. Free mulligan to 7, then London mulligans to 6 and 5.
  * One land per turn. Mana rocks/dorks from the profile are cast as early as possible and tap
    from the next turn. One-shot mana (rituals, Lotus Petal, LED) is spent on the combo turn.
  * Colours are checked for casting the commander (lands, fetches, dorks, rituals, moxen).
  * A "kit" is one win line: a list of slots, each filled by a card in hand or found with a tutor
    (tutors can chain two deep). Setup pieces can be paid for on earlier turns; everything else
    must be paid for on the combo turn.
  * Cantrips from the profile spend early mana to see extra cards.
"""

from __future__ import annotations

import itertools
import re
import math
import random
from collections import Counter
from dataclasses import dataclass, field

from .cards import Card, CardDB, WUBRG
from .profile import finds_match, Kit, Profile

EMPTY = "(empty slot)"


@dataclass
class Result:
    games: int
    first_win: Counter = field(default_factory=Counter)        # turn -> games first winning then
    by_kit: Counter = field(default_factory=Counter)
    max_turn: int = 5
    # role -> games with at least one card of that role seen by turn T, and total cards seen
    role_games: dict = field(default_factory=dict)     # T -> Counter
    role_cards: dict = field(default_factory=dict)     # T -> Counter

    def cumulative(self) -> list[float]:
        out, c = [], 0
        for t in range(1, self.max_turn + 1):
            c += self.first_win[t]
            out.append(c / self.games if self.games else 0.0)
        return out

    def to_dict(self) -> dict:
        return {"games": self.games, "max_turn": self.max_turn,
                "first_win": {str(k): v for k, v in self.first_win.items()},
                "by_turn": self.cumulative(), "by_kit": dict(self.by_kit),
                "role_games": {str(t): dict(c) for t, c in self.role_games.items()},
                "role_cards": {str(t): dict(c) for t, c in self.role_cards.items()}}

    def merge(self, other: "Result"):
        self.games += other.games
        self.first_win.update(other.first_win)
        self.by_kit.update(other.by_kit)
        for src, dst in ((other.role_games, self.role_games), (other.role_cards, self.role_cards)):
            for t, c in src.items():
                dst.setdefault(t, Counter()).update(c)

    def record_roles(self, seen_by_turn: dict, roles: dict):
        for t, cards in seen_by_turn.items():
            g = self.role_games.setdefault(t, Counter())
            n = self.role_cards.setdefault(t, Counter())
            present = Counter()
            for c in cards:
                for r in roles.get(c, ()):
                    present[r] += 1
            n.update(present)
            g.update({r: 1 for r in present})


def wilson(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return ((c - r) / d, (c + r) / d)


from .engines import qualifies  # noqa: E402


def alt_cost(c) -> dict:
    """Ways a card can be cast for less than its mana value (read from its text)."""
    o = (c.oracle or "").lower()
    out = {}
    m = re.search(r"you may ([^.]*?) rather than pay (this spell's|its) mana cost", o)
    if m and "{" not in m.group(1) and not c.is_land:
        out["free"] = True                      # Force of Will, Snuff Out, Daze, Fierce Guardianship
    ph = (c.mana_cost or "").split(" // ")[0].lower().count("/p}")
    if ph:
        out["phyrexian"] = ph
    kw = {k.lower() for k in (c.keywords or [])}
    if "convoke" in kw or re.search(r"(^|\n)convoke", o):
        out["convoke"] = True
    if "affinity for artifacts" in o:
        out["affinity"] = True
    if "improvise" in kw or re.search(r"(^|\n)improvise", o):
        out["improvise"] = True
    if "delve" in kw or re.search(r"(^|\n)delve", o):
        out["delve"] = True
    m = re.search(r"this spell costs \{(\d)\} less to cast for each (artifact|creature) (you control|on the battlefield)", o)
    if m:
        out["each"] = (m.group(2), int(m.group(1)))
    return out


class Simulator:
    def __init__(self, cards: list[str], commander: Card | None, db: CardDB, profile: Profile, mulligans: int = 3,
                 fmt=None):
        from .formats import FORMATS
        self.db = db
        self.p = profile
        self.fmt = fmt or FORMATS["commander"]
        self.has_commander = commander is not None
        if commander is None:   # 60-card formats: colours come from the deck itself
            ident = "".join(sorted({x for n in set(cards) for x in ((db.get(n).color_identity if db.get(n) else ""))},
                                   key="WUBRG".index)) or "WUBRG"
            commander = Card("(no commander)", 0, "", "", "", ident)
        self.commander = commander
        self.identity = commander.color_identity or "WUBRG"
        self.mulligans = mulligans
        self.on_play = self.fmt.on_play_default
        self._open_n = 7
        self.extra_hand: set[str] = set()   # always available (Oathbreaker signature spell)
        self.keep7 = profile.keep_score   # keep-score needed for a 7 (lands in range +1, key card +2)
        self.keep6 = min(2, self.keep7)
        self.cards = list(cards) + [EMPTY] * max(0, self.fmt.deck_size - len(cards))
        self._prep()

    # ------------------------------------------------------------------ setup
    def _prep(self):
        names = set(self.cards)
        self.deck_set = names - {EMPTY}
        self.card: dict[str, Card | None] = {n: self.db.get(n) for n in names}
        self.is_land = {n: bool(c and c.is_land) for n, c in self.card.items()}
        self.land_colors: dict[str, str] = {}
        self.global_lands: dict[str, str] = {}
        self.tapped_land: set[str] = set()      # always enters tapped
        self.land_bonus: dict[str, int] = {}    # taps for more than one (Ancient Tomb)
        for n, c in self.card.items():
            if not self.is_land[n]:
                continue
            o = c.oracle.lower()
            if re.search(r"(this land|~|" + re.escape(n.lower()) + r") enters (the battlefield )?tapped\.", o) and not re.search(
                    r"unless|you may pay|if you don't|if you control|you may reveal", o):
                self.tapped_land.add(n)
            m = re.search(r"\{t\}: add ((\{c\}){2,})", o)
            if m and "activate only if" not in o and "activate this ability only if" not in o:
                self.land_bonus[n] = len(re.findall(r"\{c\}", m.group(1))) - 1
            if c.is_fetch or "any color" in o or "any one color" in o:
                cols = self.identity
            else:
                cols = "".join(x for x in (c.produced or "") if x in WUBRG and x in self.identity)
            self.land_colors[n] = cols or "C"
            for word, col in (("swamp", "B"), ("forest", "G"), ("island", "U"), ("plains", "W"), ("mountain", "R")):
                if f"each land is a {word} in addition" in o and col in self.identity:
                    self.global_lands[n] = col
        self.pips = self.commander.pips
        self.cmd_generic = self.commander.generic
        self.cmd_mv = int(self.commander.mv)
        self.tutor_by_name = {t.name: t for t in self.p.tutors}
        self._bf_tutors = {t.name for t in self.p.tutors if t.timing == "battlefield"}
        self._artifacts = {n for n, c in self.card.items() if c and c.is_type("artifact")}
        self._reducers: list[str] = []
        self._red_cache: dict = {}
        self._lands_played = 0
        self._board = (0, 0, 1)
        self._alt = {n: alt_cost(c) for n, c in self.card.items() if c is not None}
        from .engines import etb_drain, sac_outlet
        from .profile import is_clone
        self._etb = {n: etb_drain(c) for n, c in self.card.items() if c is not None and etb_drain(c)}
        self._outlet = {n: sac_outlet(c) for n, c in self.card.items() if c is not None and sac_outlet(c)}
        self._clones = {n for n, c in self.card.items() if c is not None and is_clone(c)}
        from .profile import extra_draws, opponent_draws
        self._xdraw = {n: extra_draws(c) for n, c in self.card.items() if c is not None and extra_draws(c)}
        if self.has_commander and extra_draws(self.commander):
            self._xdraw["__cmd__"] = extra_draws(self.commander)
        self._odraw = {n: opponent_draws(c) for n, c in self.card.items() if c is not None and opponent_draws(c)}
        # what each tutor can find, cached
        self._finds: dict[tuple[str, str], bool] = {}
        self.bottom_order = self._bottom_order()
        self._cmd_cache: dict = {}
        self._pips: dict[str, str] = {}
        self.check_colors = True
        self._supply = None
        self._led = {n for n, o in self.p.oneshot.items() if o.get("empties_hand")}
        self._rlimit = 0
        self._ret_cache: dict = {}
        self._dig_kits = [k for k in self.p.kits if "dig" in k.produces]
        from .suggest import role_tags
        pieces = self.p.known_cards()
        self.roles: dict[str, set] = {}
        for n, c in self.card.items():
            r = set(role_tags(c)) if c else set()
            if c and c.is_land:
                r.add("land")
            if n in self.p.combo_pieces():
                r.add("combo piece")
            if n in self.p.enablers or n in self.p.free_enablers:
                r.add("enabler")
            if n in self.tutor_by_name:
                r.add("tutor")
            if n in self.p.draw:
                r.add("draw")
            if n in self.p.rocks or n in self.p.oneshot or n in self.p.commander_mox or n in self.p.land_mox:
                r.add("ramp")
            self.roles[n] = r

    def _bottom_order(self) -> list[str]:
        """Which cards go to the bottom first after a mulligan: interaction, empty slots, cards no
        win line uses, then the most expensive of the rest. Doesn't depend on how many lines exist,
        so adding lines never changes which cards get bottomed."""
        p = self.p
        core = (set(p.rocks) | set(p.oneshot) | set(p.commander_mox) | set(p.land_mox) | set(p.draw)
                | {t.name for t in p.tutors} | set(p.enablers) | p.free_enablers | p.keep_if_any)
        order = [c for c in p.bottom_first]
        for n, c in sorted(self.card.items()):
            if n in core or c is None or n in order or c.is_land:
                continue
            o = c.oracle.lower()
            if "counter target" in o or "destroy target" in o or "exile target" in o or "return target" in o:
                order.append(n)
        order.append(EMPTY)
        rest = sorted((n for n, c in self.card.items() if c and not c.is_land and n not in order and n not in core),
                      key=lambda n: -self.card[n].mv)
        order += rest
        return order

    def can_find(self, tutor: str, card: str) -> bool:
        k = (tutor, card)
        if k not in self._finds:
            t = self.tutor_by_name[tutor]
            self._finds[k] = t.matches(self.card.get(card) or self.db.get(card))
        return self._finds[k]

    # --------------------------------------------------------------- mulligan
    def _keep_score(self, hand: list[str]) -> int:
        s = 0
        hs = set(hand)
        if hs & self.p.keep_if_any:
            s += 2
        if hs & self.p.free_enablers:
            s += 2
        nl = sum(self.is_land.get(c, False) for c in hand)
        if self.p.min_lands <= nl <= self.p.max_lands:
            s += 1
        elif nl < 1 or nl > self.p.max_lands + 1:
            s -= 2
        return s

    def _bottom(self, hand: list[str], k: int) -> list[str]:
        h = list(hand)
        for _ in range(k):
            nl = sum(self.is_land.get(c, False) for c in h)
            pick = None
            if nl > 3:
                pick = next(c for c in h if self.is_land.get(c))
            else:
                pick = next((c for c in self.bottom_order if c in h), None) or h[-1]
            h.remove(pick)
        return h

    def deal(self, rng: random.Random, index_order: list[int] | None = None, deck: list[str] | None = None):
        """Returns (order, hand_size). order = kept hand followed by the library."""
        deck = deck or self.cards
        sizes = ([7, 7, 6, 5] if self.fmt.free_mulligan else [7, 6, 5, 4])[: self.mulligans + 1]
        for i, size in enumerate(sizes):
            if index_order is not None and i == 0:
                order = [deck[j] for j in index_order]
            else:
                idx = list(range(len(deck)))
                rng.shuffle(idx)
                order = [deck[j] for j in idx]
            hand = self._bottom(order[:7], 7 - size)
            bottomed = list(order[:7])
            for c in hand:
                bottomed.remove(c)
            lib = order[7:] + bottomed
            last = i == len(sizes) - 1
            need = self.keep7 if size == 7 else self.keep6
            if last or self._keep_score(hand) >= need:
                return hand + lib, size
        raise AssertionError

    # ------------------------------------------------------------------- mana
    def mana_by_turn(self, hand: list[str], T: int) -> list[int]:
        """Mana available on each turn 1..T. Permanents that help (rocks and dorks, extra land drops,
        untap keys, cost reducers) are cast as early as they can be paid for and work from the next
        turn. Sets self._reducers to the cost reducers in play by turn T."""
        nl = sum(self.is_land.get(c, False) for c in hand)
        tl = sum(1 for c in hand if c in self.tapped_land)
        active = 0
        for mox, gain in self.p.land_mox.items():
            if mox in hand and nl > T:
                nl -= 1
                tl = max(0, tl - 1)          # pitch a tapped land to the mox
                active += int(gain)
        if self.land_bonus and nl:
            active += max((self.land_bonus[c] for c in hand if c in self.land_bonus), default=0)
        p = self.p
        pending = [(int(r.get("cost", 1)), 0, n, "rock", r) for n, r in p.rocks.items() if n in hand]
        pending += [(int(r.get("cost", 1)), 1, n, "drop", r) for n, r in p.land_drops.items() if n in hand]
        pending += [(int(r.get("cost", 1)), 2, n, "untap", r) for n, r in p.untappers.items() if n in hand]
        pending += [(int(r.get("cost", 1)), 3, n, "reduce", r) for n, r in p.reducers.items() if n in hand]
        pending += [(int(r.get("cost", 1)), 4, n, "double", r) for n, r in p.doublers.items() if n in hand]
        pending.sort(key=lambda x: (x[0], x[1]))
        drops = 1
        land_extra, perm_mult = 0, 1          # mana doublers in play
        creatures = artifacts = 0              # permanents cast so far (for convoke, affinity, ...)
        art_rocks: list[int] = []            # gains of artifact rocks in play (for untap keys)
        keys: list[int] = []                 # untap costs of keys in play
        reducers = []
        played = 0
        tl_left, ul_left = tl, nl - tl
        out = []
        for t in range(1, T + 1):
            k = min(played + drops, nl) - played
            played += k
            # lands that enter tapped make nothing the turn they're played: play them first,
            # but keep an untapped one for the last turn if there is one
            tapped_now = min(k, tl_left) if t < T else max(0, k - ul_left)
            tl_left -= tapped_now
            ul_left -= k - tapped_now
            bonus = 0
            if keys and art_rocks:           # each key untaps the best artifact rock once a turn
                best = sorted(art_rocks, reverse=True)
                bonus = sum(max(0, best[min(i, len(best) - 1)] - pay) for i, pay in enumerate(sorted(keys)))
            m = (played - tapped_now) * (1 + land_extra) + (active + bonus) * perm_mult
            new_active = new_drops = 0
            new_le, new_pm = 0, 1
            if t < T:
                for item in list(pending):
                    cost, _, n, kind, r = item
                    if cost <= m:
                        m -= cost
                        pending.remove(item)
                        c = self.card.get(n)
                        if c is not None:
                            creatures += c.is_type("creature")
                            artifacts += c.is_type("artifact")
                        if kind == "double":
                            new_le += int(r.get("land_extra", 1))
                            new_pm = max(new_pm, int(r.get("perm_mult", 1)))
                        elif kind == "rock":
                            g = int(r.get("gain", 1))
                            new_active += g
                            if n in self._artifacts:
                                art_rocks.append(g)
                        elif kind == "drop":
                            new_drops += int(r.get("extra", 1))
                        elif kind == "untap":
                            keys.append(int(r.get("pay", 1)))
                        else:
                            reducers.append(n)
            out.append(m)
            active += new_active
            drops += new_drops
            land_extra += new_le
            perm_mult = max(perm_mult, new_pm)
        self._reducers = reducers
        self._lands_played = played
        self._board = (creatures, artifacts, T)
        return out

    def _pay_commander(self, src: list[str]) -> bool:
        need = self.pips
        if len(src) < len(need) + self.cmd_generic:
            return False
        if not need:
            return True
        for perm in itertools.permutations(range(len(src)), len(need)):
            if all(need[i] in src[p] for i, p in enumerate(perm)):
                return True
        return False

    def _commander_castable(self, hand: list[str], t: int, oneshots: bool) -> bool:
        lands = [c for c in hand if self.is_land.get(c)]
        lands.sort(key=lambda c: -len(self.land_colors.get(c, "")))
        spare = 1 if any(m in hand for m in self.p.land_mox) and len(lands) > t else 0
        plays = lands[: max(0, min(t, len(lands) - spare))]
        g = "".join(col for n, col in self.global_lands.items() if n in plays)
        src = [self.land_colors.get(c, "C") + g for c in plays]
        prev_mana = min(t - 1, len(plays)) + (2 if ("Sol Ring" in hand and t >= 3) else 0)
        for n, r in self.p.rocks.items():
            if n in hand and t >= 2 and int(r.get("cost", 1)) <= prev_mana:
                cols = r.get("colors", "*")
                src.append(self.identity if cols == "*" else cols)
        if spare:
            src.append(self.identity)
        if oneshots:
            for n, o in self.p.oneshot.items():
                if n not in hand or o.get("empties_hand"):
                    continue
                needs = o.get("needs")
                cols = o.get("colors", "*")
                if needs:  # ritual: spend one source of `needs`, get its colours
                    for i, s in enumerate(src):
                        if needs in s:
                            trial = src[:i] + src[i + 1:] + list(cols)
                            if self._pay_commander(trial):
                                return True
                    continue
                src.append(self.identity if cols == "*" else cols)
        return self._pay_commander(src)

    def commander_turns(self, order: list[str], hsz: int, T: int) -> tuple[int | None, int | None]:
        if not self.has_commander:
            return None, None
        key = (id(order), hsz)
        hit = self._cmd_cache.get(key)
        if hit is not None and hit[3] is order:
            f, a = hit[1], hit[2]
            return (f if f is not None and f <= T else None, a if a is not None and a <= T else None)
        res = self._commander_turns(order, hsz, self.p.max_turn)
        self._cmd_cache = {key: (self.p.max_turn,) + res + (order,)}
        f, a = res
        return (f if f is not None and f <= T else None, a if a is not None and a <= T else None)

    def _commander_turns(self, order: list[str], hsz: int, T: int) -> tuple[int | None, int | None]:
        free = anyt = None
        for t in range(1, T + 1):
            h = order[: hsz + t]
            if anyt is None and self._commander_castable(h, t, True):
                anyt = t
            if free is None and self._commander_castable(h, t, False):
                free = t
            if free:
                break
        return free, anyt

    # ---------------------------------------------------------------- sources
    def _sources(self, card: str, hs: set, T: int, depth: int, memo: dict):
        key = (card, depth, T)
        if key in memo:
            return memo[key]
        out = []
        if card in hs:
            out.append(((card,), ()))
        if card not in self.deck_set:          # can't tutor what isn't in the deck
            memo[key] = out
            return out
        for t in self.p.tutors:
            if t.timing == "graveyard" or t.name == card or not self.can_find(t.name, card):
                continue
            if t.timing in ("next_turn", "instant_top") and T < 2:
                continue
            tc = (t.cost,) if t.cost > 0 else ()
            if t.name in hs:
                out.append(((t.name,), tc))
            elif depth > 1:
                sub_T = T - 1 if t.timing == "next_turn" else T
                for used, sc in self._sources(t.name, hs, sub_T, depth - 1, memo):
                    if t.name not in used:
                        out.append((used, sc + tc))
        memo[key] = out
        return out

    def _osg(self, o: dict) -> int:
        """One-shot mana: fixed (rituals) or per land in play (Early Harvest, High Tide)."""
        g = int(o.get("gain", 1))
        if o.get("per_land"):
            g += int(o["per_land"]) * self._lands_played
        return max(0, g)

    def _effective(self, card: str, cost: int, reds: tuple, board: tuple) -> int:
        """What a win-line piece really costs: cost reducers in play, then the card's own
        alternative costs (free spells, Phyrexian mana, convoke, affinity, improvise, delve,
        "costs {1} less for each ...")."""
        key = (card, cost, reds, board)
        hit = self._red_cache.get(key)
        if hit is not None:
            return hit
        c = self.card.get(card) or self.db.get(card)
        floor = len(c.pips) if c is not None else 0
        alt = dict(self._alt.get(card) or {})
        cut = 0
        for r in reds:
            spec = self.p.reducers[r]
            if c is None or not finds_match(spec.get("finds", "any"), c):
                continue
            if spec.get("convoke"):
                alt["convoke"] = True          # Fallaji Wayfarer: multicolored spells have convoke
            else:
                cut += int(spec.get("amount", 1))
        creatures, artifacts, T = board
        if alt.get("free"):
            out = 0
        else:
            n = cost - cut - alt.get("phyrexian", 0)
            floor = max(0, floor - alt.get("phyrexian", 0))
            if alt.get("convoke"):
                n -= creatures + (1 if self.has_commander and self.commander.is_type("creature") else 0)
                floor = 0                       # creatures can pay coloured mana too
            if alt.get("affinity"):
                n -= artifacts
            if alt.get("improvise"):
                n -= artifacts
            if alt.get("delve"):
                n -= 2 * max(0, T - 1)          # ~2 cards a turn reach the graveyard (spells, fetches)
            each = alt.get("each")
            if each:
                kind, k = each
                n -= k * {"artifact": artifacts, "creature": creatures, "creatures_all": creatures}.get(kind, 0)
            out = max(floor, n)
        self._red_cache[key] = out
        return out

    def _reduced(self, card: str, cost: int, reds: tuple) -> int:
        """A piece's cost with the cost reducers in play (never below its coloured pips)."""
        key = (card, cost, reds)
        if key not in self._red_cache:
            c = self.card.get(card) or self.db.get(card)
            cut = 0
            for r in reds:
                spec = self.p.reducers[r]
                if c is not None and finds_match(spec.get("finds", "any"), c):
                    cut += int(spec.get("amount", 1))
            floor = len(c.pips) if c is not None else 0
            self._red_cache[key] = max(floor, cost - cut) if cut else cost
        return self._red_cache[key]

    def _gy_sources(self, card: str, hs: set, T: int, memo: dict):
        """Ways to get a card into the graveyard from the library this turn: graveyard tutors
        (Entomb, Buried Alive), in hand or found by another tutor."""
        key = ("@gy", card, T)
        if key in memo:
            return memo[key]
        out = []
        if card in self.deck_set:
            for t in self.p.tutors:
                if t.timing != "graveyard" or not self.can_find(t.name, card):
                    continue
                tc = (t.cost,) if t.cost > 0 else ()
                if t.name in hs:
                    out.append(((t.name,), tc))
                else:
                    for used, sc in self._sources(t.name, hs, T, 1, memo):
                        out.append((used, sc + tc))
        memo[key] = out
        return out

    # ------------------------------------------------------------------ check
    def check(self, order: list[str], hsz: int, T: int, spent: list[int] | None = None) -> str | None:
        hand = order[: hsz + T]
        hs = set(hand) | self.extra_hand
        pools = self.mana_by_turn(hand, T)
        reds = tuple(self._reducers)
        board = self._board
        if spent:
            pools = [max(0, a - b) for a, b in zip(pools, spent + [0] * len(pools))]
        early, combo = pools[:-1], pools[-1]
        cmd_free, cmd_any = self.commander_turns(order, hsz, T)
        oneshot_total = sum(self._osg(o) for n, o in self.p.oneshot.items() if n in hs)
        mox_total = sum(int(g) for n, g in self.p.commander_mox.items() if n in hs)
        upper = combo + oneshot_total + mox_total + sum(early)
        ctx = dict(order=order, hsz=hsz, T=T, hand=hand, hs=hs, opening=set(order[:self._open_n]), early=early,
                   combo=combo, cmd_free=cmd_free, cmd_any=cmd_any, upper=upper, memo={}, reds=reds, board=board)
        if not self.p.digs and not self._dig_kits:
            return self._check_kits(ctx, None)
        for state in self._dig_states(ctx):
            k = self._check_kits(ctx, state)
            if k:
                return k + state["label"] if state else k
        return None

    # ------------------------------------------------------------- self-mill / dig
    def _dig_states(self, ctx):
        """Ways the graveyard can look on the combo turn: no digging, k activations of each dig engine
        (cheapest first), then a full mill of the library if an infinite dig line is assembled."""
        yield None
        order, hsz, T, hs = ctx["order"], ctx["hsz"], ctx["T"], ctx["hs"]
        library = order[hsz + T:]
        for d in self.p.digs:
            if d.commander:
                if not self.has_commander or ctx["cmd_any"] is None or (d.taps and ctx["cmd_any"] >= T):
                    continue
                engine_setup = []
            elif d.card in hs:
                c = self.card.get(d.card)
                mv = int(c.mv) if c else 3
                engine_setup = [-mv if d.taps else mv]      # negative: must be cast on an earlier turn
            else:
                continue
            # counters available (e.g. Tayam's vigilance counters from creatures that entered earlier)
            creatures_before = sum(1 for n in order[: hsz + T - 1] if self.card.get(n) and self.card[n].is_type("creature"))
            counters = d.start_counters + d.counter_per_creature * min(creatures_before, max(0, T - 1))
            kmax = d.per_turn or 20
            milled, pos = [], 0
            for k in range(1, kmax + 1):
                if k * d.cost > ctx["upper"]:
                    break
                if d.until_basic:
                    while pos < len(library):
                        n = library[pos]
                        pos += 1
                        c = self.card.get(n)
                        if c and c.is_land and "basic" in c.type_line.lower():
                            break
                        milled.append(n)
                else:
                    milled = library[: d.mill * k]
                    pos = len(milled)
                gy = set(milled)
                ret = {n for n in gy if d.returns and self._returnable(d, n)}
                returned_creatures = sum(1 for n in ret if self.card[n].is_type("creature"))
                if d.counters and k * d.counters > counters + d.counter_per_creature * min(k - 1, returned_creatures):
                    break
                yield {"label": f" (dug {k}x with {d.name})", "gy": gy, "ret": ret, "rlimit": k if d.returns else 0,
                       "cc": k * d.cost, "setup": engine_setup}
                if pos >= len(library):
                    break
        # infinite dig: a dig line is assembled -> whole library milled, unlimited returns
        for dk in self._dig_kits:
            if self._check_kits(ctx, None, only=[dk]):
                d = self._dig_engine_for(dk)
                gy = set(library)
                ret = {n for n in gy if d is None or self._returnable(d, n)} if (d is None or d.returns) else set()
                yield {"label": f" (milled the library with {dk.name})", "gy": gy, "ret": ret,
                       "rlimit": 10 ** 6, "cc": 0, "setup": []}
                break

    def _returnable(self, d, name: str) -> bool:
        key = (d.name, name)
        if key not in self._ret_cache:
            from .profile import finds_match
            self._ret_cache[key] = finds_match(d.returns, self.card.get(name) or self.db.get(name))
        return self._ret_cache[key]

    def _dig_engine_for(self, kit):
        return self.p.digs[0] if self.p.digs else None

    def _check_kits(self, ctx, state, only=None) -> str | None:
        hs, T, hand = ctx["hs"], ctx["T"], ctx["hand"]
        early, combo, upper = ctx["early"], ctx["combo"], ctx["upper"]
        cmd_free, cmd_any, memo = ctx["cmd_free"], ctx["cmd_any"], ctx["memo"]
        gy = state["gy"] if state else ()
        ret = state["ret"] if state else ()
        rlimit = state["rlimit"] if state else 0
        extra_cc = state["cc"] if state else 0
        extra_setup = list(state["setup"]) if state else []
        for kit in (only or self.p.kits):
            if kit.engine and not only:
                continue
            needs_cmd = kit.commander and self.has_commander
            if needs_cmd and cmd_any is None:
                continue
            if needs_cmd and kit.cmd_earlier and (cmd_any is None or cmd_any > T - 1):
                continue                                     # the commander has to tap: out since last turn
            pen = 2 if (needs_cmd and (cmd_free is None or cmd_free > T) and cmd_any < T) else 0
            slot_opts = []
            ok = True
            for slot in kit.slots:
                opts = {}
                for card, cost in slot.items():
                    if card.endswith("@lib"):                 # only needs to be in the library (found mid-combo)
                        if card[:-4] in self.deck_set:
                            opts[((card,), 0, (), "", 0)] = True
                        continue
                    if cost > 0:
                        cost = self._effective(card, cost, ctx["reds"], ctx["board"])
                    if card.endswith("@gy"):                  # needs to be in the graveyard
                        real = card[:-3]
                        if real in gy:
                            opts[((real + "@gy",), 0, (), "", 0)] = True
                        for used, sc in self._gy_sources(real, hs, T, memo):     # Entomb, Buried Alive
                            opts[(used + (real + "@gy",), 0, tuple(sorted(sc)), "", 0)] = True
                        continue
                    for used, sc in self._sources(card, hs, T, 2, memo):
                        if cost > 0 and len(used) == 1 and used[0] != card and used[0] in self._bf_tutors \
                                and self.can_find(used[0], card):
                            # put onto the battlefield by the tutor (Natural Order): the card itself is free
                            o = (used, 0, tuple(sorted(sc)), "", 0)
                        elif card in kit.earlier and cost > 0:
                            # negative = must be paid on an earlier turn (summoning sickness)
                            o = (used, 0, tuple(sorted(sc + (-cost,))), "", 0)
                        elif card in kit.setup and cost > 0:
                            o = (used, 0, tuple(sorted(sc + (cost,))), "", 0)
                        else:
                            o = (used, cost, tuple(sorted(sc)), self.card_pips(card) if cost > 0 else "", 0)
                        opts[o] = True
                    if card in ret:                          # milled, then returned to the battlefield
                        opts[((card,), 0, (), "", 1)] = True
                if not opts:
                    ok = False
                    break
                if len(opts) == 1:
                    slot_opts.append(list(opts))
                else:
                    keyed = [(o[1] + (sum(map(abs, o[2])) if o[2] else 0), len(o[0]), i, o) for i, o in enumerate(opts)]
                    keyed.sort()
                    slot_opts.append([k[3] for k in keyed[:14]])
            if not ok:
                continue
            enab = [((), ())]
            if kit.enabler:
                enab = [((), ())] if (ctx["opening"] & self.p.free_enablers) else []
                for e, cost in self.p.enablers.items():
                    for used, sc in self._sources(e, hs, T, 2, memo):
                        enab.append((used, sc + (int(cost),)))
                if not enab:
                    continue
            slot_opts.sort(key=len)
            # cheapest possible cost of the remaining slots, for pruning
            mins = [min(c + (sum(map(abs, sc)) if sc else 0) for _, c, sc, _, _ in opts) for opts in slot_opts]
            suffix = [0] * (len(mins) + 1)
            for i in range(len(mins) - 1, -1, -1):
                suffix[i] = suffix[i + 1] + mins[i]
            base = (self.cmd_mv if needs_cmd else 0)
            if kit.extra + pen + base + extra_cc + suffix[0] > upper:
                continue
            self._supply = self._combo_supply(hand, T, needs_cmd) if self.check_colors else None
            self._rlimit = rlimit
            for e in enab:
                if self._dfs(slot_opts, 0, set(e[0]), kit.extra + pen + extra_cc, list(e[1]) + extra_setup, "",
                             kit, hs, early, combo, upper - base, suffix, 0):
                    return kit.name
        return None

    def _dfs(self, slot_opts, i, used, cc, setup, pips, kit, hs, early, combo, upper, suffix, r):
        if cc + (sum(map(abs, setup)) if setup else 0) + suffix[i] > upper or r > self._rlimit:
            return False
        if i == len(slot_opts):
            if not self._affordable(used, cc, setup, kit, hs, early, combo):
                return False
            return self._supply is None or self._colors_ok(pips, used)
        for u, c, sc, pp, rt in slot_opts[i]:
            if not used.isdisjoint(u):
                continue
            if self._dfs(slot_opts, i + 1, used | set(u), cc + c, setup + list(sc), pips + pp, kit, hs, early,
                         combo, upper, suffix, r + rt):
                return True
        return False

    # ----------------------------------------------------------------- colours
    def card_pips(self, name: str) -> str:
        p = self._pips.get(name)
        if p is None:
            c = self.card.get(name) or self.db.get(name)
            p = "".join(x for x in (c.pips if c else "") if x in self.identity)
            self._pips[name] = p
        return p

    def _combo_supply(self, hand: list[str], T: int, with_cmd: bool) -> list[tuple[str, str]]:
        """Coloured mana available on the combo turn: (colours, source name) per mana."""
        lands = sorted((c for c in hand if self.is_land.get(c)), key=lambda c: -len(self.land_colors.get(c, "")))
        plays = lands[:T]
        g = "".join(col for n, col in self.global_lands.items() if n in plays)
        sup = [(self.land_colors.get(c, "C") + g, c) for c in plays]
        for n, r in self.p.rocks.items():
            if n in hand and int(r.get("cost", 1)) <= T - 1:
                cols = r.get("colors", "*")
                sup += [(self.identity if cols == "*" else cols, n)] * int(r.get("gain", 1))
        for n, o in self.p.oneshot.items():
            if n not in hand:
                continue
            cols = o.get("colors", "*")
            if o.get("needs"):
                sup += [(cols[0], n)] * self._osg(o)
            else:
                sup += [(self.identity if cols == "*" else cols, n)] * self._osg(o)
        if with_cmd:
            for n, gn in self.p.commander_mox.items():
                if n in hand:
                    sup += [(self.commander.color_identity or self.identity, n)] * int(gn)
        for n, gn in self.p.land_mox.items():
            if n in hand:
                sup += [(self.identity, n)] * int(gn)
        return sup

    def _colors_ok(self, pips: str, used: set) -> bool:
        """Can the combo turn's coloured pips all be paid? (bipartite matching, pips <= ~10)"""
        if not pips:
            return True
        sup = [cols for cols, src in self._supply if src not in used or src in self._led]
        if len(sup) < len(pips):
            return False
        match = [-1] * len(sup)

        def aug(i, seen):
            for j, cols in enumerate(sup):
                if pips[i] in cols and j not in seen:
                    seen.add(j)
                    if match[j] < 0 or aug(match[j], seen):
                        match[j] = i
                        return True
            return False

        return all(aug(i, set()) for i in range(len(pips)))

    def _affordable(self, used, cc, setup, kit, hs, early, combo) -> bool:
        budget = combo
        for n, o in self.p.oneshot.items():
            if n in hs and (n not in used or o.get("empties_hand")):
                budget += self._osg(o)
        if kit.commander and self.has_commander:
            for n, g in self.p.commander_mox.items():
                if n in hs and n not in used:
                    budget += int(g)
            setup = setup + [self.cmd_mv]
        pools = list(early)
        # pieces that must already be on the battlefield (summoning sickness): earlier turns only
        for it in sorted((-x for x in setup if x < 0), reverse=True):
            for j in range(len(pools)):
                if pools[j] >= it:
                    pools[j] -= it
                    break
            else:
                return False
        setup = [x for x in setup if x >= 0]
        spill = 0
        for it in sorted(setup, reverse=True):
            for j in range(len(pools)):
                if pools[j] >= it:
                    pools[j] -= it
                    break
            else:
                spill += it
        return cc + spill <= budget

    # ---------------------------------------------------------------- drawing
    def check_with_draw(self, order, hsz, T) -> str | None:
        if T < 2 or not self.p.draw:
            return self.check(order, hsz, T)
        pre = set(order[: hsz + T - 1])
        pools = self.mana_by_turn(order[: hsz + T], T)[:-1]
        spent = [0] * len(pools)
        extra = 0
        for n, d in self.p.draw.items():
            if n in pre:
                cost = int(d.get("cost", 1))
                for i in range(len(pools)):
                    if pools[i] - spent[i] >= cost:
                        spent[i] += cost
                        k = int(d.get("cards", 1))
                        # draw engines: one draw per upkeep after the turn it's cast (cast turn i+1)
                        extra += k * (T - 1 - i) if d.get("per_turn") else k
                        break
        if extra == 0:
            return self.check(order, hsz, T)
        # extra cards seen: shift the library up by `extra` and treat them as in hand
        return self.check(order, hsz + extra, T, spent=spent)

    # -------------------------------------------------------------------- run
    def role_turns(self) -> list[int]:
        return sorted({min(3, self.p.max_turn), self.p.max_turn})

    def play(self, rng, index_order=None, deck=None, res: "Result | None" = None) -> tuple[int | None, str | None]:
        order, hsz = self.deal(rng, index_order, deck)
        self._open_n = hsz
        if self.on_play:          # 1v1: the player going first skips their first draw
            hsz -= 1
        if res is not None:   # what the player has seen by each turn, for the role breakdown
            res.record_roles({t: order[: hsz + t] for t in self.role_turns()}, self.roles)
        dmg = self.damage_by_turn(order, hsz, self.p.max_turn) if self.p.thresholds else None
        for T in range(1, self.p.max_turn + 1):
            k = self.check_with_draw(order, hsz, T)
            if k:
                return T, k
            if dmg:
                k = self._threshold_hit(dmg, T)
                if k:
                    return T, k
        return None, None

    # ------------------------------------------------------- damage (non-combo wins)
    def _kind_match(self, c, kind: str) -> bool:
        for k in kind.split("|"):
            if k == "aura" and "aura" in c.type_line.lower():
                return True
            if k == "equipment" and "equipment" in c.type_line.lower():
                return True
            if k == "permanent" and not (c.is_type("instant") or c.is_type("sorcery")):
                return True
            if k in ("creature", "artifact", "enchantment", "land", "instant", "sorcery") and c.is_type(k):
                return True
        return False

    def damage_by_turn(self, order: list[str], hsz: int, T: int) -> dict:
        """Greedy goldfish beatdown: each turn cast what deals the most damage per mana: creatures,
        damage cards, and recurring drains (Eriette's end step, Impact Tremors, Guttersnipe) with the
        permanents they count. Creatures attack once they've been out a turn (or have haste); no
        blockers. Spells and auras that need an opponent's creature to target are assumed to have one.
        Returns cumulative damage (summed over opponents), attacking power and commander damage."""
        board = []            # (power, turn_cast, haste, is_commander)
        cast = Counter()
        perms = []            # cards on the battlefield (for "X = number of Auras you control")
        engines = []          # drains in play
        dealt, cmd_dmg = 0.0, 0.0
        opp = self.p.opponents or 1
        out = {"dealt": [], "power": [], "cmd": []}
        _, cmd_any = self.commander_turns(order, hsz, T)
        cmd = self.commander
        drains = self.p.drains
        by_card: dict[str, list] = {}
        for d in drains:
            by_card.setdefault("__cmd__" if d.get("commander") else d["card"], []).append(d)

        def count(kind):
            return sum(1 for c in perms if self._kind_match(c, kind))

        engines_c = self.p.copy_engines or []
        tokens = []           # token copies on the battlefield (count for devotion and "X = number of")

        def devotion(col):
            return sum((x.mana_cost or "").split(" // ")[0].count("{" + col + "}") +
                       len(re.findall(r"\{" + col + r"/[^}]+\}|\{[^}]+/" + col + r"\}", (x.mana_cost or "").split(" // ")[0]))
                       for x in perms + tokens) + (
                (cmd.mana_cost or "").count("{" + col + "}") if cast["__cmd__"] else 0)

        def etb_value(c):
            d = self._etb.get(c.name)
            if not d:
                return 0
            return opp * (d[0] or devotion(d[1]))

        def engine_on():
            return [e for e in engines_c if (cast["__cmd__"] if e.commander else any(x.name == e.card for x in perms))]

        def type_ok(c, e):
            return qualifies(c, e) or (e.ctype and any(x.name in self.p.enablers or x.name in self.p.free_enablers for x in perms))

        def outlet_on():
            return any(self._outlet.get(x.name) == "free" for x in perms) or any(self._outlet.get(x) == "free" and self.is_land.get(x) for x in hand)
        for t in range(1, T + 1):
            hand = order[: hsz + t]
            mana = self.mana_by_turn(hand, t)[-1]
            left = T - t + 1
            for d in engines:                               # upkeep drains
                if d["when"] == "upkeep":
                    dealt += opp * (d["amount"] or count(d.get("count") or "permanent"))
            if t > 1:                                       # opponents' turns since ours: their draw steps
                extra = sum(v for k, v in self._xdraw.items() if (cast["__cmd__"] if k == "__cmd__" else cast[k]))
                for d in engines:
                    if d["when"] == "opp_draw":
                        dealt += opp * d["amount"] * ((0 if d.get("skip_first") else 1) + extra)
            options = []
            watching = engines + [d for k, ds in by_card.items() if k in hand or k == "__cmd__" for d in ds]
            avail = Counter(hand)
            for n in avail:
                if cast[n] >= avail[n]:
                    continue
                c = self.card.get(n)
                if c is None or c.is_land:
                    continue
                burn = self.p.damage_cards.get(n, 0) * opp if n not in self._etb else 0
                pw = c.power if (c.power is not None and c.is_type("creature")) else 0
                val = pw + burn + etb_value(c)
                if n in self._clones:                       # copies the best enter-the-battlefield drain out
                    best = max((etb_value(x) for x in perms + tokens if x.is_type("creature")), default=0)
                    val += best
                if engine_on() and self._etb.get(n):        # dies -> token copies drain again
                    val += sum(e.copies for e in engine_on()) * etb_value(c)
                if self._outlet.get(n) == "free" and engines_c:
                    val += 1
                if engines_c and (n in self.p.enablers or n in self.p.free_enablers) and self._etb:
                    val += 1                                # lets the copy engine use any creature
                for d in watching:                          # how much this card adds to the drains
                    if d["when"] == "opp_draw":
                        if d in engines:                    # a wheel is only worth it once the punisher is out
                            val += opp * d["amount"] * (self._odraw.get(n, 0) + self._xdraw.get(n, 0) * (left - 1))
                        else:
                            val += opp * d["amount"] * self._xdraw.get(n, 0) * max(0, left - 2)
                        continue
                    if d["when"] in ("etb", "cast") and self._kind_match(c, d["kind"]):
                        val += d["amount"] * opp
                    elif d["when"] in ("end", "upkeep") and d.get("count") and self._kind_match(c, d["count"]):
                        val += opp * left
                for d in by_card.get(n, ()):                # the drain engine itself
                    if d["when"] == "opp_draw":
                        val += opp * d["amount"] * max(1, left - 1)
                        continue
                    per = d["amount"] or max(1, count(d.get("count") or "permanent"))
                    val += opp * per * (left if d["when"] in ("end", "upkeep") else 1)
                if n in self._odraw and not any(d["when"] == "opp_draw" for d in engines) and pw == 0:
                    continue                                # hold wheels until a punisher is out
                if val <= 0:
                    continue
                options.append((n, int(c.mv), pw, burn, "Haste" in c.keywords, False, val))
            if cmd_any is not None and t >= cmd_any and not cast["__cmd__"]:
                val = (cmd.power or 0) + sum(opp * (d["amount"] or max(1, count(d.get("count") or "permanent"))) * left
                                             for d in by_card.get("__cmd__", ()))
                if val > 0:
                    options.append(("__cmd__", int(cmd.mv), cmd.power or 0, 0, "Haste" in cmd.keywords, True, val))
            # drain engines first (everything cast after them adds to them), then damage per mana
            options.sort(key=lambda o: (not by_card.get(o[0]), -(o[6] / max(1, o[1]))))
            queue = [o for o in options for _ in range(1 if o[5] else avail[o[0]] - cast[o[0]])]
            for n, mv, pw, burn, haste, is_cmd, _ in queue:
                if mv > mana:
                    continue
                mana -= mv
                cast[n] += 1
                dealt += burn
                c = cmd if is_cmd else self.card.get(n)
                if n in self._odraw:                        # a wheel / "each player draws": punishers fire
                    for d in engines + by_card.get(n, []):
                        if d["when"] == "opp_draw":
                            dealt += opp * d["amount"] * self._odraw[n]
                if n in self._clones:                       # enters as a copy of the best drain creature
                    tgt = max((x for x in perms + tokens if x.is_type("creature")), key=etb_value, default=None)
                    if tgt is not None and etb_value(tgt) > 0:
                        c = tgt
                        perms.append(tgt)
                        dealt += etb_value(tgt)
                        continue
                if not is_cmd and self._etb.get(n):
                    perms.append(c)
                    dealt += etb_value(c)
                    engines += by_card.get(n, [])
                    if c.is_type("creature") and pw:
                        board.append((pw, t, haste, False))
                    continue
                for d in engines:                           # cast and enter triggers of drains in play
                    if d["when"] in ("etb", "cast") and self._kind_match(c, d["kind"]):
                        dealt += d["amount"] * opp
                engines += by_card.get(n, [])
                if not (c.is_type("instant") or c.is_type("sorcery")):
                    perms.append(c)
                if (pw or is_cmd) and c.is_type("creature"):
                    board.append((pw, t, haste, is_cmd))
            # sacrifice drain creatures to a copy engine (Uugguu): each makes token copies that drain again
            if engine_on() and outlet_on():
                for e in engine_on():
                    for x in [x for x in perms if self._etb.get(x.name) and type_ok(x, e)]:
                        perms.remove(x)
                        for _ in range(e.copies):
                            tokens.append(x)
                        dealt += e.copies * etb_value(x)
            attack = [b for b in board if b[1] < t or b[2]]
            power = sum(b[0] for b in attack)
            dealt += power
            cmd_dmg += sum(b[0] for b in attack if b[3])
            for d in engines:                               # end step drains (Eriette: X = Auras)
                if d["when"] == "end":
                    dealt += opp * (d["amount"] or count(d.get("count") or "permanent"))
            out["dealt"].append(dealt)
            out["power"].append(power)
            out["cmd"].append(cmd_dmg)
        return out

    def _threshold_hit(self, dmg: dict, T: int) -> str | None:
        from .winstates import default_amount
        for th in self.p.thresholds:
            need = default_amount(th, self.p.life, self.p.opponents)
            have = {"damage": dmg["dealt"], "power": dmg["power"], "commander_damage": dmg["cmd"]}[th.kind][T - 1]
            if have >= need:
                return th.name
        return None

    def deck_roles(self) -> Counter:
        c = Counter()
        for n in self.cards:
            for r in self.roles.get(n, ()):
                c[r] += 1
        return c

    def run(self, games: int, seed: int = 1) -> Result:
        rng = random.Random(seed)
        res = Result(0, max_turn=self.p.max_turn)
        for _ in range(games):
            t, k = self.play(rng, res=res)
            res.games += 1
            if t:
                res.first_win[t] += 1
                res.by_kit[k] += 1
        return res


# ------------------------------------------------------------- parallel helpers
_W: dict = {}


def _worker_init(sim_a, sim_b):
    _W["a"], _W["b"] = sim_a, sim_b


def _worker_run(args):
    games, seed = args
    a, b = _W["a"], _W["b"]
    ra = Result(0, max_turn=a.p.max_turn)
    rb = Result(0, max_turn=a.p.max_turn) if b else None
    rng = random.Random(seed)
    for _ in range(games):
        idx = list(range(len(a.cards)))
        rng.shuffle(idx)
        s = rng.random()
        for sim, res in ((a, ra), (b, rb)):
            if sim is None:
                continue
            t, k = sim.play(random.Random(s), index_order=idx, res=res)
            res.games += 1
            if t:
                res.first_win[t] += 1
                res.by_kit[k] += 1
    return ra, rb


def run_parallel(sim_a: Simulator, games: int, seed: int = 1, workers: int = 1,
                 sim_b: Simulator | None = None) -> tuple[Result, Result | None]:
    """Run `games` games. With sim_b, both decks play the same shuffles (paired comparison);
    sim_b's deck must be the same length, with swapped cards at the same positions."""
    chunk = max(50, games // (workers * 4) if workers > 1 else games)
    jobs = []
    left, k = games, 0
    while left > 0:
        n = min(chunk, left)
        jobs.append((n, seed * 1_000_003 + k))
        left -= n
        k += 1
    ra = Result(0, max_turn=sim_a.p.max_turn)
    rb = Result(0, max_turn=sim_a.p.max_turn) if sim_b else None
    if workers <= 1:
        _worker_init(sim_a, sim_b)
        outs = map(_worker_run, jobs)
    else:
        from multiprocessing import get_context
        ctx = get_context("fork")
        pool = ctx.Pool(workers, initializer=_worker_init, initargs=(sim_a, sim_b))
        outs = pool.imap_unordered(_worker_run, jobs)
    for a, b in outs:
        ra.merge(a)
        if rb is not None and b is not None:
            rb.merge(b)
    if workers > 1:
        pool.close()
        pool.join()
    return ra, rb
