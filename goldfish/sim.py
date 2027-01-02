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


DISRUPTION = {"none": 0.0, "light": 0.12, "typical": 0.25, "heavy": 0.45}   # answer chance per opponent per turn
_COLOR_KIND = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}


def _kind_ok(c, kind) -> bool:
    """Whether a card meets a cheat's limit: a creature or card type, a colour, multicoloured or colourless."""
    if not kind:
        return True
    if "|" in kind:                                   # Purphoros: a red creature card or an artifact creature card
        return any(_kind_ok(c, k) for k in kind.split("|"))
    if kind in _COLOR_KIND:
        return _COLOR_KIND[kind] in (c.colors or "")
    if kind == "multicolored":
        return len(c.colors or "") > 1
    if kind == "colorless":
        return not c.colors
    if kind == "historic":
        tl = c.type_line.lower()
        return "legendary" in tl or "artifact" in tl or "saga" in tl
    return kind in c.type_line.lower()


@dataclass
class Result:
    games: int
    first_win: Counter = field(default_factory=Counter)        # turn -> games first winning then
    by_kit: Counter = field(default_factory=Counter)
    max_turn: int = 5
    # role -> games with at least one card of that role seen by turn T, and total cards seen
    role_games: dict = field(default_factory=dict)     # T -> Counter
    role_cards: dict = field(default_factory=dict)     # T -> Counter
    outcomes: list = field(default_factory=list)       # each game's first winning turn (0: none), in game order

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
        self.outcomes.extend(other.outcomes)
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


class _Tracked(list):
    """A list that counts its changes (so derived values can be cached)."""
    version = 0

    def append(self, x):
        self.version += 1
        super().append(x)

    def remove(self, x):
        self.version += 1
        super().remove(x)


def _alt_life(n):
    return lambda life, creatures, power_of, st, guess=False: life >= n


def _alt_creatures(n):
    return lambda life, creatures, power_of, st, guess=False: len(creatures) >= (n * 0.6 if guess else n)


def _alt_power(n):
    return lambda life, creatures, power_of, st, guess=False: any(
        power_of(x, st)[0] >= (n / 2 if guess else n) for x in creatures)


def _alt_named(name, n):
    return lambda life, creatures, power_of, st, guess=False: sum(1 for x in creatures if x["name"] == name) >= n


# alternate-win cards that the race can check at upkeep without an infinite combo
ALT_UPKEEP = {
    "Felidar Sovereign": _alt_life(40),
    "Test of Endurance": _alt_life(50),
    "Epic Struggle": _alt_creatures(20),
    "Mayael's Aria": _alt_power(20),
    "Biovisionary": _alt_named("Biovisionary", 4),
}


