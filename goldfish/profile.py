"""Deck profiles: the win lines ("kits"), tutors, enablers and mana pieces the simulator knows about.

Profiles are TOML files. See profiles/uugguu.toml for a fully worked example and the README for
the format.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field

from .cards import Card, norm


@dataclass
class Tutor:
    name: str
    cost: int
    finds: str = "any"
    timing: str = "now"        # now | next_turn (card arrives next turn) | instant_top (same turn from T2)

    def matches(self, card: Card | None) -> bool:
        return finds_match(self.finds, card)


@dataclass
class Kit:
    name: str
    slots: list[dict[str, int]]
    extra: int = 0                       # extra mana needed on the combo turn
    commander: bool = True               # needs the commander on the battlefield
    enabler: bool = False                # needs a type-changing enabler (e.g. Leyline)
    setup: set[str] = field(default_factory=set)  # pieces that can be cast on earlier turns
    produces: set[str] = field(default_factory=set)  # infinite resources it makes: mana, creatures, life, ...
    engine: bool = False                 # makes something infinite but doesn't win by itself
    payoff_slot: int | None = None       # index of the slot that's only there to turn the engine into a win
    earlier: set[str] = field(default_factory=set)  # must be cast on an EARLIER turn (e.g. needs to tap)


@dataclass
class DigEngine:
    """A self-mill engine (Tayam, Hermit Druid, ...): pay `cost` to mill `mill` cards (or until a basic
    land), optionally returning one permanent matching `returns` to the battlefield per activation."""
    name: str
    card: str = ""
    commander: bool = False
    cost: int = 3
    mill: int = 3
    returns: str = ""                  # tutor-style filter, e.g. "permanent mv<=3"; blank = none
    counters: int = 0                  # counters removed per activation (Tayam: 3)
    counter_per_creature: int = 0      # counters each creature brings when it enters (Tayam: 1)
    start_counters: int = 0
    per_turn: int = 0                  # max activations per turn (0 = as mana allows, up to 20)
    until_basic: bool = False          # Hermit Druid: mill until a basic land
    taps: bool = False                 # the ability uses {T}: the engine must have been out since last turn


@dataclass
class Threshold:
    """A non-combo win: enough combat damage, power on board, or commander damage."""
    name: str
    kind: str = "damage"                 # damage | power | commander_damage
    amount: int | None = None            # default: life x opponents (damage/power), 21 (commander)


@dataclass
class AltWin:
    """An alternate win card (Helix Pinnacle, Felidar Sovereign...) and the infinite resource it needs."""
    card: str
    needs: str                           # mana | life | creatures | death | draw | treasures | artifacts | storm | etb
    upkeep: bool = False                 # wins at your next upkeep rather than immediately


@dataclass
class Profile:
    name: str = ""
    commander: str | None = None
    max_turn: int = 5
    keep_if_any: set[str] = field(default_factory=set)
    min_lands: int = 2
    max_lands: int = 4
    keep_score: int = 3        # 1 = right land count, 2 = a key card, 3 = both
    mulligans: int = 3         # 0 = keep any 7; 3 = free 7, then 6, then 5
    bottom_first: list[str] = field(default_factory=list)
    rocks: dict[str, dict] = field(default_factory=dict)
    oneshot: dict[str, dict] = field(default_factory=dict)
    commander_mox: dict[str, int] = field(default_factory=dict)
    land_mox: dict[str, int] = field(default_factory=dict)
    draw: dict[str, dict] = field(default_factory=dict)
    tutors: list[Tutor] = field(default_factory=list)
    enablers: dict[str, int] = field(default_factory=dict)
    free_enablers: set[str] = field(default_factory=set)
    kits: list[Kit] = field(default_factory=list)
    wins: list[dict] = field(default_factory=list)   # user-defined winning board states
    life: int | None = None              # None = from the format
    opponents: int | None = None
    format: str | None = None
    thresholds: list[Threshold] = field(default_factory=list)
    altwins: list[AltWin] = field(default_factory=list)
    damage_cards: dict[str, int] = field(default_factory=dict)   # card -> damage/drain to EACH opponent when cast
    digs: list[DigEngine] = field(default_factory=list)

    def known_cards(self) -> set[str]:
        s = set(self.rocks) | set(self.oneshot) | set(self.commander_mox) | set(self.land_mox)
        s |= set(self.draw) | {t.name for t in self.tutors} | set(self.enablers) | self.free_enablers
        for k in self.kits:
            for slot in k.slots:
                s |= set(slot)
        for w in self.wins:
            for e in w.get("cards", []):
                s |= {a.strip() for a in e.split("|")}
        s |= {a.card for a in self.altwins} | set(self.damage_cards)
        s |= {d.card for d in self.digs if d.card}
        return {x[:-3] if x.endswith("@gy") else x for x in s}

    def combo_pieces(self) -> set[str]:
        s = set()
        for k in self.kits:
            for slot in k.slots:
                s |= {x[:-3] if x.endswith("@gy") else x for x in slot}
        return s


def load_profile(path: str) -> Profile:
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    groups = raw.get("groups", {})

    def resolve(slot):
        if isinstance(slot, str):
            if not slot.startswith("@") or slot[1:] not in groups:
                raise ValueError(f"Unknown group {slot!r} in profile {path}")
            return dict(groups[slot[1:]])
        return dict(slot)

    mull = raw.get("mulligan", {})
    mana = raw.get("mana", {})
    p = Profile(
        name=raw.get("name", path),
        commander=raw.get("commander"),
        max_turn=int(raw.get("max_turn", 5)),
        keep_if_any=set(mull.get("keep_if_any", [])),
        min_lands=int(mull.get("min_lands", 2)),
        max_lands=int(mull.get("max_lands", 4)),
        keep_score=int(mull.get("keep_score", 3)),
        mulligans=int(mull.get("mulligans", 3)),
        bottom_first=list(mull.get("bottom_first", [])),
        rocks=dict(mana.get("rocks", {})),
        oneshot=dict(mana.get("oneshot", {})),
        commander_mox=dict(mana.get("commander_mox", {})),
        land_mox=dict(mana.get("land_mox", {})),
        draw=dict(raw.get("draw", {})),
        tutors=[Tutor(**t) for t in raw.get("tutor", [])],
        enablers=dict(raw.get("enablers", {}).get("cast", {})),
        free_enablers=set(raw.get("enablers", {}).get("free_in_opening_hand", [])),
    )
    p.wins = list(raw.get("win", []))
    ws = raw.get("win_states", {})
    p.life = int(ws["life"]) if "life" in ws else None
    p.opponents = int(ws["opponents"]) if "opponents" in ws else None
    p.format = raw.get("format")
    p.thresholds = [Threshold(**t) for t in raw.get("threshold", [])]
    p.altwins = [AltWin(**a) for a in raw.get("altwin", [])]
    p.damage_cards = {k: int(v) for k, v in raw.get("damage_cards", {}).items()}
    p.digs = [DigEngine(**d) for d in raw.get("dig", [])]
    for k in raw.get("kit", []):
        p.kits.append(Kit(
            name=k["name"],
            slots=[resolve(s) for s in k["slots"]],
            extra=int(k.get("extra", 0)),
            commander=bool(k.get("commander", True)),
            enabler=bool(k.get("enabler", False)),
            setup=set(k.get("setup", [])),
            produces=set(k.get("produces", [])),
            engine=bool(k.get("engine", False)),
            payoff_slot=k.get("payoff_slot"),
            earlier=set(k.get("earlier", [])),
        ))
    return p


# --- tutor target predicates ---------------------------------------------
# A predicate is clauses separated by "|"; each clause is space-separated terms that must all match.
# Terms: any, a card type (creature, instant, ...), a colour word (green, blue, ...), multicolored,
# legendary, mv<=N / mv=N / mv>=N, nonland.
COLOR_WORDS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}


def finds_match(pred: str, card: Card | None) -> bool:
    if card is None:
        return False
    for clause in pred.lower().split("|"):
        if all(_term(t, card) for t in clause.split()):
            return True
    return False


def _term(t: str, c: Card) -> bool:
    if t == "any":
        return True
    if t == "nonland":
        return not c.is_land
    if t == "permanent":
        return not (c.is_type("instant") or c.is_type("sorcery"))
    if t == "multicolored":
        return len(c.colors) >= 2
    if t == "legendary":
        return "legendary" in c.type_line.lower()
    if t in COLOR_WORDS:
        return COLOR_WORDS[t] in c.colors
    m = re.fullmatch(r"mv(<=|>=|=|<|>)(\d+)", t)
    if m:
        op, n = m.group(1), int(m.group(2))
        return {"<=": c.mv <= n, ">=": c.mv >= n, "=": c.mv == n, "<": c.mv < n, ">": c.mv > n}[op]
    return c.is_type(t)


# --- automatic roles for cards the profile doesn't mention -----------------------------------
def auto_fill(p: Profile, names, db, identity: str) -> list[str]:
    """Give unknown cards a simple role so the simulator can value them: mana rocks/dorks, tutors
    that find any card, and cheap card draw. Returns the names it added. Conservative on purpose:
    anything unusual should go in the profile by hand."""
    known = p.known_cards()
    added = []
    for n in sorted(set(names)):
        if n in known:
            continue
        c = db.get(n)
        if c is None or c.is_land:
            continue
        o = re.sub(r"\([^)]*\)", "", c.oracle.lower().replace("\n", " "))   # drop reminder text
        o = re.sub(r"(cycling|channel|forecast)[^.]*\.", "", o)               # abilities from hand
        perm = not (c.is_type("instant") or c.is_type("sorcery"))
        if perm and c.produced and c.mv <= 3 and re.search(r"\{t\}: add ", o) and "sacrifice" not in o.split("{t}: add")[0][-40:]:
            gain = 2 if "{c}{c}" in o else 1
            cols = "".join(x for x in c.produced if x in identity)
            p.rocks[n] = {"cost": int(c.mv), "gain": gain,
                          "colors": "*" if set(identity) <= set(cols) else (cols or "C")}
            added.append(f"{n} (mana)")
        elif not perm and c.mv <= 3 and re.search(r"search your library for (a|an) card", o):
            timing = "now"
            if "on top" in o:
                timing = "instant_top" if c.is_type("instant") else "next_turn"
            p.tutors.append(Tutor(n, int(c.mv), "any", timing))
            added.append(f"{n} (tutor)")
        elif not perm and c.mv <= 2 and re.search(r"draw (two|three) cards|draw a card", o):
            cards = 3 if "draw three" in o else 2
            p.draw[n] = {"cost": int(c.mv), "cards": cards}
            added.append(f"{n} (draw)")
    return added