_STATIC_KEYS = frozenset(['anthem', 'attack_drain', 'blink', 'burn_mult', 'counter_mult', 'creature_etb_power', 'damage_mult', 'damage_plus', 'death_drain', 'death_mult', 'double_loss', 'ds_one', 'end_turn', 'etb_power_burn', 'exalted', 'exile_cascade', 'extra_combat', 'flash_all', 'fling_outlet', 'free_cast', 'gain_per_creature', 'gear_tutor', 'grant_cascade', 'grant_myriad', 'grant_warp', 'landfall_drain', 'lifegain_counter', 'lifegain_payoff', 'mill_from_damage', 'mill_mult', 'mill_on_loss', 'post_combat_mana', 'proliferate', 'self_pump', 'slug', 'tapgroup_drain', 'team_double_strike', 'team_double_strike_attack', 'team_haste', 'team_infect', 'team_lifelink', 'team_mill_tap', 'token_drain', 'token_mult', 'toughness_damage', 'treasure_value'])   # every effect key _statics reads (keep in step with it)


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
        if not profile.keep_if_any and not profile.free_enablers:
            # no key cards listed (damage decks, most auto profiles): judge the hand on lands alone,
            # otherwise no hand could ever reach the score and every game mulligans to the limit
            self.keep7 = self.keep6 = min(self.keep7, 1)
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
        from . import battle
        self._battle = {n: battle.read(c) for n, c in self.card.items() if c is not None}
        self._battle = {n: e for n, e in self._battle.items() if e}
        # double-faced and split cards: the deck says "Strength of the Harvest", the card is "A // B"
        self._dn = {c.name: n for n, c in self.card.items() if c is not None}
        for d in (self._battle, self._etb, self._outlet, self._odraw):
            for full, short in self._dn.items():
                if short in d and full not in d:
                    d[full] = d[short]
        self._clones |= {n for n, e in self._battle.items() if e.get("clone")}
        self._clones |= {full for full, short in self._dn.items() if short in self._clones}
        self._battle_cmd = battle.read(self.commander) if self.has_commander else {}
        self._trace = None
        self._phage = self.has_commander and self.commander.name == "Phage the Untouchable"
        self._big = sorted((c for n, c in self.card.items() if c is not None and c.is_type("creature")),
                           key=lambda c: -((c.power or 0) + 3 * bool(self._battle.get(c.name))))
        self._gy_tutors = {t.name for t in self.p.tutors if t.timing == "graveyard"}
        mvs = [c.mv for c in (self.db.get(n) for n in self.cards if n != EMPTY) if c is not None]
        self._avg_mv = sum(mvs) / max(1, len(mvs))
        self._gear_pool = [(n, self.card[n]) for n, e in self._battle.items() if "gear" in e and e["gear"]["power"] and self.card.get(n)]
        self._discard = {n for n, c in self.card.items() if c is not None and re.search(
            r"(then |, )discard (a|two|three) cards?|^discard (a|two) cards?|as an additional cost to cast this spell, discard",
            (c.oracle or "").lower()) and "opponent" not in (c.oracle or "").lower().split("discard")[0][-30:]}
        self._alt_upkeep = {n: f for n, f in ((n, ALT_UPKEEP.get(n)) for n in self.card) if f}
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
            base = (self.cmd_mv if needs_cmd else 0)
            floor = kit.extra + pen + base + extra_cc       # lower bound on the line's cost so far
            slot_opts = []
            slot_min = []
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
                    o = next(iter(opts))
                    m = o[1] + (sum(map(abs, o[2])) if o[2] else 0)
                    slot_opts.append([o])
                else:
                    keyed = [(o[1] + (sum(map(abs, o[2])) if o[2] else 0), len(o[0]), i, o) for i, o in enumerate(opts)]
                    keyed.sort()
                    m = keyed[0][0]
                    slot_opts.append([k[3] for k in keyed[:14]])
                slot_min.append(m)
                floor += m
                if floor > upper:                            # already too expensive: skip the remaining slots
                    ok = False
                    break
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
            order = sorted(range(len(slot_opts)), key=lambda i: len(slot_opts[i]))     # stable, as before
            slot_opts = [slot_opts[i] for i in order]
            # cheapest possible cost of the remaining slots, for pruning
            mins = [slot_min[i] for i in order]
            suffix = [0] * (len(mins) + 1)
            for i in range(len(mins) - 1, -1, -1):
                suffix[i] = suffix[i + 1] + mins[i]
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
                need = int(d.get("needs", cost))     # mana that must be free to start (a warped Jewel: 3 in, 3 back)
                for i in range(len(pools)):
                    if pools[i] - spent[i] >= need:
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
            if not k and dmg:
                k = self._threshold_hit(dmg, T)
            if k:
                if DISRUPTION.get(self.disruption):
                    T = self._disrupt(order, hsz, T, rng)
                    if T is None:
                        return None, None
                return T, k
        return None, None

    disruption = "none"

    def _disrupt(self, order, hsz, T, rng):
        """Opponents who interact (a light model): each opponent draws an answer (removal or a counterspell)
        with some chance each turn and holds up to two. A win attempt is stopped while they hold more answers
        than you have protection (counterspells, protection spells, hexproof/shroud/indestructible givers)
        seen so far; a stopped attempt costs a turn and the answers used, and your protection is spent."""
        rate = DISRUPTION[self.disruption]
        opps = self.p.opponents or self.fmt.opponents or 1
        held = [0] * opps
        prot_used = 0
        t = 1
        while True:
            while t <= T:
                for i in range(opps):
                    if held[i] < 2 and rng.random() < rate:
                        held[i] += 1
                t += 1
            seen = order[: hsz + T]
            prot = sum(1 for n in seen if self.roles.get(n, set()) & {"protection", "counterspell"}) - prot_used
            answers = sum(held)
            if answers <= max(0, prot):
                return T
            # stopped: your protection trades with answers, then one more answer stops the attempt
            used = max(0, prot)
            prot_used += used
            need = used + 1
            for i in range(opps):
                while need and held[i]:
                    held[i] -= 1
                    need -= 1
            T += 1
            if T > self.p.max_turn:
                return None

    # ------------------------------------------------------- damage (non-combo wins)
    def _kind_match(self, c, kind: str) -> bool:
        for k in kind.split("|"):
            if k in ("noncreature", "nonland") and not c.is_type(k[3:]):
                return True
            if k in ("spell", "") and not c.is_land:
                return True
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
        """Greedy goldfish race against opponents with no blockers or removal. Each turn it casts what
        does the most per mana and attacks with everything that can. It covers every way to take
        players out that EDHREC strategies use (see battle.py): creatures and tokens, anthems,
        counters, equipment and auras, team pumps, double strike, extra combats and turns, haste,
        commander damage, infect, toxic and proliferate, mill, cheating creatures in, burn and X
        spells, storm, drains (end step, upkeep, enter and cast triggers, opponents' draws and upkeeps),
        aristocrats and fling outlets, lifegain payoffs, landfall, pingers and the copy engines.
        Spells and auras that need an opponent's creature to target are assumed to have one.
        Returns, for each turn, cumulative life damage (summed over opponents), attacking power,
        commander damage, poison, cards milled and "lethal progress" (opponents' worth of each)."""
        from .battle import read as bread, X_GUESS
        cast = Counter()
        perms = _Tracked()    # cards on the battlefield (Card objects, for counts and statics)
        engines = []          # drains in play
        creatures = []        # dicts: name, p, tg, turn, haste, cmd, token, ctr, types, card, gear, ...
        dealt, cmd_dmg, poison, milled, gained, gain_events = 0.0, 0.0, 0.0, 0.0, 0.0, 0
        opp = self.p.opponents or 1
        life = self.p.life or self.fmt.life
        lib0 = max(1, self.fmt.deck_size - 7)
        out = {"dealt": [], "power": [], "cmd": [], "poison": [], "milled": [], "progress": [], "why": [], "alt": []}
        _, cmd_any = self.commander_turns(order, hsz, T)
        cmd = self.commander
        drains = self.p.drains
        by_card: dict[str, list] = {}
        for d in drains:
            by_card.setdefault("__cmd__" if d.get("commander") else d["card"], []).append(d)
        B = self._battle
        for n_, e_ in list(B.items()) + ([("__cmd__", self._battle_cmd)] if self.has_commander else []):
            if e_.get("drain") and n_ not in by_card and not (n_ == self.commander.name and "__cmd__" in by_card):
                by_card[n_] = [{"card": n_, "commander": n_ == "__cmd__", "when": d.get("when", "end"), "amount": d.get("amount", 1),
                                "count": d.get("count"), "kind": d.get("kind", "creature"), **({"min_mv": d["min_mv"]} if "min_mv" in d else {})}
                               for d in e_["drain"]]
        bcmd = self._battle_cmd
        engines_c = self.p.copy_engines or []
        tokens = []           # token copies from copy engines (count for devotion and "X = number of")
        died = 0              # creatures sacrificed (a creature in the graveyard to reanimate)
        lands_before = 0
        alt_hit = None
        warp_used = set()     # cards cast for warp once: they come back from exile at full cost
        treasures = 0.0       # Treasure tokens waiting to be spent
        carry_mana = 0.0      # mana from last turn usable now: Neheb after combat, flash spells at the opponents' end step

        def fx(n):
            return bcmd if n == "__cmd__" else B.get(n, {})

        st_cache = {}
        static_rel = {}       # card -> has an effect _statics reads
        entered_pow = {}       # turn -> greatest power among creatures that entered (Alena, Kessig Trapper)
        nonlocal_burn = [0.0]  # damage from creature-enters triggers (Terror of the Peaks), folded into dealt each step

        def statics():
            """Effects of everything in play, merged (cached until the board changes)."""
            key = (perms.version, cast["__cmd__"])
            hit = st_cache.get(key)
            if hit is not None:
                return hit
            st_cache.clear()
            st_cache[key] = st = _statics()
            return st

        def _statics():
            st = {"anthem": [], "token_mult": 1, "ctr": (1, 0), "dmg_mult": 1, "dmg_plus": 0, "ds": False,
                  "haste": False, "infect": False, "tough": None, "exalted": 0, "combats": 0, "mill_mult": 1,
                  "gain_pc": 0, "lg_pay": [], "lg_ctr": [], "death": [], "fling": 0, "attack_drain": [],
                  "landfall_drain": [], "slug": [], "prolif": [], "self_pump": [], "death_mult": 1,
                  "gear_tutor": set(), "mill_tap": False, "tapgroup": [], "grant_cascade": [], "blink": [],
                  "etb_power": [], "token_drain": [], "ds_one": False, "mill_on_loss": False, "dmg_to_mill": False,
                  "burn_mult": 1, "double_loss": False, "warp": [], "free": [], "myriad": [], "tval": 1,
                  "etb_power_burn": 0, "exile_cascade": False, "flash_all": False, "post_mana": False, "end_turn": [],
                  "lifelink": False}
            srcs = [(x.name, x) for x in perms] + ([("__cmd__", cmd)] if cast["__cmd__"] else [])
            for n, _c in srcs:
                rel = static_rel.get(n)
                if rel is None:                         # does this card have any effect read below?
                    rel = static_rel[n] = not _STATIC_KEYS.isdisjoint(fx(n))
                if not rel:
                    continue
                e = fx(n)
                for a in e.get("anthem", ()):
                    st["anthem"].append((a[0], a[1], a[2], n))
                st["token_mult"] *= e.get("token_mult", 1)
                if "counter_mult" in e:
                    m, p = e["counter_mult"]
                    st["ctr"] = (st["ctr"][0] * m, st["ctr"][1] + p)
                st["dmg_mult"] *= e.get("damage_mult", 1)
                st["dmg_plus"] += e.get("damage_plus", 0)
                st["ds"] |= bool(e.get("team_double_strike")) and not self.card.get(n, cmd).is_type("instant")
                st["haste"] |= bool(e.get("team_haste"))
                if e.get("grant_warp"):
                    st["warp"].append(e["grant_warp"])
                if e.get("free_cast"):
                    st["free"].append(e["free_cast"])
                if e.get("grant_myriad"):
                    st["myriad"].append(e["grant_myriad"])
                st["tval"] = max(st["tval"], e.get("treasure_value", 1))
                st["etb_power_burn"] += 1 if e.get("etb_power_burn") else 0
                st["exile_cascade"] |= bool(e.get("exile_cascade"))
                st["flash_all"] |= bool(e.get("flash_all"))
                st["post_mana"] |= bool(e.get("post_combat_mana"))
                st["ds"] |= bool(e.get("team_double_strike_attack"))
                if e.get("end_turn") and e["end_turn"].get("tap"):
                    st["end_turn"].append((n, e["end_turn"]))
                st["infect"] |= bool(e.get("team_infect"))
                st["tough"] = st["tough"] or e.get("toughness_damage")
                st["exalted"] += e.get("exalted", 0)
                if e.get("extra_combat", ("", 0))[0] == "each":
                    st["combats"] += e["extra_combat"][1]
                st["mill_mult"] *= e.get("mill_mult", 1)
                st["lifelink"] = st.get("lifelink", False) or bool(e.get("team_lifelink"))
                st["gain_pc"] += e.get("gain_per_creature", 0)
                if "lifegain_payoff" in e:
                    st["lg_pay"].append(e["lifegain_payoff"])
                if "lifegain_counter" in e:
                    st["lg_ctr"].append((n, e["lifegain_counter"]))
                if "death_drain" in e:
                    st["death"].append(e["death_drain"])
                st["fling"] = max(st["fling"], e.get("fling_outlet", 0))
                st["attack_drain"] += [(n, a) for a in e.get("attack_drain", ())]
                st["landfall_drain"] += e.get("landfall_drain", [])
                st["slug"] += e.get("slug", [])
                if e.get("proliferate"):
                    st["prolif"].append(e["proliferate"])
                st["self_pump"] += [(n, w, a) for w, a in e.get("self_pump", ())]
                st["death_mult"] = max(st["death_mult"], e.get("death_mult", 1))
                if e.get("gear_tutor"):
                    st["gear_tutor"].add(e["gear_tutor"])
                st["mill_tap"] |= bool(e.get("team_mill_tap"))
                if e.get("tapgroup_drain"):
                    st["tapgroup"].append(e["tapgroup_drain"])
                if e.get("grant_cascade"):
                    st["grant_cascade"].append(e["grant_cascade"])
                if e.get("creature_etb_power"):
                    st["etb_power"].append(e["creature_etb_power"])
                if e.get("token_drain"):
                    st["token_drain"].append(e["token_drain"])
                st["ds_one"] |= bool(e.get("ds_one"))
                st["mill_on_loss"] |= bool(e.get("mill_on_loss"))
                st["dmg_to_mill"] |= bool(e.get("mill_from_damage"))
                st["burn_mult"] *= e.get("burn_mult", 1)
                st["double_loss"] |= bool(e.get("double_loss"))
                if e.get("blink") and e["blink"]["when"] != "now":
                    st["blink"].append((n, e["blink"]))
            st["combats"] = min(st["combats"], 3)
            return st

        def count(kind):
            if kind in (None, "permanent"):
                return len(perms) + len(tokens) + sum(1 for x in creatures if x["token"])
            if kind == "creature":
                return len(creatures)
            if kind == "land":
                return lands_before
            if kind == "opponents":
                return opp
            if kind == "graveyard":
                return min(30, 2 + 2 * t_now + sum(1 for x in perms if x.is_type("instant") or x.is_type("sorcery")) + died)
            if kind == "hand":
                return 3
            if kind == "named":
                return 0
            n = sum(1 for c in perms if self._kind_match(c, kind))
            if n == 0 and kind not in ("aura", "equipment", "artifact", "enchantment", "instant", "sorcery"):
                n = sum(1 for x in creatures if kind in x["types"])
            return n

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
            return any(self._outlet.get(x.name) == "free" for x in perms) or any(
                self._outlet.get(x) == "free" and self.is_land.get(x) for x in hand) or any(
                fx(x.name).get("fling_outlet") for x in perms)

        def power_of(x, st, pump=0, ds_all=False):
            """(damage dealt by this attacker, is infect, double strike)."""
            p = x["p"] + x["ctr"] + x["gear"] + x["pump"] + pump
            sc = x.get("scale")
            if sc:
                k = sc[1]
                p += sc[0] * (sum(1 for y in creatures if y["name"] == x["name"]) - sc[2] if k == "named" else
                              max(0, count(k) - sc[2]))
            for amt, scope, other, src in st["anthem"]:
                if other and src == x["name"]:
                    continue
                if scope in ("creature", "", "chosen") or (scope == "token" and x["token"]) or scope in x["types"]:
                    p += amt
            if st["tough"] == "all" or (st["tough"] == "defender" and x["defender"]):
                tg = x["tg"] + x["ctr"] + x["gear"] + x["pump"] + pump
                p = max(p, tg)
            ds = x["ds"] or st["ds"] or ds_all
            return max(0.0, p), (x["infect"] or st["infect"]), ds

        def new_creature(name, c, p, tg, turn, haste=False, is_cmd=False, token=False, types="", flags=None):
            flags = flags or {}
            e = {} if token else fx(name)
            x = {"name": name, "p": float(p or 0), "tg": float(tg or 0), "turn": turn,
                 "haste": haste or bool(e.get("haste")) or bool(flags.get("haste")), "cmd": is_cmd, "token": token,
                 "ctr": 0.0, "types": types, "gear": 0.0, "pump": 0.0, "scale": e.get("scale"),
                 "infect": bool(e.get("infect")) or bool(flags.get("infect")), "toxic": e.get("toxic", 0),
                 "ds": bool(e.get("double strike")) or bool(flags.get("double strike")),
                 "lifelink": bool(e.get("lifelink")), "sneak": False, "myriad": bool(e.get("myriad")),
                 "defender": bool(e.get("defender")) or (c is not None and "Defender" in (c.keywords or ()))}
            if not types and c is not None:
                x["types"] = c.type_line.lower()
            st = statics()
            ec = e.get("etb_counters", 0)
            if ec:
                n = X_GUESS if ec == -1 else ec
                x["ctr"] += n * st["ctr"][0] + st["ctr"][1]
            creatures.append(x)
            entered_pow[turn] = max(entered_pow.get(turn, 0.0), float(p or 0))
            if st["etb_power_burn"] and not e.get("etb_power_burn"):   # Terror of the Peaks
                nonlocal_burn[0] += st["etb_power_burn"] * float(p or 0) * st["dmg_mult"]
            # creature-enters triggers in play: lifegain (Soul Warden), counters on each (Cathars' Crusade)
            if st["gain_pc"]:
                lifegain(st["gain_pc"], st)
            gain("creature_etb")
            for n2, _c2 in [(y.name, y) for y in perms] + ([("__cmd__", cmd)] if cast["__cmd__"] else []):
                for ce in fx(n2).get("counters", ()):
                    if ce["when"] == "creature_etb":
                        if ce["on"] == "new":
                            if not token or ce.get("tokens", True):
                                x["ctr"] += ce["n"] * st["ctr"][0] + st["ctr"][1]
                        elif n2 != name:
                            add_counters(ce, n2, st)
            if st["etb_power"] and x["p"] + x["ctr"] > 0:
                nonlocal dealt
                for who in st["etb_power"]:
                    dealt += (x["p"] + x["ctr"]) * (opp if who == "each" else 1)
            return x

        def add_counters(ce, src, st):
            k = ce["n"] * st["ctr"][0] + st["ctr"][1]
            if ce["on"] == "each":
                for y in creatures:
                    y["ctr"] += k
            elif ce["on"] == "self":
                for y in creatures:
                    if y["name"] == src or (src == "__cmd__" and y["cmd"]):
                        y["ctr"] += k
                        break
            elif creatures:
                best(creatures)["ctr"] += k

        def best(xs):
            return max(xs, key=lambda y: (y["cmd"], y["p"] + y["ctr"] + y["gear"]))

        def lifegain(amount, st, events=1):
            nonlocal gained, gain_events, dealt
            gained += amount
            gain_events += events
            for pay in st["lg_pay"]:
                per = amount if pay["amount"] == "same" else pay["amount"] * events
                dealt += per * (opp if pay["each"] else 1)
            for src, on in st["lg_ctr"]:
                add_counters({"n": events, "on": "self" if on == "one" else "each"}, src, st)

        def gain(when, k=1, only=None):
            """Life gained by 'you gain N life' effects in play (or `only`, the card just cast)."""
            srcs = [only] if only else [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else [])
            st2 = None
            for n2 in srcs:
                for g in fx(n2).get("gain", ()):
                    if g["when"] == when:
                        st2 = st2 or statics()
                        amt = g["amount"] if g["amount"] != "same" else max(1, opp)
                        lifegain(amt * k, st2, events=k)

        def landfall(k, st):
            nonlocal dealt, poison
            for _ in range(k):
                for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                    e = fx(n2)
                    for spec in e.get("tokens", ()):
                        if spec[0] == "landfall":
                            make_tokens(spec, n2, st)
                    for ce in e.get("counters", ()):
                        if ce["when"] == "landfall":
                            add_counters(ce, n2, st)
                    for me in e.get("mill", ()):
                        if me["when"] == "landfall":
                            mill(me["n"], me["each"], st, me.get("x"))
                    for ld in e.get("landfall_drain", ()):
                        dealt += ld["amount"] * (opp if ld["each"] else 1)
                    for nm, w, a in st["self_pump"]:
                        if w == "landfall" and nm == n2:
                            for y in creatures:
                                if y["name"] == n2 or (n2 == "__cmd__" and y["cmd"]):
                                    y["pump"] += a
                                    break
                    if e.get("proliferate") == "landfall" and poison:
                        poison += min(opp, poison)
                gain("landfall")

        def reetb(all_=False):
            """Flicker the permanent with the best enter-the-battlefield effect (or all of them)."""
            nonlocal dealt
            st2 = statics()

            def score(x):
                e2 = fx(x.name)
                return etb_value(x) + sum(sp[1] * (sp[2] + 1) for sp in e2.get("tokens", ()) if sp[0] == "now" and sp[1] > 0) + \
                    sum(1 for g in e2.get("gain", ()) if g["when"] == "now") + (2 if "cheat" in e2 else 0)
            cands = [x for x in perms if score(x) > 0]
            for x in (cands if all_ else sorted(cands, key=score, reverse=True)[:1]):
                dealt += etb_value(x)
                for spec in fx(x.name).get("tokens", ()):
                    if spec[0] == "now":
                        make_tokens(spec, x.name, st2)
                gain("now", only=x.name)

        def free_top(ok, n=1, put=False, until=False):
            """Cast (or put onto the battlefield) the next nonland card(s) off the top for free.
            until=True: discover, keep going until a card that qualifies."""
            nonlocal dealt, drawn
            lib = order[hsz + t_now + int(drawn):]
            got = 0
            for n3 in lib:
                if got >= n:
                    break
                c3 = self.card.get(n3)
                if n3 in revealed or c3 is None or n3 == EMPTY:
                    continue
                revealed.add(n3)
                if c3.is_land or not ok(c3):
                    if not until:
                        got += 1
                    continue
                got += 1
                cast[n3] += 1
                dealt += etb_value(c3) + self.p.damage_cards.get(n3, 0) * opp
                b3 = B.get(n3, {})
                if "burn" in b3 and isinstance(b3["burn"][0], (int, float)):
                    dealt += b3["burn"][0] * (opp if b3["burn"][1] == "each" else 1)
                if not (c3.is_type("instant") or c3.is_type("sorcery")):
                    perms.append(c3)
                if c3.is_type("creature"):
                    new_creature(n3, c3, c3.power, c3.toughness, t_now)
                if self._trace is not None:
                    self._trace.append(f"T{t_now}: free {n3}")

        def venture():
            """The Undercity (the initiative). The path the race takes, best for damage:
            Secret Entrance (a basic land) -> Forge (two +1/+1 counters; Lost Well if no creature) ->
            Trap! (target player loses 5; Stash after Lost Well) -> Catacombs (a 4/1 Skeleton with menace) ->
            Throne of the Dead Three (best creature of the top ten onto the battlefield with three +1/+1
            counters). Completing it starts a new run on the next venture."""
            nonlocal undercity, drawn, dealt, mana
            st2 = statics()
            room = undercity
            undercity = (undercity + 1) % 5
            if room == 0:
                drawn += 1                                    # the basic land comes to hand
            elif room == 1:
                if creatures:
                    best(creatures)["ctr"] += 2 * st2["ctr"][0] + st2["ctr"][1]
                    path.append("forge")
                else:
                    path.append("well")
            elif room == 2:
                if path and path[-1] == "forge":
                    dealt += 5 * st2["dmg_mult"]
                else:
                    mana += 1                                 # Stash: a Treasure
            elif room == 3:
                make_tokens(("now", 1, 4.0, 1.0, {"types": "skeleton"}), "Undercity", st2)
            else:
                path.clear()
                top = order[hsz + t_now + int(drawn): hsz + t_now + int(drawn) + 10]
                cs = [self.card[n] for n in top if self.card.get(n) is not None and self.card[n].is_type("creature")
                      and cast[n] == 0]
                if cs:
                    bc = max(cs, key=lambda c: (c.power or 0) + 5 * bool(self._etb.get(c.name)))
                    n3 = self._dn.get(bc.name, bc.name)
                    cast[n3] += 1
                    perms.append(bc)
                    dealt += etb_value(bc)
                    engines.extend(by_card.get(n3, []))
                    y = new_creature(n3, bc, bc.power, bc.toughness, t_now)
                    y["ctr"] += 3 * st2["ctr"][0] + st2["ctr"][1]

        path: list = []
        sagas: list = []

        def make_tokens(spec, src, st, attacking=False):
            when, n, p, tg, flags = spec
            if n == -1:
                k = flags.get("x")
                if k == "power_self":
                    me = [y for y in creatures if y["name"] == src or (src == "__cmd__" and y["cmd"])]
                    n = int(power_of(me[0], st)[0]) if me else 1
                else:
                    n = (sum(1 for y in creatures if y["name"] == src) if k == "named" else count(k)) if k else X_GUESS
            n = int(n * st["token_mult"] + (0.5 if n % 1 else 0))
            if flags.get("named_bonus"):
                p = tg = 2 + cast[src] - 1
            for _ in range(min(n, 60)):
                x = new_creature(src + " token", None, p, tg, t_now, haste=attacking, token=True,
                                 types=flags.get("types", ""), flags=flags)
                x["attacking"] = attacking
                if flags.get("pt_x"):
                    x["scale"] = (1, "creature", 0)
            nonlocal dealt
            for a, each in st["token_drain"]:
                dealt += a * min(n, 60) * (opp if each else 1)
            return n

        def mill(n, each, st, x=None):
            nonlocal milled
            if x:
                n = count(x)
            milled += n * (opp if each else 1) * st["mill_mult"]

        def opp_lib():
            return max(1, lib0 - (t_now - 1) * (1 + sum(v for k, v in self._xdraw.items() if cast[k])))

        def progress():
            life_p = dealt / life
            if self.has_commander:
                life_p += cmd_dmg * (1 / 21 - 1 / life)
            return life_p + poison / 10 + milled / opp_lib()

        hand = []
        t_now = 1
        extra_turns = 0
        cast_t: dict = {}
        revealed: set = set()        # cards cascade/discover already took from the library
        monarch = False
        initiative = False
        undercity = 0         # rooms of the Undercity done in the current run
        drawn = 0.0           # extra cards from cantrips and draw engines
        draw_rate = 0.0
        gear_wait: list = []          # equipment and auras waiting for a creature or equip mana

        def equip_all(mana):
            for g in list(gear_wait):
                if not creatures:
                    break
                cost = g.get("equip", 0)
                if cost > mana:
                    continue
                mana -= cost
                gear_wait.remove(g)
                tgt = [y for y in creatures if y["cmd"]] or [y for y in creatures if not y["token"]] or creatures
                b = best(tgt)
                b["gear"] += g["power"] + (count(g["each"]) if g.get("each") else 0)
                b["ds"] |= "double strike" in g["grants"]
                b["infect"] |= "infect" in g["grants"]
                b["haste"] |= "haste" in g["grants"]
                b["lifelink"] |= "lifelink" in g["grants"]
            return mana

        def on_death(k=1):
            nonlocal dealt, died
            died += k
            st2 = statics()
            for a, each in st2["death"]:
                dealt += a * k * (opp if each else 1) * st2["death_mult"]
            gain("death", k)
        for t in range(1, T + 1):
            t_now = t
            dealt_at_start = dealt
            if t > 1:
                drawn += draw_rate
                for x in list(perms):                           # Deep Space 9: permanents off the top every upkeep
                    tb = fx(x.name).get("top_to_battlefield")
                    if tb and tb["upkeep"]:
                        free_top(lambda c3: not (c3.is_type("instant") or c3.is_type("sorcery")), n=int(tb["n"]))
            hand = order[: hsz + t + int(drawn)]
            pool = self.mana_by_turn(hand, t)
            mana = pool[-1]
            st0 = statics()
            for x in list(perms):                               # treasure each upkeep / from opponents' draws
                tr = fx(x.name).get("treasure")
                if tr and tr["when"] == "upkeep":
                    treasures += tr["n"]
                elif tr and tr["when"] == "opp_draw" and t > 1:
                    treasures += tr["n"] * opp
            base_mana = mana + carry_mana
            treasures_at_start, tval_at_start = treasures, st0["tval"]
            mana = base_mana + treasures * st0["tval"]
            carry_mana = 0.0
            if self._trace is not None and (treasures or base_mana != pool[-1]):
                self._trace.append(f"T{t}: +{treasures:g} treasures, +{base_mana - pool[-1]:g} carried mana")
            lands_now = self._lands_played
            new_lands = max(0, lands_now - lands_before)
            left = T - t + 1
            turns_here = 1
            sub = 0
            while sub < turns_here:
                sub += 1
                if sub > 1:
                    mana = pool[-1]                             # an extra turn: untap
                st = statics()
                # ------------------------------------------------ opponents' turns since ours
                if t > 1 and sub == 1:
                    extra = sum(v for k, v in self._xdraw.items() if (cast["__cmd__"] if k == "__cmd__" else cast[k]))
                    for d in engines:
                        if d["when"] == "opp_draw":
                            dealt += opp * d["amount"] * ((0 if d.get("skip_first") else 1) + extra)
                    for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                        for spec in fx(n2).get("tokens", ()):
                            if spec[0] == "opp_cast":
                                make_tokens(("now", max(1, round(spec[1] * opp * 0.7))) + tuple(spec[2:]), n2, st)
                        for ce in fx(n2).get("counters", ()):
                            if ce["when"] == "opp_cast":
                                add_counters(dict(ce, n=ce["n"] * opp), n2, st)
                    for sl in st["slug"]:
                        if sl["amount"] == "half":
                            dealt += opp * max(0, (life - dealt / opp)) / 2
                        else:
                            dealt += sl["amount"] * (opp if sl["each"] else 1)
                    for n2 in [y.name for y in perms]:
                        for me in fx(n2).get("mill", ()):
                            if me["when"] == "opp_untap":
                                mill(min(12, t + 2), True, st)
                # ------------------------------------------------ upkeep
                for d in engines:
                    if d["when"] == "upkeep":
                        dealt += opp * (d["amount"] or count(d.get("count") or "permanent"))
                for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                    e = fx(n2)
                    for spec in e.get("tokens", ()):
                        if spec[0] == "upkeep" and lands_before >= (spec[4].get("min_lands", 0) if len(spec) > 4 else 0):
                            make_tokens(spec, n2, st)
                    for ce in e.get("counters", ()):
                        if ce["when"] == "upkeep":
                            add_counters(ce, n2, st)
                    for me in e.get("mill", ()):
                        if me["when"] == "upkeep":
                            mill(me["n"], me["each"], st, me.get("x"))
                    for pe in e.get("poison", ()):
                        if pe["when"] == "upkeep":
                            poison += pe["n"] * (opp if pe["each"] else 1)
                gain("upkeep")
                for sg in list(sagas):
                    make_tokens(sg[0], "saga", st)
                    sg[1] -= 1
                    if sg[1] <= 0:
                        sagas.remove(sg)
                if initiative:
                    venture()
                for _, bl in st["blink"]:
                    if bl["when"] in ("upkeep", "activated"):
                        reetb(bl["all"])
                if "upkeep" in st["prolif"] and poison:
                    poison += min(opp, poison) * st["prolif"].count("upkeep")
                # Felidar Sovereign and friends: checked at upkeep
                for x in perms:
                    a = self._alt_upkeep.get(x.name)
                    if a and alt_hit is None and a(life + gained, creatures, power_of, st):
                        alt_hit = x.name
                # ------------------------------------------------ land drop: landfall
                if sub == 1 and new_lands:
                    hl = [n for n in hand if self.is_land.get(n)]
                    fetch_share = sum(1 for n in hl if B.get(n, {}).get("fetch")) / max(1, len(hl))
                    landfall(new_lands + round(new_lands * fetch_share), st)
                    lands_before = lands_now
                if False:
                    for _ in range(new_lands):
                        for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                            e = fx(n2)
                            for spec in e.get("tokens", ()):
                                if spec[0] == "landfall":
                                    make_tokens(spec, n2, st)
                            for ce in e.get("counters", ()):
                                if ce["when"] == "landfall":
                                    add_counters(ce, n2, st)
                            for me in e.get("mill", ()):
                                if me["when"] == "landfall":
                                    mill(me["n"], me["each"], st, me.get("x"))
                            for ld in e.get("landfall_drain", ()):
                                dealt += ld["amount"] * (opp if ld["each"] else 1)
                            for nm, w, a in st["self_pump"]:
                                if w == "landfall" and nm == n2:
                                    for y in creatures:
                                        if y["name"] == n2 or (n2 == "__cmd__" and y["cmd"]):
                                            y["pump"] += a
                                            break
                            if e.get("proliferate") == "landfall" and poison:
                                poison += min(opp, poison)
                    lands_before = lands_now
                # ------------------------------------------------ main phase: choose what to cast
                attackers_next = [y for y in creatures if y["turn"] < t or y["haste"] or st["haste"]]
                n_att = len(attackers_next)
                att_power = sum(power_of(y, st)[0] for y in attackers_next)
                combats = 1 + st["combats"]
                options = []
                st_w = statics()

                def warp_cost(n, c):
                    """Warp cost if the card can be warped from hand now (its own warp, or one a permanent grants)."""
                    if n in warp_used:
                        return None
                    if not c.is_type("creature"):
                        # a noncreature artifact is only worth warping for what it does the turn it's out (cascade,
                        # Deep Space 9, Chimil, Darksteel Monolith, enter triggers); rocks stay in the mana model
                        ee = B.get(n, {})
                        if not c.is_type("artifact") or n in self.p.oneshot or n in self.p.reducers:
                            return None
                        if n in self.p.rocks and n not in self.p.draw:
                            return None                         # a plain rock: the mana model casts it
                        if not (any(ee.get(k) for k in ("free_cast", "top_to_battlefield", "cascade", "discover", "end_discover",
                                                         "cast_copies", "burn")) or self._etb.get(n) or n in self.p.draw):
                            return None
                    costs = [B.get(n, {}).get("warp")]
                    for g in st_w["warp"]:
                        for k in g["kinds"]:
                            words = k.split()
                            if all((w in (c.type_line or "").lower()) if w not in ("red", "blue", "black", "white", "green")
                                   else ({"red": "R", "blue": "U", "black": "B", "white": "W", "green": "G"}[w] in (c.colors or ()))
                                   for w in words if w not in ("card",)):
                                costs.append(g["cost"])
                    costs = [x for x in costs if x is not None and x < c.mv]
                    return min(costs) if costs else None
                warp_pending, warped_now = {}, set()
                warp_perm = []        # noncreature artifacts warped this turn: exiled at end step
                dash_pending, dashed_now = {}, set()
                exile_casc_used = [False]

                def free_ok(fc, c):
                    k = fc["kind"]
                    if k == "exile":                            # Dragon's Smile, Warped Space: a card coming back from exile
                        return c.name in warp_used or self._dn.get(c.name, c.name) in warp_used
                    return k == "any" or (k == "colorless" and not c.colors and not c.is_land) or (k in (c.type_line or "").lower())
                free_left = sum(g["per_turn"] for g in st_w["free"])
                watching = engines + [d for k, ds in by_card.items() if k in hand or k == "__cmd__" for d in ds]
                avail = Counter(hand)
                spells_now = 0

                def value(n, c, e, is_cmd=False):
                    """Rough damage (in life-equivalents over all opponents) this card adds by the end."""
                    swings = max(0, left - 1) * combats
                    haste = bool(e.get("haste")) or st["haste"]
                    v = 0.0
                    pw = c.power if (c.power is not None and c.is_type("creature")) else 0
                    if c.is_type("creature"):
                        p = (pw or 0) + (X_GUESS if e.get("etb_counters") == -1 else e.get("etb_counters", 0))
                        sc = e.get("scale")
                        if sc:
                            p += sc[0] * max(0, count(sc[1]) - sc[2])
                        p += sum(a[0] for a in st["anthem"] if a[1] in ("creature", "", "chosen"))
                        if st["tough"] and c.toughness:
                            p = max(p, c.toughness)
                        mult = 2 if (e.get("double strike") or st["ds"]) else 1
                        k = (swings + (combats if haste else 0)) * mult
                        if e.get("infect") or st["infect"]:
                            v += p * k * life / 10
                        else:
                            v += p * k
                    for spec in e.get("tokens", ()):
                        when, n, p, tg, f = spec
                        if n == -1:
                            k = f.get("x")
                            n = (cast[c.name] + 1 if k == "named" else count(k)) if k else X_GUESS
                        n *= st["token_mult"]
                        if f.get("named_bonus"):
                            p = 2 + cast[c.name]
                        per = n * (p + sum(a[0] for a in st["anthem"] if a[1] in ("creature", "token", "", "chosen")))
                        if when == "now":
                            v += per * (swings + (combats if f.get("haste") or st["haste"] else 0))
                        elif when in ("upkeep", "end", "combat", "activated"):
                            v += per * max(0, left - 1) * max(0, left - 2) / 2 * combats + (per * combats if when == "combat" else 0)
                        elif when == "attack":
                            v += per * swings * 1.5
                        elif when == "landfall":
                            v += per * max(0, left - 1) * max(0, left - 2) / 2
                        elif when == "cast":
                            v += per * max(0, left - 1) * 1.5
                    for a in e.get("anthem", ()):
                        v += a[0] * max(1, n_att) * swings
                    if e.get("token_mult"):
                        v += 2
                    if "gear" in e:
                        g = e["gear"]
                        gp = g["power"] + (count(g["each"]) if g.get("each") else 0)
                        ds = "double strike" in g["grants"]
                        if creatures or cmd_any:
                            v += (gp + (att_power / max(1, n_att) if ds else 0)) * max(1, left - 1) * combats
                            if "infect" in g["grants"]:
                                v += gp * left * life / 10
                    for pu in e.get("pump", ()):
                        amt = pu["amount"] + (count(pu["each"]) if pu["each"] else 0)
                        if pu["when"] == "now":
                            v += amt * n_att * combats + (att_power if pu["double strike"] else 0)
                            if pu["infect"]:
                                v += (att_power + amt * n_att) * life / 10
                        else:
                            v += amt * n_att * swings
                    if "single_pump" in e and n_att:
                        sp = e["single_pump"]
                        b = max(power_of(y, st)[0] for y in attackers_next)
                        v += sp["amount"] * combats + (b if "double strike" in sp["grants"] else 0)
                        if "infect" in sp["grants"] or any(power_of(y, st)[1] for y in attackers_next):
                            v += (sp["amount"] + (b if "infect" in sp["grants"] else 0)) * life / 10
                    for ce in e.get("counters", ()):
                        k = ce["n"] * (max(1, n_att) if ce["on"] == "each" else 1)
                        v += k * (swings if ce["when"] == "now" else swings * max(1, left - 2) / 2)
                    if e.get("team_double_strike"):
                        v += att_power * (swings if not c.is_type("instant") else combats)
                    if e.get("team_haste"):
                        v += sum(power_of(y, st)[0] for y in creatures if y["turn"] == t) + 1
                    if e.get("toughness_damage"):
                        v += sum(max(0, y["tg"] - y["p"]) for y in creatures) * swings
                    if e.get("extra_combat"):
                        w, k = e["extra_combat"]
                        v += att_power * k * (1 if w == "now" else max(1, left - 1))
                    if e.get("extra_turn"):
                        v += (att_power + 2) * e["extra_turn"]
                    if e.get("team_infect"):
                        v += att_power * swings * life / 10
                    for pe in e.get("poison", ()):
                        v += pe["n"] * (opp if pe["each"] else 1) * life / 10 * (1 if pe["when"] == "now" else max(1, left - 1))
                    if e.get("proliferate"):
                        v += (min(opp, poison) * life / 10 + n_att) * (1 if e["proliferate"] == "now" else max(1, left - 1))
                    for me in e.get("mill", ()):
                        n = count(me["x"]) if me.get("x") else me["n"]
                        if me["when"] == "tapgroup":
                            n = me["n"] * (cast[c.name] + 1) / me.get("group", 4)
                        reps = 1 if me["when"] == "now" else max(1, left - 1)
                        v += n * (opp if me["each"] else 1) * st["mill_mult"] * reps * life / opp_lib()
                    if e.get("mill_mult"):
                        v += milled * life / opp_lib() * 0.5 + 2
                    if "cheat" in e:
                        bc = self._cheat_target(e["cheat"]["from"], hand, cast, died, e["cheat"].get("kind"), e["cheat"]["mv"] if isinstance(e["cheat"].get("mv"), int) else None)
                        if bc is not None:
                            v += (bc.power or 0) * (swings + (combats if e["cheat"]["from"] == "hand" else 0)) + etb_value(bc)
                    if e.get("pinger"):
                        v += e["pinger"] * max(0, left - 1)
                    for hd in e.get("hit_drain", ()):
                        v += (self._avg_mv if hd["amount"] == "mv" else hd["amount"]) * (opp if hd["each"] else 1) * max(1, n_att) * swings * 0.5
                    for ad in e.get("attack_drain", ()):
                        v += ad["amount"] * (opp if ad["each"] else 1) * (max(1, n_att) if ad["per"] == "attacker" else 1) * swings
                    if e.get("gain_per_creature"):
                        v += 1 + (sum(1 for p in st["lg_pay"]) * left)
                    if "lifegain_payoff" in e:
                        v += (gain_events + 1) * (opp if e["lifegain_payoff"]["each"] else 1) * max(1, left - 1) * 0.5
                    if "death_drain" in e or e.get("fling_outlet"):
                        v += (len(creatures) + 2) * (opp if e.get("death_drain", (0, False))[1] else 1) * (
                            1 if outlet_on() or e.get("fling_outlet") else 0.3)
                    for sl in e.get("slug", ()):
                        v += (20 if sl["amount"] == "half" else sl["amount"]) * (opp if sl["each"] else 1) * max(0, left - 1)
                    for ld in e.get("landfall_drain", ()):
                        v += ld["amount"] * (opp if ld["each"] else 1) * max(0, left - 1)
                    if "burn" in e:
                        amt, who = e["burn"]
                        if amt == "x":
                            amt = max(0, mana - int(c.mv))
                        elif amt == "power":
                            amt = max((power_of(y, st)[0] for y in creatures), default=0)
                        if e.get("burn_x"):
                            amt += count(e["burn_x"])
                        v += amt * (opp if who == "each" else 1)
                    if "storm" in e:
                        kind, amt = e["storm"]
                        k = spells_now + 1
                        v += amt * k * ({"mill": life / opp_lib(), "drain": 1, "damage": 1, "tokens": max(0, left - 1)}[kind])
                    if not c.is_land:                           # cast triggers of what's out (Talrand, Young Pyromancer)
                        for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] or cmd_any is not None else []):
                            for spec in fx(n2).get("tokens", ()):
                                if spec[0] == "cast" and self._spell_ok(c, spec[4].get("spell", "")) and n2 != c.name:
                                    v += spec[1] * st["token_mult"] * (spec[2] + 0.5) * max(0, left - 1) * combats
                        for y in creatures:
                            for w, a in (fx("__cmd__" if y["cmd"] else y["name"]).get("self_pump", ()) if not y["token"] else ()):
                                if w.startswith("cast") and self._spell_ok(c, w[5:].replace("_", " ")) and (y["turn"] < t or y["haste"]):
                                    v += a
                    if e.get("land_ramp"):
                        lf = sum(1 for x in perms if any(sp[0] == "landfall" for sp in fx(x.name).get("tokens", ())) or
                                 fx(x.name).get("landfall_drain") or any(ce["when"] == "landfall" for ce in fx(x.name).get("counters", ())))
                        lf += bool(bcmd.get("tokens") and any(sp[0] == "landfall" for sp in bcmd["tokens"]) and cast["__cmd__"])
                        v += e["land_ramp"] * lf * 4
                    for g in e.get("gain", ()):
                        v += (1 + len(st["lg_pay"]) * (opp if any(p["each"] for p in st["lg_pay"]) else 1)) * (
                            1 if g["when"] == "now" else max(1, left - 1)) * 0.6
                    if e.get("tapgroup_drain"):
                        v += e["tapgroup_drain"]["n"] * (opp if e["tapgroup_drain"]["each"] else 1) * 0.5
                    if e.get("team_mill_tap"):
                        v += sum(y["tg"] for y in creatures) * max(1, left - 1) * life / opp_lib()
                    if e.get("death_mult"):
                        v += 3
                    if e.get("crew") is not None and c.power and creatures:
                        v += c.power * swings
                    if e.get("cascade") or e.get("discover") or [x for x in st["grant_cascade"] if x == "*" or x in (c.type_line or "").lower()]:
                        v += 4 * (e.get("cascade", 0) or 1)
                    if e.get("grant_cascade"):
                        v += 3 * max(0, left - 1)
                    tb = e.get("top_to_battlefield")
                    if tb:                                      # Deep Space 9: ~40% of the deck are permanents worth ~4 each
                        v += tb["n"] * 0.4 * 4 * (1 + (max(0, left - 1) if tb["upkeep"] else 0))
                    if e.get("end_discover"):                   # Chimil: a free spell (mv <= 5) every end step
                        v += 4 * max(1, left)
                    if e.get("initiative"):
                        v += 6 + (0 if initiative else 5 * max(0, left - 1))
                    if e.get("monarch") and left > 1:
                        v += 1.5 * (left - 1)
                    if e.get("blink"):
                        bv = max((etb_value(x) for x in perms), default=0) + 2
                        v += bv * (1 if e["blink"]["when"] == "now" else max(1, left - 1))
                    if e.get("gear_tutor"):
                        v += 3
                    gm = e.get("grant_myriad")
                    if gm and opp > 1:                          # Cybermen Squadron: matching attackers hit every opponent
                        def _fits(tl, leg):
                            return (not gm["nonlegendary"] or not leg) and all(w in tl for w in gm["kind"].split())
                        on = sum(power_of(y, st)[0] for y in creatures if not y["myriad"] and _fits(y["types"], "legendary" in y["types"]))
                        inh = sum((self.card[h].power or 0) for h in set(hand) if self.card.get(h) is not None and self.card[h].is_type("creature")
                                  and _fits(self.card[h].type_line.lower(), "Legendary" in self.card[h].type_line))
                        v += (on + 0.5 * inh) * (opp - 1) * max(1, swings)
                    dd = self.p.draw.get(c.name)
                    if dd and left > 1:
                        v += int(dd.get("cards", 1)) * (1.5 if not dd.get("per_turn") else 1.5 * (left - 1))
                    if e.get("opp_cast_draw") and left > 1:
                        v += opp * 0.75 * (left - 1)
                    if self._alt_upkeep.get(c.name):
                        v += 1000 if self._alt_upkeep[c.name](life + gained, creatures, power_of, st, guess=True) else 0
                    return v

                for n in avail:
                    if cast[n] >= avail[n]:
                        continue
                    c = self.card.get(n)
                    if c is None or c.is_land:
                        continue
                    e = B.get(n, {})
                    burn = self.p.damage_cards.get(n, 0) * opp if (n not in self._etb and "burn" not in e) else 0
                    pw = c.power if (c.power is not None and c.is_type("creature")) else 0
                    val = burn + etb_value(c) + value(n, c, e)
                    if e.get("ritual_opp_hand") or e.get("impulse") or e.get("impulse_upkeep") or e.get("end_turn") or \
                            e.get("flash_all") or e.get("post_combat_mana") or e.get("treasure_value") or e.get("exile_cascade"):
                        val += 2
                    if e.get("free_cast"):                      # Darksteel Monolith: the big colorless cards in hand
                        val += sum((self.card[h].power or 0) for h in set(hand) if self.card.get(h) is not None
                                   and self.card[h].is_type("creature") and free_ok(e["free_cast"], self.card[h]))
                    if n in self._clones and not e.get("hasty_copy"):   # copies the best enter-the-battlefield drain out
                        bestv = max((etb_value(x) for x in perms + tokens if x.is_type("creature")), default=0)
                        val += bestv + max((y["p"] for y in creatures if not y["token"]), default=0) * max(0, left - 1)
                    if engine_on() and self._etb.get(n):        # dies -> token copies drain again
                        val += sum(e2.copies for e2 in engine_on()) * etb_value(c)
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
                        if d["when"] in ("etb", "cast") and self._kind_match(c, d["kind"]) and c.mv >= d.get("min_mv", 0):
                            val += d["amount"] * opp * max(1, left - 1) ** 0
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
                    late = "storm" in e or e.get("burn", (0,))[0] == "x" or "pump" in e or "single_pump" in e or \
                        (e.get("extra_combat", ("",))[0] == "now") or "extra_turn" in e
                    wc = warp_cost(n, c)
                    if wc is not None and wc < c.mv:
                        warp_pending[n] = wc
                        if n in self.p.rocks and int(self.p.rocks[n].get("gain", 1)) >= wc:
                            val += 10                           # warped Coveted Jewel pays for itself: free cards, do it first
                    dc = e.get("dash")
                    if dc is not None and dc < (wc if wc is not None else c.mv):
                        wc = dc
                        warp_pending.pop(n, None)
                        dash_pending[n] = dc
                    if e.get("mass_blink"):
                        if wc is None or warp_pending.get(n) is None:
                            continue                            # hard-cast, Worldgorger exiles everything you have
                        late = True                             # warp it last: at end step everything comes back
                    options.append((n, int(wc if wc is not None else c.mv), pw, burn, "Haste" in c.keywords, False, val, late))
                if cmd_any is not None and t >= cmd_any and not cast["__cmd__"]:
                    val = value("__cmd__", cmd, bcmd) + (cmd.power or 0) + sum(
                        opp * (d["amount"] or max(1, count(d.get("count") or "permanent"))) * left for d in by_card.get("__cmd__", ()))
                    if bcmd.get("grant_warp") or bcmd.get("team_haste"):
                        # an enabler commander (Tannuk): worth what it lets the creatures in hand do this game
                        big = [self.card[h] for h in set(hand) if self.card.get(h) is not None and self.card[h].is_type("creature")]
                        val += sum((x.power or 0) for x in big) * (2 if bcmd.get("grant_warp") else 1)
                    options.append(("__cmd__", int(cmd.mv), cmd.power or 0, 0, "Haste" in cmd.keywords, True, max(val, 1), False))
                # drain engines first (everything cast after them adds to them), then damage per mana;
                # storm, X spells, pumps and extra combats go last (they use what's already out)
                options.sort(key=lambda o: (o[7], not (o[5] and (bcmd.get("grant_warp") or bcmd.get("free_cast"))),
                                            not by_card.get(o[0]), -(o[6] / max(1, o[1]))))
                queue = [o for o in options for _ in range(1 if o[5] else avail[o[0]] - cast[o[0]])]
                pump_now, ds_now, extra_combats_now, infect_now = 0.0, False, 0, False
                pending_temp = None

                def mark_temp():
                    nonlocal pending_temp
                    if pending_temp:
                        kind_, src_, pre_ = pending_temp
                        for y_ in creatures[pre_:]:
                            if not y_["token"] and "temp" not in y_:
                                y_["temp"], y_["src"] = kind_, src_
                                break
                        pending_temp = None
                for n, mv, pw, burn, haste, is_cmd, _, late in queue:
                    mark_temp()
                    if free_left and not is_cmd and self.card.get(n) is not None and mv > 0 and \
                            any(free_ok(g, self.card[n]) for g in statics()["free"]):
                        mv = 0                                  # free cast (Darksteel Monolith)
                        free_left -= 1
                        warp_pending.pop(n, None)
                    if mv > mana and entered_pow.get(t, 0) >= 2:   # Alena: tap for {R} equal to the biggest arrival
                        for y in creatures:
                            if not y["token"] and y.get("pm_used") != t and fx("__cmd__" if y["cmd"] else y["name"]).get("power_mana") \
                                    and (y["turn"] < t or y["haste"] or statics()["haste"]):
                                mana += entered_pow[t]
                                y["pm_used"] = t
                                if self._trace is not None:
                                    self._trace.append(f"T{t}: {y['name']} adds {entered_pow[t]:g} mana")
                                break
                    if mv > mana:
                        continue
                    c = cmd if is_cmd else self.card.get(n)
                    e = bcmd if is_cmd else B.get(n, {})
                    if "storm" not in e and e.get("burn", (0,))[0] != "x" and late and not creatures and "extra_turn" not in e:
                        continue                                # nothing to pump or send in again
                    mana -= mv
                    cast[n] += 1
                    cast_t.setdefault(n, t)
                    if e_free := (B.get(n, {}).get("free_cast") if not is_cmd else None):
                        free_left += e_free["per_turn"]
                    if dash_pending.get(n) == mv and not is_cmd:
                        dashed_now.add(n)
                        pending_temp = ("hand", n, len(creatures))
                    if warp_pending.get(n) == mv and not is_cmd:
                        warped_now.add(n)
                        if c.is_type("creature"):
                            pending_temp = ("exile", n, len(creatures))
                        else:
                            warp_perm.append(n)
                            if n in self.p.rocks:               # Coveted Jewel: taps the turn it's warped in
                                mana += int(self.p.rocks[n].get("gain", 1))
                        warp_used.add(n)
                        if self._trace is not None:
                            self._trace.append(f"T{t}: warp {n} ({mv})")
                    dd = self.p.draw.get(n)
                    if dd:
                        if dd.get("per_turn"):
                            draw_rate += int(dd.get("cards", 1))
                        else:
                            drawn += int(dd.get("cards", 1)) - (0 if c.is_type("instant") or c.is_type("sorcery") else 0)
                    if e.get("opp_cast_draw"):
                        draw_rate += opp * 0.5
                    if self._trace is not None:
                        self._trace.append(f"T{t}: cast {n} ({mv})")
                    spells_now += 1
                    dealt += burn
                    st = statics()
                    # cast triggers: drains (Guttersnipe) and tokens (Young Pyromancer) in play
                    for d in engines:
                        if d["when"] in ("etb", "cast") and self._kind_match(c, d["kind"]) and c.mv >= d.get("min_mv", 0):
                            dealt += d["amount"] * opp
                    for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] and not is_cmd else []):
                        for spec in fx(n2).get("tokens", ()):
                            if spec[0] == "cast" and self._spell_ok(c, spec[4].get("spell", "")):
                                make_tokens(spec, n2, st)
                    if n in self._odraw:                        # a wheel / "each player draws": punishers fire
                        for d in engines + by_card.get(n, []):
                            if d["when"] == "opp_draw":
                                dealt += opp * d["amount"] * self._odraw[n]
                    # one-shot effects
                    if "burn" in e and e.get("burn_from_hand") and n in warp_used and warp_pending.get(n) != mv:
                        e = {k_: v_ for k_, v_ in e.items() if k_ != "burn"}   # Myojin: no counter when cast from exile
                    if "burn" in e:
                        amt, who = e["burn"]
                        if amt == "x":
                            amt = mana
                            mana = 0
                        elif amt == "power":
                            amt = max((power_of(y, st)[0] for y in creatures), default=0)
                        if e.get("burn_x"):
                            amt += count(e["burn_x"])
                        dealt += amt * (opp if who == "each" else 1) * (st["dmg_mult"] if who == "one" else 1) * st["burn_mult"]
                        if e.get("gain_burn"):
                            lifegain(amt * (opp if who == "each" else 1), st)
                    if "storm" in e:
                        kind, amt = e["storm"]
                        k = spells_now
                        if kind == "damage":
                            dealt += amt * k * st["dmg_mult"]
                        elif kind == "drain":
                            dealt += amt * k
                        elif kind == "mill":
                            mill(amt * k, False, st)
                        else:
                            make_tokens(("now", amt * k, 1, 1, {}), n, st)
                    for me in e.get("mill", ()):
                        if me["when"] == "now" and "storm" not in e:
                            mill(me["n"], me["each"], st, me.get("x"))
                            break
                    for pe in e.get("poison", ()):
                        if pe["when"] == "now":
                            poison += pe["n"] * (opp if pe["each"] else 1)
                    if e.get("proliferate") == "now" and poison:
                        poison += min(opp, poison)
                    for pu in e.get("pump", ()):
                        if pu["when"] == "now":
                            pump_now += pu["amount"] + (count(pu["each"]) if pu["each"] else 0)
                            ds_now |= pu["double strike"]
                            infect_now |= pu["infect"]
                    if e.get("land_ramp"):
                        landfall(e["land_ramp"], st)
                    if e.get("initiative"):
                        initiative = True
                        venture()
                    if e.get("monarch") and not monarch:
                        monarch = True
                        draw_rate += 1
                    casc = [("cascade", c.mv)] * e.get("cascade", 0) + ([("discover", e["discover"])] if e.get("discover") else [])
                    gc = [x for x in st["grant_cascade"] if x == "*" or x in (c.type_line or "").lower()]
                    if gc and not e.get("cascade"):
                        casc.append(("cascade", c.mv))
                    for kind, x in casc:                         # free spell off the top of the library
                        lib = order[hsz + t + int(drawn):]
                        for n3 in lib:
                            c3 = self.card.get(n3)
                            if n3 in revealed or c3 is None or c3.is_land or n3 == EMPTY:
                                continue
                            if (c3.mv < x) if kind == "cascade" else (c3.mv <= x):
                                revealed.add(n3)
                                queue.append((n3, 0, c3.power if c3.is_type("creature") else 0, 0, "Haste" in c3.keywords, False, 1, False))
                                break
                    if e.get("blink", {}).get("when") == "now":
                        reetb(e["blink"]["all"])
                    if e.get("ritual_opp_hand"):                # Jeska's Will: about five cards in an opponent's hand
                        mana += 5
                    if e.get("impulse"):
                        drawn += e["impulse"]
                    if e.get("impulse_upkeep"):
                        draw_rate += e["impulse_upkeep"]
                    if e.get("cast_copies") and c.is_type("creature"):   # Skitterbeam: the copies are tokens, so warp can't take them
                        for _ in range(int(e["cast_copies"])):
                            new_creature(n, c, c.power, c.toughness, t, haste=True, token=True)
                    if st["exile_cascade"] and n in warp_used and not exile_casc_used[0] and warp_pending.get(n) != mv:
                        exile_casc_used[0] = True
                        e = dict(e, cascade=e.get("cascade", 0) + 1)
                    if e.get("top_to_battlefield"):
                        free_top(lambda c3: not (c3.is_type("instant") or c3.is_type("sorcery")), n=int(e["top_to_battlefield"]["n"]))
                    if "single_pump" in e and creatures:
                        b = best([y for y in creatures if y["turn"] < t or y["haste"] or st["haste"]] or creatures)
                        b["pump"] += e["single_pump"]["amount"]
                        if "double strike" in e["single_pump"]["grants"]:
                            b["ds_now"] = True
                        if "infect" in e["single_pump"]["grants"]:
                            b["infect_now"] = True
                    if e.get("team_double_strike") and c.is_type("instant"):
                        ds_now = True
                    if e.get("extra_combat", ("",))[0] == "now":
                        extra_combats_now += e["extra_combat"][1]
                    if e.get("extra_turn"):
                        extra_turns += e["extra_turn"]
                    for spec in e.get("tokens", ()):
                        if spec[0] == "now":
                            make_tokens(spec, n, st)
                        elif spec[0] == "saga":
                            make_tokens(spec, n, st)
                            if spec[4].get("chapters", 1) > 1:
                                sagas.append([spec, spec[4]["chapters"] - 1])
                    for ce in e.get("counters", ()):
                        if ce["when"] == "now":
                            add_counters(ce, n, st)
                    gain("now", only=n)
                    gain("cast")
                    # prowess and "whenever you cast ... ~ gets +N/+N"
                    for y in creatures:
                        for w, a in fx("__cmd__" if y["cmd"] else y["name"]).get("self_pump", ()) if not y["token"] else ():
                            if w.startswith("cast") and self._spell_ok(c, w[5:].replace("_", " ")):
                                y["pump"] += a
                    # Light-Paws: an Aura cast fetches another one
                    if "aura" in st["gear_tutor"] and "aura" in c.type_line.lower():
                        more = [(n3, x) for n3, x in self._gear_pool if "aura" in x.type_line.lower() and cast[n3] == 0 and x.mv <= c.mv]
                        if more:
                            n3, g2 = max(more, key=lambda nx: B[nx[0]]["gear"]["power"])
                            cast[n3] += 1
                            perms.append(g2)
                            gear_wait.append(B[n3]["gear"])
                    if "cheat" in e and not e["cheat"]["repeat"]:
                        bc = self._cheat_target(e["cheat"]["from"], hand, cast, died, e["cheat"].get("kind"), e["cheat"]["mv"] if isinstance(e["cheat"].get("mv"), int) else None)
                        if bc is not None:
                            cast[self._dn.get(bc.name, bc.name)] += 1
                            perms.append(bc)
                            dealt += etb_value(bc)
                            engines += by_card.get(bc.name, [])
                            x = new_creature(bc.name, bc, bc.power, bc.toughness, t, haste=e["cheat"]["from"] == "hand")
                            x["temp"] = e["cheat"].get("leaves") or ("sac" if re.search(r"end (of turn|step)", (c.oracle or "").lower())
                                                                        and "sacrifice" in (c.oracle or "").lower() else None)
                            for spec in B.get(bc.name, {}).get("tokens", ()):
                                if spec[0] == "now":
                                    make_tokens(spec, bc.name, st)
                    if "gear" in e and (e["gear"]["power"] or e["gear"]["grants"]):
                        if not c.is_type("creature"):
                            perms.append(c)
                            gear_wait.append(e["gear"])
                            mana = equip_all(mana)
                            continue
                    if n in self._clones and not e.get("hasty_copy"):   # enters as a copy of the best drain creature
                        tgt = max((x for x in perms + tokens if x.is_type("creature")), key=etb_value, default=None)
                        if tgt is not None and etb_value(tgt) > 0:
                            perms.append(tgt)
                            dealt += etb_value(tgt)
                            new_creature(tgt.name, tgt, tgt.power, tgt.toughness, t)
                            continue
                        bigc = max((y for y in creatures if not y["token"]), key=lambda y: y["p"], default=None)
                        if bigc is not None:
                            perms.append(c)
                            x = new_creature(bigc["name"], None, bigc["p"], bigc["tg"], t)
                            continue
                    if not is_cmd and self._etb.get(n):
                        perms.append(c)
                        dealt += etb_value(c)
                        engines += by_card.get(n, [])
                        if c.is_type("creature"):
                            new_creature(n, c, pw, c.toughness, t, haste=haste)
                        continue
                    engines += by_card.get(n, [])
                    if not (c.is_type("instant") or c.is_type("sorcery")):
                        if not is_cmd:
                            perms.append(c)
                    if c.is_type("creature"):
                        new_creature(n, c, pw if not is_cmd else (cmd.power or 0), c.toughness, t, haste=haste, is_cmd=is_cmd,
                                     types=c.type_line.lower())
                    elif e.get("crew") is not None and c.power:
                        y = new_creature(n, c, c.power, c.toughness, t, types=c.type_line.lower())
                        y["crew"] = e["crew"]
                mark_temp()
                mana = equip_all(mana)
                # ------------------------------------------------ Sneak Attack and Elvish Piper: once a turn
                for x in list(perms):
                    ch = fx(x.name).get("cheat")
                    if ch and ch["repeat"] and mana >= 1 and (not x.is_type("creature") or cast_t.get(x.name, t) < t):
                        lim = ch.get("mv")
                        if lim == "counters":                  # Aether Vial: one counter a turn since it came in
                            lim = t - cast_t.get(x.name, t)
                        elif lim == "lt_attacker":             # Arni Metalbrow: cheaper than the attacking creature
                            lim = max((self.card[y["name"]].mv for y in creatures if not y["token"] and self.card.get(y["name"])), default=0) - 1
                        bc = self._cheat_target("hand", hand, cast, died, ch.get("kind"), lim)
                        if bc is not None:
                            mana -= 1
                            cast[self._dn.get(bc.name, bc.name)] += 1
                            perms.append(bc)
                            dealt += etb_value(bc)
                            y = new_creature(bc.name, bc, bc.power, bc.toughness, t, haste=True)
                            y["temp"] = ch.get("leaves") or ("sac" if "sacrifice" in (x.oracle or "").lower()
                                                             and "end step" in (x.oracle or "").lower() else None)
                # ------------------------------------------------ hasty token copies (Kiki-Jiki, Orthion, Flameshadow Conjuring)
                for x in list(perms) + ([cmd] if cast["__cmd__"] else []):
                    hc = fx("__cmd__" if (x is cmd and cast["__cmd__"]) else x.name).get("hasty_copy")
                    if not hc:
                        continue
                    if hc["when"] == "activated":
                        pool_ = [y for y in creatures if not y["token"] and y["name"] != x.name and self.card.get(y["name"]) is not None
                                 and not (hc["nonlegendary"] and "legendary" in y["types"])]
                        uses = 1
                    else:
                        pool_ = [y for y in creatures if not y["token"] and y["turn"] == t and self.card.get(y["name"]) is not None
                                 and not (hc["nonlegendary"] and "legendary" in y["types"])]
                        uses = len(pool_)
                    pool_.sort(key=lambda y: -(etb_value(self.card[y["name"]]) * 2 + y["p"]))
                    for y in pool_[:uses]:
                        if mana < hc["cost"]:
                            break
                        mana -= hc["cost"]
                        cy = self.card[y["name"]]
                        for _ in range(hc["n"]):
                            dealt += etb_value(cy)
                            z = new_creature(cy.name, cy, cy.power, cy.toughness, t, haste=True, token=True)
                            z["temp_token"] = True
                        if self._trace is not None:
                            self._trace.append(f"T{t}: {x.name} copies {cy.name}")
                # ------------------------------------------------ copy engine sacrifices (Uugguu)
                if engine_on() and outlet_on():
                    for e2 in engine_on():
                        for x in [x for x in perms if self._etb.get(x.name) and type_ok(x, e2)]:
                            perms.remove(x)
                            for _ in range(e2.copies):
                                tokens.append(x)
                            dealt += e2.copies * etb_value(x)
                            on_death()
                # ------------------------------------------------ combat
                st = statics()
                for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                    for spec in fx(n2).get("tokens", ()):
                        if spec[0] == "combat":
                            make_tokens(spec, n2, st)
                    for ce in fx(n2).get("counters", ()):
                        if ce["when"] == "combat":
                            add_counters(ce, n2, st)
                    for pu in fx(n2).get("pump", ()):
                        if pu["when"] in ("combat", "activated"):
                            pump_now += pu["amount"] + (count(pu["each"]) if pu["each"] else 0)
                n_comb = 1 + st["combats"] + extra_combats_now
                # infinite combats: a copier that works every combat (Calamity saddled by it, or Kiki-Jiki at instant
                # speed) plus a nonlegendary creature whose combat damage untaps everything and adds a combat (Port Razer)
                loop_src = [y for y in creatures if not y["token"] and fx("__cmd__" if y["cmd"] else y["name"]).get("hasty_copy")
                            and (fx("__cmd__" if y["cmd"] else y["name"]).get("saddle_copy") or fx("__cmd__" if y["cmd"] else y["name"])["hasty_copy"].get("instant"))
                            and (y["turn"] < t or y["haste"] or st["haste"])]
                loop_tgt = [y for y in creatures if not y["token"] and "legendary" not in y["types"] and fx(y["name"]).get("combat_untap_all")]
                if loop_src and loop_tgt and not alt_hit:
                    dealt += life * opp * 2
                    if self._trace is not None:
                        self._trace.append(f"T{t}: {loop_src[0]['name']} + {loop_tgt[0]['name']}: infinite combats")
                power = 0.0
                for ci in range(n_comb):
                    attack = [y for y in creatures if y["turn"] < t or y["haste"] or st["haste"] or y.get("attacking")]
                    if not attack:
                        break
                    # attack triggers: tokens that enter attacking, counters, per-attacker drains
                    for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                        e = fx(n2)
                        on_board = any(y["name"] == n2 or (n2 == "__cmd__" and y["cmd"]) for y in attack)
                        for spec in e.get("tokens", ()):
                            if spec[0] == "attack" and (on_board or not self.card.get(n2, cmd).is_type("creature")):
                                make_tokens(spec, n2, st, attacking=True)
                        for ce in e.get("counters", ()):
                            if ce["when"] == "attack" and (on_board or not self.card.get(n2, cmd).is_type("creature")):
                                add_counters(ce, n2, st)
                        for nm, w, a in st["self_pump"]:
                            if w == "attack" and nm == n2 and on_board:
                                for y in attack:
                                    if y["name"] == n2 or (n2 == "__cmd__" and y["cmd"]):
                                        y["pump"] += a
                    for y in list(attack):                       # Etali: free spells off the top when it attacks
                        fy = fx("__cmd__" if y["cmd"] else y["name"])
                        for _ in range(fy.get("attack_free_cast", 0)):
                            free_top(lambda c3: True)
                        if fy.get("attack_burn"):
                            dealt += fy["attack_burn"] * st["dmg_mult"]
                        tr = fy.get("treasure")
                        if tr and tr["when"] == "attack":
                            treasures += tr["n"]
                    for n2 in [z.name for z in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                        tr = fx(n2).get("treasure")
                        if tr and tr["when"] == "attack_any" and attack:
                            treasures += tr["n"]
                    for src, ad in st["attack_drain"]:
                        k = len(attack) if ad["per"] == "attacker" else 1
                        dealt += ad["amount"] * k * (opp if ad["each"] else 1)
                    attack = [y for y in creatures if y["turn"] < t or y["haste"] or st["haste"] or y.get("attacking")]
                    # vehicles: crewed by summoning-sick creatures first, then the weakest attackers
                    for v_ in [y for y in attack if y.get("crew") is not None]:
                        need = v_["crew"]
                        crew = sorted((y for y in creatures if y.get("crew") is None and y not in attack), key=lambda y: y["p"]) + \
                            sorted((y for y in attack if y.get("crew") is None), key=lambda y: y["p"])
                        got, used = 0.0, []
                        for y in crew:
                            if got >= need:
                                break
                            got += max(0.0, power_of(y, st)[0])
                            used.append(y)
                        if got < need or power_of(v_, st)[0] <= sum(power_of(y, st)[0] for y in used if y in attack):
                            attack.remove(v_)
                        else:
                            attack = [y for y in attack if y not in used]
                    if ci == 0 and st["tapgroup"]:
                        for tg_ in st["tapgroup"]:
                            ready_ = [y for y in creatures if (y["turn"] < t or y["haste"]) and tg_["kind"] in y["types"]]
                            if len(ready_) >= tg_["group"]:
                                dealt += tg_["n"] * (opp if tg_["each"] else 1)
                                attack = [y for y in attack if y not in ready_[: tg_["group"]]]
                    if ci == 0 and st["mill_tap"]:
                        home = [y for y in attack if (y["tg"] + y["ctr"]) * life / opp_lib() > power_of(y, st)[0]]
                        for y in home:
                            mill(y["tg"] + y["ctr"], False, st)
                        attack = [y for y in attack if y not in home]
                    pw_total = 0.0
                    hitters = []
                    ds_pick = best(attack) if (st["ds_one"] and attack) else None
                    for y in attack:
                        p, inf, ds = power_of(y, st, pump_now, ds_now or y.get("ds_now", False) or y is ds_pick)
                        if st["exalted"] and len(attack) == 1:
                            p += st["exalted"]
                        hits = 2 if ds else 1
                        y["_n"] = 1
                        if opp > 1 and (y["myriad"] or any((not g["nonlegendary"] or "legendary" not in y["types"]) and
                                                           all(w in y["types"] for w in g["kind"].split()) for g in st["myriad"])):
                            hits *= opp                     # myriad: a copy attacks each other opponent
                            y["_n"] = opp                   # the copies have its "deals combat damage" triggers too
                        dmg = (p * st["dmg_mult"] + (st["dmg_plus"] if p > 0 else 0)) * hits
                        pw_total += p
                        if inf or infect_now or y.get("infect_now"):
                            poison += p * hits
                        elif st["dmg_to_mill"]:
                            mill(dmg, True, st)
                        else:
                            dealt += dmg
                            if y["cmd"] and self.has_commander:
                                cmd_dmg += dmg / y["_n"]    # myriad copies aren't the commander
                            if self._phage and y["cmd"] and dmg > 0:
                                dealt += life       # Phage: that player loses the game
                        if y["toxic"] and p > 0:
                            poison += y["toxic"] * hits
                        if (y["lifelink"] or st.get("lifelink")) and p > 0:
                            lifegain(dmg, st)
                        if p > 0 and not (inf or infect_now or y.get("infect_now")):
                            hitters.append(y)
                        for n2 in ([y["name"]] if not y["token"] else []) + (["__cmd__"] if y["cmd"] else []):
                            for me in fx(n2).get("mill", ()):
                                if me["when"] == "hit" and p > 0:
                                    mill(me["n"], me["each"], st)
                            for pe in fx(n2).get("poison", ()):
                                if pe["when"] == "hit" and p > 0:
                                    poison += pe["n"]
                            if fx(n2).get("proliferate") == "hit" and p > 0:
                                poison += min(opp, poison)
                    for n2 in [z.name for z in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                        e2 = fx(n2)
                        for ce in e2.get("counters", ()):
                            if ce["when"] == "hit" and hitters:
                                if ce["on"] == "each":
                                    for z in hitters:
                                        z["ctr"] += ce["n"]
                                elif any(z["name"] == n2 or (n2 == "__cmd__" and z["cmd"]) for z in hitters):
                                    add_counters(ce, n2, st)
                        ht = e2.get("hit_tokens")
                        if ht and any(z["name"] == n2 or (n2 == "__cmd__" and z["cmd"]) for z in hitters):
                            make_tokens(("now", ht[0], ht[1], ht[2], {}), n2, st)
                    for src_, bl in st["blink"]:
                        if bl["when"] == "hit" and any(z["name"] == src_ or (src_ == "__cmd__" and z["cmd"]) for z in hitters):
                            reetb(bl["all"])
                    for z in hitters:                            # treasure when it connects (Ragavan, Ancient Copper Dragon, Titanic)
                        tr = fx("__cmd__" if z["cmd"] else z["name"]).get("treasure")
                        if tr and tr["when"] == "hit":
                            treasures += (power_of(z, st)[0] if tr["n"] == "damage" else tr["n"]) * z.get("_n", 1)
                            if tr.get("sacrifice") and z in creatures:
                                creatures.remove(z)
                    for n2 in [z.name for z in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                        tr = fx(n2).get("treasure")
                        if tr and tr["when"] == "hit_any":
                            treasures += tr["n"] * sum(z.get("_n", 1) for z in hitters)
                    for n2 in [z.name for z in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                        for hd in fx(n2).get("hit_drain", ()):
                            who = [z for z in hitters if (hd["who"] == "any" or (hd["who"] == "self" and (z["name"] == n2 or (n2 == "__cmd__" and z["cmd"])))
                                                         or (hd["who"] == "ninja" and "ninja" in z["types"]))]
                            amt = self._avg_mv if hd["amount"] == "mv" else hd["amount"]
                            dealt += sum(z.get("_n", 1) for z in who) * amt * (opp if hd["each"] else 1)
                    # "whenever ... deal combat damage to a player, create that many" (Lathril), Ninjas, Curiosity
                    for n2 in [z.name for z in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                        for spec in fx(n2).get("tokens", ()):
                            if spec[0] == "hit" and hitters:
                                o2 = (self.card.get(n2) or cmd).oracle.lower()
                                kinds = re.search(r"whenever one or more ([a-z]+) you control deal combat damage", o2)
                                if kinds:
                                    from .battle import singular
                                    k = sum(z.get("_n", 1) for z in hitters if singular(kinds.group(1)) in z["types"] or kinds.group(1).startswith("creature"))
                                    make_tokens((spec[0], k if spec[1] in (-1, X_GUESS) else spec[1], *spec[2:]), n2, st)
                                elif any(z["name"] == n2 or (n2 == "__cmd__" and z["cmd"]) for z in hitters) or "a creature you control" in o2:
                                    make_tokens(spec, n2, st)
                    power = max(power, pw_total)
                    for y in creatures:
                        y["attacking"] = False
                # ------------------------------------------------ after combat: pingers, activated abilities
                for y in creatures:
                    y["pump"] = 0.0
                    y.pop("ds_now", None)
                    y.pop("infect_now", None)
                for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                    e = fx(n2)
                    ready = any(y["name"] == n2 and y["turn"] < t for y in creatures) or (
                        n2 != "__cmd__" and not self.card.get(n2, cmd).is_type("creature"))
                    if e.get("pinger") and ready:
                        dealt += e["pinger"] * st["dmg_mult"] * st["burn_mult"]
                    for spec in e.get("tokens", ()):
                        if spec[0] == "activated" and ready:
                            make_tokens(spec, n2, st)
                    for me in e.get("mill", ()):
                        if me["when"] == "activated" and ready:
                            mill(me["n"], me["each"], st, me.get("x"))
                        elif me["when"] == "tapgroup":
                            k = sum(1 for y in creatures if y["name"] == n2 and y["turn"] < t)
                            mill(me["n"] * (k // max(1, me.get("group", 4))), me["each"], st)
                    for ce in e.get("counters", ()):
                        if ce["when"] == "activated" and ready:
                            add_counters(ce, n2, st)
                # ------------------------------------------------ after combat: Neheb's mana (spent in the second main phase)
                dealt += nonlocal_burn[0]
                nonlocal_burn[0] = 0.0
                if st["post_mana"]:
                    carry_mana += max(0.0, dealt - dealt_at_start)
                # ------------------------------------------------ end step
                for d in engines:
                    if d["when"] == "end":
                        dealt += opp * (d["amount"] or count(d.get("count") or "permanent"))
                gain("end")
                for x in list(perms) + ([cmd] if cast["__cmd__"] else []):     # Chimil: discover at end step
                    ed = fx("__cmd__" if (x is cmd and cast["__cmd__"]) else x.name).get("end_discover")
                    if ed:
                        free_top(lambda c3, ed=ed: c3.mv <= ed, until=True)
                for y in list(creatures):                       # Riders of the Mark: back to hand, leaves Humans behind
                    if not y["token"] and fx(y["name"]).get("end_bounce_tokens") and (y["turn"] < t or y["haste"] or st["haste"]):
                        make_tokens(("now", max(1, int(y["tg"])), 1, 1, {}), y["name"], st)
                        y["temp"], y["src"] = "hand", y["name"]
                # creatures that leave at end step (warp, dash, Sneak Attack, Ilharg). A blink first makes them
                # new objects, so the trigger loses them and they stay (Conjurer's Closet, Ephemerate, Worldgorger)
                temps = []
                for y in creatures:
                    if y["token"]:
                        continue
                    k = y.get("temp") or ("sac" if y["sneak"] else None)
                    if k:
                        temps.append((y, k))
                        if self._trace is not None:
                            self._trace.append(f"T{t}: leaving at end step: {y['name']} ({k})")
                closets = [bl for _, bl in st["blink"] if bl["when"] == "end"]
                saves = min(len(closets), len(temps))
                # end the turn with the triggers on the stack (Sundial, Obeka, Time Stop): they never resolve,
                # so warped/sneaked creatures and hasty token copies stay
                temp_toks = [y for y in creatures if y.get("temp_token")]
                if temps or temp_toks or warp_perm:
                    ender = None
                    for n_e, et in st["end_turn"]:
                        if n_e == "__cmd__":                    # Obeka: a tap ability, so not the turn it arrives (without haste)
                            src_ok = any(z["cmd"] and (z["turn"] < t or z["haste"]) for z in creatures)
                        else:
                            src_ok = not self.card.get(n_e) or not self.card[n_e].is_type("creature") or \
                                any(z["name"] == n_e and (z["turn"] < t or z["haste"] or st["haste"]) for z in creatures)
                        if src_ok and et["cost"] <= mana:
                            ender = (n_e, et["cost"])
                            break
                    if ender is None:
                        for h in list(dict.fromkeys(hand)):
                            et = B.get(h, {}).get("end_turn")
                            if et and et.get("spell") and cast[h] < hand.count(h) and et["cost"] <= mana:
                                cast[h] += 1
                                ender = (h, et["cost"])
                                break
                    if ender is not None:
                        mana -= ender[1]
                        for y in temp_toks:
                            y.pop("temp_token", None)
                        warp_perm.clear()
                        for y, k in temps:
                            y["sneak"] = False
                            y.pop("temp", None)
                        if self._trace is not None:
                            self._trace.append(f"T{t}: {cmd.name if ender[0] == '__cmd__' else ender[0]} ends the turn: {', '.join(y['name'] for y, _ in temps + [(z, 0) for z in temp_toks])} stay")
                        temps = []
                for wn in warp_perm:                            # warped artifacts go to exile (castable again later)
                    for x in [x for x in perms if x.name == wn][:1]:
                        perms.remove(x)
                        cast[wn] -= 1
                        if self._trace is not None:
                            self._trace.append(f"T{t}: leaving at end step: {wn} (exile)")
                warp_perm.clear()
                if len(temps) > saves:
                    for h in list(dict.fromkeys(hand)):
                        ch_, bl_ = self.card.get(h), B.get(h, {}).get("blink")
                        if ch_ is None or not bl_ or bl_["when"] != "now" or cast[h] >= hand.count(h) or ch_.mv > mana:
                            continue
                        if not (ch_.is_type("instant") or "Flash" in (ch_.keywords or ())):
                            continue
                        mana -= ch_.mv
                        cast[h] += 1
                        saves += bl_.get("n", 1)
                        if self._trace is not None:
                            self._trace.append(f"T{t}: {h} blinks a creature before it leaves")
                        if saves >= len(temps):
                            break
                gorge = [yk for yk in temps if fx(yk[0]["name"]).get("mass_blink")]
                if gorge:                                       # it leaves, everything it exiled comes back as new objects
                    saves = len(temps)
                temps.sort(key=lambda yk: (bool(fx(yk[0]["name"]).get("mass_blink")),
                                           -(yk[0]["p"] + 2 * etb_value(self.card[yk[0]["name"]]) if self.card.get(yk[0]["name"]) else yk[0]["p"])))
                kept = [yk for yk in temps if not fx(yk[0]["name"]).get("mass_blink")][:saves]
                kept_ids = {id(yk[0]) for yk in kept}
                for y, k in kept:
                    y["sneak"] = False
                    y.pop("temp", None)
                    if self.card.get(y["name"]) is not None:
                        dealt += etb_value(self.card[y["name"]])   # it entered again
                    if self._trace is not None:
                        self._trace.append(f"T{t}: blinked {y['name']}, so it stays")
                if gorge:
                    reetb(True)
                for _ in closets[min(len(closets), len(kept)):]:
                    reetb(False)
                for y, k in temps:
                    if id(y) in kept_ids:
                        continue
                    creatures.remove(y)
                    src_ = y.get("src", y["name"])
                    for x in [x for x in perms if x.name == src_][:1]:
                        perms.remove(x)
                    if k == "sac":
                        on_death()
                    elif cast[src_] > 0:
                        cast[src_] -= 1                          # back in hand / castable from exile
                for y in [y for y in creatures if y.get("temp_token")]:
                    creatures.remove(y)
                for n2 in [y.name for y in perms] + (["__cmd__"] if cast["__cmd__"] else []):
                    e = fx(n2)
                    for spec in e.get("tokens", ()):
                        if spec[0] == "end":
                            make_tokens(spec, n2, st)
                    for ce in e.get("counters", ()):
                        if ce["when"] == "end":
                            add_counters(ce, n2, st)
                    for me in e.get("mill", ()):
                        if me["when"] == "end":
                            mill(me["n"], me["each"], st, me.get("x"))
                if "end" in st["prolif"]:
                    k = st["prolif"].count("end")
                    if poison:
                        poison += min(opp, poison) * k
                    for y in creatures:
                        if y["ctr"]:
                            y["ctr"] += k

                if extra_turns and turns_here < 4:
                    turns_here += 1
                    extra_turns -= 1
                    for y in creatures:
                        y["turn"] = min(y["turn"], t - 1)          # summoning sickness wears off
                    pump_now = 0.0
            st = statics()
            if st["double_loss"]:
                dealt += dealt - dealt_at_start                 # Wound Reflection, Archfiend of Despair
            if st["mill_on_loss"]:
                mill((dealt - dealt_at_start) / opp, True, st)   # Mindcrank: each opponent mills what they lost
            # aristocrats: sacrificing everything now, if that would finish the job (not done unless lethal)
            burst = 0.0
            if (st["death"] or st["fling"]) and outlet_on():
                k = len(creatures)
                burst = k * (sum(a * (opp if each else 1) for a, each in st["death"]) * st["death_mult"] + st["fling"])
            if self._trace is not None:
                self._trace.append(f"   hand left: {[n for n in hand if not self.is_land.get(n) and cast[n] < hand.count(n)]}")
                self._trace.append(f"T{t}: mana {pool[-1]}, {len(creatures)} creatures, power {power:.0f}, dealt {dealt:.0f}, "
                                   f"poison {poison:.0f}, milled {milled:.0f}, gained {gained:.0f}, burst {burst:.0f}")
            dealt += nonlocal_burn[0]
            nonlocal_burn[0] = 0.0
            # pay with lands and rocks first, then Treasures; unspent land mana can be used at instant speed later
            spent = max(0.0, base_mana + treasures_at_start * tval_at_start - mana)
            from_base = min(base_mana, spent)
            if spent > from_base and tval_at_start:
                treasures = max(0.0, treasures - math.ceil((spent - from_base) / tval_at_start - 1e-9))
            if statics()["flash_all"]:
                carry_mana += max(0.0, min(base_mana, pool[-1]) - from_base)
            out["dealt"].append(dealt + burst)
            out["power"].append(power)
            out["cmd"].append(cmd_dmg)
            out["poison"].append(poison)
            out["milled"].append(milled)
            prog = progress() + burst / life
            out["progress"].append(prog)
            parts = {"commander damage": cmd_dmg / 21 if self.has_commander else 0, "poison": poison / 10,
                     "mill": milled / opp_lib(), "damage and drain": (dealt + burst - cmd_dmg) / life}
            out["why"].append(max(parts, key=parts.get))
            out["alt"].append(alt_hit)
        return out

    def _spell_ok(self, c, kind: str) -> bool:
        if not kind:
            return True
        if "noncreature" in kind:
            return not c.is_type("creature")
        if "instant or sorcery" in kind:
            return c.is_type("instant") or c.is_type("sorcery")
        for k in ("creature", "artifact", "enchantment", "instant", "sorcery"):
            if k in kind:
                return c.is_type(k)
        return True

    def _cheat_target(self, where: str, hand, cast, died, kind: str | None = None, max_mv: float | None = None):
        """The best creature a cheat effect could put onto the battlefield right now (kind: a creature type or
        card type it's limited to; max_mv: the highest mana value it can put in)."""
        if where == "hand":
            pool = [self.card[n] for n in set(hand) if self.card.get(n) is not None and self.card[n].is_type("creature")
                    and cast[n] < hand.count(n) and n != "__cmd__"
                    and _kind_ok(self.card[n], kind)
                    and (max_mv is None or self.card[n].mv <= max_mv)]
        elif where == "graveyard":
            if any(n in self._gy_tutors and cast[n] for n in hand) or any(n in self._gy_tutors for n in hand):
                pool = [c for c in self._big if cast[self._dn.get(c.name, c.name)] == 0]          # Entomb, Buried Alive
            elif any(n in self._discard for n in hand) or died:
                pool = [self.card[n] for n in set(hand) if self.card.get(n) is not None and self.card[n].is_type("creature")
                        and cast[n] == 0]
            else:
                return None
        else:
            pool = [c for c in self._big if cast[self._dn.get(c.name, c.name)] == 0 and self._dn.get(c.name, c.name) not in hand
                    and _kind_ok(c, kind) and (max_mv is None or c.mv <= max_mv)]
        if not pool:
            return None
        return max(pool, key=lambda c: (c.power or 0) + 3 * bool(self._battle.get(c.name)) + 5 * bool(self._etb.get(c.name)))

    def _threshold_hit(self, dmg: dict, T: int) -> str | None:
        from .winstates import default_amount
        if dmg["alt"][T - 1]:
            return f"{dmg['alt'][T - 1]} (alternate win)"
        for th in self.p.thresholds:
            if th.kind == "damage" and th.amount is None:          # every way of taking players out, combined
                if dmg["progress"][T - 1] >= (self.p.opponents or 1) - 1e-9:
                    return {"damage and drain": th.name}.get(dmg["why"][T - 1], f"{dmg['why'][T - 1]} to lethal")
                continue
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
            res.outcomes.append(t or 0)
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
            res.outcomes.append(t or 0)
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
        outs = pool.imap(_worker_run, jobs)             # in order: outcomes line up game by game
    for a, b in outs:
        ra.merge(a)
        if rb is not None and b is not None:
            rb.merge(b)
    if workers > 1:
        pool.close()
        pool.join()
    return ra, rb
