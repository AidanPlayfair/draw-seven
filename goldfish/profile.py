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
    #                            | battlefield (found card enters for free) | graveyard (for "Card@gy" slots)

    def matches(self, card: Card | None) -> bool:
        return finds_match(self.finds, card)


def base_name(x: str) -> str:
    """'Scholar of the Ages@gy' -> 'Scholar of the Ages' (zone markers: @gy graveyard, @lib library)."""
    for suf in ("@gy", "@lib"):
        if x.endswith(suf):
            return x[: -len(suf)]
    return x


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
    cmd_earlier: bool = False            # the commander must have been out since an earlier turn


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
    # cost reducers: {name: {cost, amount, finds}} (e.g. Foundry Inspector: artifact spells cost 1 less)
    reducers: dict[str, dict] = field(default_factory=dict)
    # extra land drops: {name: {cost, extra}} (Exploration: 1, Azusa: 2)
    land_drops: dict[str, dict] = field(default_factory=dict)
    # untappers: {name: {cost, pay, what}} (Voltaic Key untaps an artifact rock for {1})
    untappers: dict[str, dict] = field(default_factory=dict)
    # mana doublers: {name: {cost, land_extra, perm_mult}} (Mana Reflection: lands +1, rocks x2)
    doublers: dict[str, dict] = field(default_factory=dict)
    # recurring drains: [{card, commander, when, amount, count, kind}] (Eriette: end step, X = Auras)
    drains: list[dict] = field(default_factory=list)
    copy_engines: list = field(default_factory=list)      # filled in by engines.prepare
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
        s |= set(self.reducers) | set(self.land_drops) | set(self.untappers) | set(self.doublers)
        s |= {d["card"] for d in self.drains if d.get("card") and not d.get("commander")}
        for k in self.kits:
            for slot in k.slots:
                s |= set(slot)
        for w in self.wins:
            for e in w.get("cards", []):
                s |= {a.strip() for a in e.split("|")}
        s |= {a.card for a in self.altwins} | set(self.damage_cards)
        s |= {d.card for d in self.digs if d.card}
        return {base_name(x) for x in s}

    def role_cards(self) -> set[str]:
        """Cards the profile gives a mana, card or tutor role (not just a place in a win line)."""
        s = set(self.rocks) | set(self.oneshot) | set(self.land_mox) | set(self.commander_mox) | set(self.draw)
        s |= {t.name for t in self.tutors} | set(self.reducers) | set(self.land_drops) | set(self.untappers)
        s |= set(self.doublers) | set(self.enablers) | set(self.free_enablers)
        return s

    def combo_pieces(self) -> set[str]:
        s = set()
        for k in self.kits:
            for slot in k.slots:
                s |= {base_name(x) for x in slot}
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
        reducers=dict(mana.get("reducers", {})),
        land_drops=dict(mana.get("land_drops", {})),
        untappers=dict(mana.get("untappers", {})),
        doublers=dict(mana.get("doublers", {})),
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
    p.drains = list(raw.get("drain", []))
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
            cmd_earlier=bool(k.get("cmd_earlier", False)),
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
    if t == "nonlegendary":
        return "legendary" not in c.type_line.lower()
    if t.startswith("non") and t[3:] in ("creature", "artifact", "enchantment", "instant", "sorcery", "planeswalker", "land"):
        return not c.is_type(t[3:])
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
_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "x": 0}
_TYPES = ["creature", "artifact", "enchantment", "planeswalker", "instant", "sorcery", "land", "battle"]


def _mana_amount(clause: str) -> int:
    """'{t}: add {g}{g}' -> 2; 'add three mana of any one color' -> 3; 'add one mana' -> 1."""
    syms = re.findall(r"\{[wubrgc]\}", clause.split(".")[0])
    if syms:
        return len(syms)
    m = re.search(r"add (one|two|three|four|five) mana", clause)
    return _NUM[m.group(1)] if m else 1


def _tutor_pred(o: str) -> tuple[str, str] | None:
    """Read 'search your library for ...' into (finds predicate, timing). None if it isn't a tutor
    this simulator can use (lands, basics, several cards to choose between, ...)."""
    m = re.search(r"search your library (?:and/or graveyard )?for (an?|one|up to (?:one|two|three)) ((?:[^.]*? )?)cards?(?:[ ,.]| with| that)", o)
    if not m:
        return None
    what = m.group(2)
    tail = o[m.end() - 1: m.end() + 260]
    if "land" in what and "nonland" not in what:
        return None
    if re.search(r"(reveal|exile) (them|those cards)|opponent chooses", tail):
        return None                                  # Gifts-style: the opponent picks
    words = []
    if "nonland" in what:
        words.append("nonland")
    elif what.strip() in ("", "a", "an"):
        words.append("any")
    if "nonlegendary" in what:
        words.append("nonlegendary")
    elif "legendary" in what:
        words.append("legendary")
    for col in ("white", "blue", "black", "red", "green"):
        if col in what:
            words.append(col)
    types = [t for t in _TYPES if re.search(rf"\b{t}\b", what) and f"non{t}" not in what]
    mv = re.search(r"(?:mana value|converted mana cost) (\d+) or less", o[m.start(): m.end() + 120])
    if mv:
        words.append(f"mv<={mv.group(1)}")
    if "permanent" in what and not types:
        words.append("permanent")
    if not types and not words:
        words = ["any"]
    pred = "|".join(" ".join(words + [t]) for t in types) if types else " ".join(words)
    if "into your graveyard" in tail[:160] or re.search(r"put (it|that card|them) into your graveyard", tail):
        timing = "graveyard"
    elif "onto the battlefield" in tail[:200]:
        timing = "now" if re.search(r"mana value (x|equal)|x or less", o) else "battlefield"
    elif "on top" in tail[:200] or "top of your library" in tail[:200]:
        timing = "top"
    else:
        timing = "now"
    return pred, timing


def is_clone(c) -> bool:
    o = (c.oracle or "").lower() if c else ""
    return bool(re.search(r"(enter|as) (the battlefield )?as a copy of (a|any|target) (nonlegendary )?creature|"
                          r"create a token that's a copy of (target|another target) (nonlegendary )?creature", o))


def _warp_for(c, names, db):
    """The cheapest warp cost a card has in this deck: its own, or one a card in the deck gives cards in hand
    (Tannuk: artifact and red creature cards have warp {2}{R}). None if it can't be warped."""
    from . import battle
    best = battle.read(c).get("warp")
    tl = c.type_line.lower()
    colors = {"w": "white", "u": "blue", "b": "black", "r": "red", "g": "green"}
    words = set(tl.replace("—", " ").split()) | {colors[x.lower()] for x in (c.colors or []) if x.lower() in colors}
    for n in names:
        g = db.get(n)
        gw = battle.read(g).get("grant_warp") if g is not None else None
        if gw and any(set(k.split()) <= words for k in gw["kinds"]):
            best = gw["cost"] if best is None else min(best, gw["cost"])
    return best


def auto_fill(p: Profile, names, db, identity: str) -> list[str]:
    """Give cards the profile doesn't mention a role from their text, so the simulator can use them.
    Mana: rocks and dorks (with how much they make), moxes, rituals and other one-shot mana, land
    ramp, treasures. Cards: tutors (what they find and where it goes: hand, top of library,
    battlefield, graveyard), draw spells, card selection, draw-on-enter creatures, upkeep draw
    engines, wheels. Returns what it added. Anything unusual can still go in the profile by hand."""
    known = p.role_cards()          # cards with a role already (kit pieces can still get one)
    added = []
    ident = set(identity)
    for n in sorted(set(names)):
        if n in known:
            continue
        c = db.get(n)
        if c is None:
            continue
        if c.is_land:                                # lands only matter here for transmute (Tolaria West)
            tm = re.search(r"transmute ((\{[^}]+\})+)", (c.oracle or "").lower())
            if tm:
                cost = sum(int(x) if x.isdigit() else 1 for x in re.findall(r"\{([^}]+)\}", tm.group(1)))
                p.tutors.append(Tutor(n, cost, "mv=0", "now"))
                added.append(f"{n} (tutor: mana value 0, transmute)")
            continue
        raw = re.sub(r"\([^)]*\)", "", c.oracle.lower().replace("\n", " "))     # drop reminder text
        raw = raw.replace(c.name.lower(), "~")
        if "," in c.name and "legendary" in c.type_line.lower():       # "Sidisi" for Sidisi, Undead Vizier
            raw = re.sub(r"\b" + re.escape(c.name.split(",")[0].lower()) + r"\b", "~", raw)
        raw = re.sub(r"\bthis (artifact|creature|enchantment|card|spell|permanent|planeswalker)\b", "~", raw)
        o = re.sub(r"(cycling|channel|forecast|transmute)[^.]*\.", "", raw)       # abilities from hand
        perm = not (c.is_type("instant") or c.is_type("sorcery"))
        mv = int(c.mv)
        ev = re.search(r"evoke ((\{[^}]+\})+)", o)
        if ev:                                       # evoke: cast it for the evoke cost for its enter trigger
            mv = min(mv, sum(int(x) if x.isdigit() else 1 for x in re.findall(r"\{([^}]+)\}", ev.group(1))))
        cols = "".join(x for x in (c.produced or "") if x in ident)
        colors = "*" if ident and ident <= set(c.produced or "") else (cols or "C")
        tap = re.search(r"\{t\}: add [^.]*", o)
        role = None
        # ---- mana
        if perm and "discard a land card" in o and tap:
            p.land_mox[n] = 1
            role = "mox (costs a land)"
        elif perm and tap and re.search(r"legendary (creature|creatures)", tap.group(0) + o[:200]) and mv == 0:
            p.commander_mox[n] = 1
            role = "mox (needs a legend)"
        elif perm and tap and ("spend this mana only" not in o or (len(ident) == 1 and "monocolored spells of that color" in o)) \
                and not re.search(r"activate (only|this ability only) if", o) and "sacrifice" not in tap.group(0) and c.mv <= 6:
            gain = _mana_amount(tap.group(0))
            if mv <= 3 or gain >= 2 or (c.mv <= 6 and gain >= 3):
                p.rocks[n] = {"cost": mv, "gain": gain, "colors": colors}
                role = f"mana +{gain}"
        elif perm and mv == 0 and re.search(r"(\{t\}, )?sacrifice ~: add", o):
            p.oneshot[n] = {"gain": 1, "colors": colors}
            role = "one-shot mana"
        elif "discard your hand" in o and re.search(r"add three mana", o) and mv == 0:
            p.oneshot[n] = {"gain": 3, "colors": "*", "empties_hand": True}
            role = "one-shot mana (discard hand)"
        elif re.search(r"exile ~ from your hand: add", o):
            p.oneshot[n] = {"gain": 1, "colors": colors}
            role = "free mana from hand"
        elif not perm and re.match(r"^(as an additional cost to cast (?:this spell|~), sacrifice a creature\. )?add (\{[wubrgc]\}){2,}", o.strip()):
            gain = _mana_amount(o.split("creature. ")[-1]) - mv
            if gain > 0:
                p.oneshot[n] = {"gain": gain, "colors": colors}
                role = f"ritual +{gain}"
        elif not perm and re.search(r"sacrifice a creature\. add an amount of \{[wubrg]\} equal to the sacrificed creature's mana value", o):
            p.oneshot[n] = {"gain": 2 - mv + 1, "colors": colors}          # a typical 2-3 drop
            role = "ritual (sacrifice)"
        elif re.search(r"search your library for (a|an|up to (one|two)) basic land cards?|search your library for (a|an|up to (one|two)) "
                       r"[^.]*?(forest|island|swamp|plains|mountain|land) cards?", o) and "onto the battlefield" in o and mv <= 4:
            gain = 2 if re.search(r"up to two [^.]*onto the battlefield", o) and "one onto the battlefield" not in o else 1
            p.rocks[n] = {"cost": mv, "gain": gain, "colors": "*"}
            role = f"land ramp +{gain}"
        elif re.search(r"put (a|up to one|one) land card from your hand onto the battlefield", o) and mv <= 2:
            p.rocks[n] = {"cost": mv, "gain": 1, "colors": "*"}
            role = "land ramp +1"
        elif not perm and (m := re.search(r"create (two|three|four|five) treasure tokens", o)) and "for each" not in o:
            gain = _NUM[m.group(1)] - mv
            if gain > 0:
                p.oneshot[n] = {"gain": gain, "colors": "*"}
                role = f"treasure +{gain}"
        if not role and perm and mv <= 4:
            # cost reducers: "artifact spells you cast cost {1} less to cast"
            m = re.search(r"(^|\. |\n)((?:[a-z]+(?: and [a-z]+)? )?)spells you cast cost \{(\d)\} less to cast", o)
            if m and "for each" not in o[m.start(): m.end() + 40] and "the first" not in o[max(0, m.start() - 30): m.end()]:
                words = m.group(2).split()
                kinds = [w for w in words if w != "and"]
                trans = {"artifact": "artifact", "creature": "creature", "instant": "instant", "sorcery": "sorcery",
                         "enchantment": "enchantment", "noncreature": "noncreature", "multicolored": "multicolored",
                         "white": "white", "blue": "blue", "black": "black", "red": "red", "green": "green", "legendary": "legendary"}
                if all(k in trans for k in kinds):
                    finds = "|".join(trans[k] for k in kinds) if kinds else "any"
                    p.reducers[n] = {"cost": mv, "amount": int(m.group(3)), "finds": finds}
                    role = f"cost reducer: {finds} spells cost {m.group(3)} less"
            elif m := re.search(r"(^|\. )(creature )?spells (you cast )?(of the chosen type )?cost \{(\d)\} less to cast", o):
                finds = "creature" if m.group(2) else "any"
                p.reducers[n] = {"cost": mv, "amount": int(m.group(5)), "finds": finds}
                role = f"cost reducer: {finds} spells cost {m.group(5)} less" + (" (chosen type)" if m.group(4) else "")
            # extra land drops
            elif m2 := re.search(r"you may play (an|two|three) additional lands? on each of your turns", o):
                p.land_drops[n] = {"cost": mv, "extra": {"an": 1, "two": 2, "three": 3}[m2.group(1)]}
                role = f"extra land drop +{p.land_drops[n]['extra']}"
            elif re.search(r"whenever an opponent plays a land, you may put a land card from your hand onto the battlefield", o):
                p.land_drops[n] = {"cost": mv, "extra": 1}
                role = "extra land drop +1"
            # untap keys: "{1}, {t}: untap target artifact"
            elif m3 := re.search(r"((?:\{\d\}(?:, )?)*)\{t\}: untap (another )?target artifact", o):
                pay = sum(int(x) for x in re.findall(r"\{(\d)\}", m3.group(1)))
                p.untappers[n] = {"cost": mv, "pay": pay, "what": "artifact"}
                role = f"untaps a mana rock for {pay}"
        if not role and perm:
            # mana doublers
            if re.search(r"if you tap a permanent for mana, it produces (twice|three times) as much", o):
                k = 2 if "twice" in o else 3
                p.doublers[n] = {"cost": mv, "land_extra": k - 1, "perm_mult": k}
                role = f"mana x{k}"
            elif re.search(r"if you tap a (basic )?land for mana, it produces (twice|three times) as much", o):
                k = 2 if "twice" in o else 3
                p.doublers[n] = {"cost": mv, "land_extra": k - 1, "perm_mult": 1}
                role = f"land mana x{k}"
            elif re.search(r"whenever (you tap a land|a (basic )?land('s ability causes you to add| is tapped)|a player taps a land)[^.]*for mana[^.]*adds? "
                           r"(one|an) (additional )?(mana|one mana)|whenever a land's ability causes you to add one or more mana[^.]*add an additional|"
                           r"whenever a (basic )?land is tapped for mana[^.]*adds? an additional", o):
                p.doublers[n] = {"cost": mv, "land_extra": 1, "perm_mult": 1}
                role = "lands +1 mana"
            # Fallaji Wayfarer: "multicolored spells you cast have convoke"
            elif m4 := re.search(r"([a-z]+ )?spells you cast have (convoke|improvise)", o):
                kind = (m4.group(1) or "").strip()
                p.reducers[n] = {"cost": mv, "amount": 0, "finds": kind or "any", "convoke": True}
                role = f"gives {kind or 'all'} spells {m4.group(2)}"
            # Sram: draw when you cast a kind of spell (counted as about a card a turn)
            elif mv <= 3 and re.search(r"whenever you cast (a|an) [a-z ,]+ spell, draw a card", o):
                p.draw[n] = {"cost": mv, "cards": 1, "per_turn": True}
                role = "draw a card a turn"
        if not role and not perm and mv <= 5:
            # untap all your lands (Early Harvest, Turnabout) or more mana per land (High Tide)
            if re.search(r"untaps? all (basic )?lands|untap all (tapped )?permanents of (that|the chosen) type", o) or \
                    (re.search(r"choose artifact, creature, or land", o) and "untap all" in o):
                p.oneshot[n] = {"gain": -mv, "per_land": 1, "colors": "*"}
                role = "untap all lands"
            elif re.search(r"whenever a player taps an? (island|forest|swamp|mountain|plains) for mana, that player adds an additional", o):
                p.oneshot[n] = {"gain": -mv, "per_land": 1, "colors": "*"}
                role = "extra mana per land this turn"
        if not role and not perm and mv <= 3 and re.search(r"you may play an additional land this turn", o):
            p.rocks[n] = {"cost": mv, "gain": 1, "colors": "*"}
            role = "extra land this turn"
        if role:
            added.append(f"{n} ({role})")
            m = re.search(r"when ~ enters[^.]*draw (two|three) cards", o) if perm else None
            if m and n in p.rocks:                   # a rock that also draws (Coveted Jewel)
                p.draw[n] = {"cost": mv, "cards": _NUM[m.group(1)]}
                w = _warp_for(c, names, db)
                if w is not None and w < mv:         # warped (Tannuk): it taps the turn it's out and pays itself back
                    p.draw[n] = {"cost": max(0, w - int(p.rocks[n].get("gain", 1))), "needs": w, "cards": _NUM[m.group(1)]}
            continue
        # ---- tutors (instants, sorceries, and permanents that tutor when they enter)
        act = re.search(r"((?:\{[^}]+\}(?:, )?)+)(?:, [^:.]*)?: search your library", o) if perm else None
        etb_t = re.search(r"when ~ (enters|exploits a creature)(?:[^.]*\.)?[^.]*search your library", o)
        if (mv <= 5 or (etb_t and c.is_type("creature"))) and "search your library" in o and (not perm or act or etb_t):
            t = _tutor_pred(o)
            if t:
                pred, timing = t
                cost = mv
                if timing == "top":
                    timing = "instant_top" if c.is_type("instant") else "next_turn"
                if act:                                  # Survival of the Fittest, Wishclaw Talisman
                    syms = re.findall(r"\{([^}]+)\}", act.group(1))
                    cost = mv + sum(int(x) if x.isdigit() else (0 if x == "t" else 1) for x in syms)
                    if "t" in syms and c.is_type("creature") and timing == "now":
                        timing = "next_turn"             # summoning sick: tutors from the next turn
                if cost <= 6 or etb_t:
                    p.tutors.append(Tutor(n, cost, pred, timing))
                    added.append(f"{n} (tutor: {pred}{'' if timing == 'now' else ', ' + timing})")
                    continue
        tm = re.search(r"transmute ((\{[^}]+\})+)", raw)
        if tm:
            cost = sum(int(x) if x.isdigit() else 1 for x in re.findall(r"\{([^}]+)\}", tm.group(1)))
            p.tutors.append(Tutor(n, cost, f"mv={mv}", "now"))
            added.append(f"{n} (tutor: mana value {mv}, transmute)")
            continue
        # ---- card draw and selection
        draw = None
        if re.search(r"discards? (their|your) hand,? then draws? (seven|cards equal)|"
                     r"shuffles (their|your) hand and graveyard into (their|your) library, then draws seven", o) and mv <= 4:
            draw = {"cost": mv, "cards": 4}                                     # a wheel: new hand of 7
        elif perm and mv <= 4 and re.search(r"at the beginning of your (upkeep|draw step), (you )?(may )?draw (a|an additional|two additional) cards?|"
                                            r"at the beginning of your upkeep, reveal the top card of your library and put that card into your hand", o):
            draw = {"cost": mv, "cards": 1, "per_turn": True}
        elif not perm and mv <= 4 and re.search(r"reveal the top (five|four) cards[^.]*\. an opponent separates", o):
            draw = {"cost": mv, "cards": 2}
        elif perm and (m := re.search(r"when ~ enters[^.]*draw (two|three) cards", o)) and (mv <= 4 or (m.group(1) == "three" and mv <= 6)):
            draw = {"cost": mv, "cards": _NUM[m.group(1)]}
        elif not perm and mv <= 3 and (m := re.search(r"draw (two|three|four) cards", o)):
            k = _NUM[m.group(1)]
            if mv <= 2 or k >= 3:
                draw = {"cost": mv, "cards": min(k, 3)}
        elif not perm and mv <= 2 and re.search(r"look at the top (two|three|four|five|six|seven) cards[^.]*\. put (one|two|a card|any number)[^.]*into your hand", o):
            draw = {"cost": mv, "cards": 2}
        elif not perm and mv <= 2 and re.search(r"draw a card", o):
            draw = {"cost": mv, "cards": 2 if re.search(r"scry|surveil|look at|then put|draw two", o) else 1}
        if draw:
            p.draw[n] = draw
            added.append(f"{n} (draw {draw['cards']}{' a turn' if draw.get('per_turn') else ''})")
    return added


def add_clone_slots(p: Profile, names, db) -> list[str]:
    """Clones can stand in for extra copies of a creature in a win line (the first copy must be the
    real card). Non-legendary creatures only, unless the clone ignores the legend rule."""
    clones = {n: db.get(n) for n in names if is_clone(db.get(n))}
    if not clones:
        return []
    out = []
    for k in p.kits:
        seen: dict[frozenset, int] = {}
        for slot in k.slots:
            key = frozenset(x for x in slot if base_name(x) == x)
            if len(key) != 1:
                continue
            (card,) = key
            c = db.get(card)
            if c is None or not c.is_type("creature"):
                continue
            seen[key] = seen.get(key, 0) + 1
            if seen[key] < 2:
                continue
            legendary = "legendary" in c.type_line.lower()
            for cn, cc in clones.items():
                if cn in slot:
                    continue
                if legendary and "isn't legendary" not in (cc.oracle or "").lower() and "not legendary" not in (cc.oracle or "").lower():
                    continue
                slot[cn] = int(cc.mv)
                if card in k.setup:
                    k.setup = set(k.setup) | {cn} if isinstance(k.setup, set) else list(k.setup) + [cn]
                out.append(f"{cn} as a copy of {card} in {k.name}")
    return out


def auto_digs(p: Profile, commander, identity: str = "") -> list[str]:
    """Read a self-mill engine off the commander (Tayam: '{3}, remove three counters from among
    creatures you control: mill three cards, then return a permanent card with mana value 3 or less
    from your graveyard to the battlefield')."""
    if commander is None or p.digs:
        return []
    o = re.sub(r"\([^)]*\)", "", (commander.oracle or "").lower().replace("\n", " "))
    m = re.search(r"((?:\{[^}]+\}(?:, )?)+)((?:, )?[^:.]*)?: mill (a|one|two|three|four|five|six|seven|\d+) cards?([^.]*\.[^.]*)?", o)
    if not m:
        return []
    syms = re.findall(r"\{([^}]+)\}", m.group(1))
    cost = sum(int(x) if x.isdigit() else (0 if x in ("t", "q") else 1) for x in syms)
    mill = _NUM.get(m.group(3)) or int(m.group(3)) if not m.group(3).isdigit() else int(m.group(3))
    extra = (m.group(2) or "")
    tail = (m.group(4) or "")
    counters = 0
    c = re.search(r"remove (one|two|three|four|five|\d+) counters?", extra)
    if c:
        counters = _NUM.get(c.group(1)) or int(c.group(1))
    returns = ""
    r = re.search(r"return (a|an|up to one) (permanent|creature|artifact|enchantment|land|nonland permanent) card"
                  r"(?: with mana value (\d+) or less)? from your graveyard to the battlefield", tail)
    if r:
        returns = r.group(2).replace("nonland permanent", "nonland permanent") + (f" mv<={r.group(3)}" if r.group(3) else "")
    d = DigEngine(name=commander.name, card="", commander=True, cost=cost, mill=mill, returns=returns,
                  counters=counters, counter_per_creature=1 if re.search(r"creatures? you control enters? with an additional", o) else 0,
                  per_turn=1 if "t" in syms else 0, taps="t" in syms)
    p.digs.append(d)
    return [f"{commander.name} (dig: {cost} mana, mill {mill}" + (f", returns {returns}" if returns else "") + ")"]


_KINDS = {"aura": "aura", "auras": "aura", "enchantment": "enchantment", "enchantments": "enchantment",
          "artifact": "artifact", "artifacts": "artifact", "creature": "creature", "creatures": "creature",
          "equipment": "equipment", "permanent": "permanent", "permanents": "permanent", "token": "creature",
          "tokens": "creature", "land": "land", "lands": "land"}


def read_drains(c, is_commander: bool = False) -> list[dict]:
    """Recurring life loss or damage to each opponent from a card's text. Spells and auras that need
    an opponent's creature or permanent as a target are assumed to have one (Eriette's auras sit on
    opponents' creatures)."""
    if c is None:
        return []
    o = re.sub(r"\([^)]*\)", "", (c.oracle or "").lower().replace("\n", " "))
    out = []
    hit = r"(each opponent loses (\w+) life|deals? (\w+) damage to each opponent)"

    def amount(m, tail):
        word = m.group(2) or m.group(3)
        if word == "x":
            k = re.search(r"where x is the number of ([a-z]+)", tail)
            if k and k.group(1) in _KINDS:
                return 0, _KINDS[k.group(1)]
            return None, None
        return (_NUM.get(word) or (int(word) if word.isdigit() else None)), None
    for when, pat in (("end", r"at the beginning of (your|each) end step,? "), ("upkeep", r"at the beginning of your upkeep,? ")):
        for m0 in re.finditer(pat + r"[^.]*?" + hit + r"([^.]*)", o):
            m = re.search(hit, m0.group(0))
            n, kind = amount(m, m0.group(0) + m0.group(len(m0.groups())))
            if n is not None:
                out.append({"card": c.name, "commander": is_commander, "when": when, "amount": n, "count": kind})
    for m0 in re.finditer(r"whenever (a|an|another) (nontoken )?([a-z]+) (you control )?enters[^.]*?" + hit, o):
        m = re.search(hit, m0.group(0))
        n, _ = amount(m, "")
        if n and m0.group(3) in _KINDS:
            out.append({"card": c.name, "commander": is_commander, "when": "etb", "amount": n, "kind": _KINDS[m0.group(3)]})
    for m0 in re.finditer(r"whenever you cast (a|an) ([a-z]+(?: or [a-z]+)?) spell[^.]*?" + hit, o):
        m = re.search(hit, m0.group(0))
        n, _ = amount(m, "")
        kinds = [_KINDS.get(w, w) for w in m0.group(2).split(" or ")]
        mvm = re.search(r"with mana value (\w+) or greater", m0.group(0))
        if n:
            out.append({"card": c.name, "commander": is_commander, "when": "cast", "amount": n, "kind": "|".join(kinds),
                        **({"min_mv": _NUM.get(mvm.group(1)) or int(mvm.group(1)) if mvm.group(1).isdigit() else (_NUM.get(mvm.group(1)) or 0)} if mvm else {})})
    # punishes opponents' draws (Nekusar, Underworld Dreams, Sheoldred, Bowmasters): per card they draw,
    # in their draw steps (always) and from wheels and "each player draws" cards you cast
    for m0 in re.finditer(r"whenever an opponent draws a card( except the first one they draw in each of their draw steps)?"
                          r"[^.]*?(deals? (\w+) damage to (that player|any target)|(that player|they) loses? (\w+) life)", o):
        n = _NUM.get(m0.group(3) or m0.group(6)) or (int(m0.group(3) or m0.group(6) or 1) if (m0.group(3) or m0.group(6) or "").isdigit() else 1)
        out.append({"card": c.name, "commander": is_commander, "when": "opp_draw", "amount": n,
                    "skip_first": bool(m0.group(1))})
    return out


def extra_draws(c) -> int:
    """Extra cards every player draws in their draw step (Howling Mine, Nekusar, Font of Mythos: 2)."""
    o = (c.oracle or "").lower() if c else ""
    m = re.search(r"at the beginning of each player's (?:draw step|upkeep),[^.]*that player draws (an additional card|a card|(\w+) additional cards)", o)
    if not m:
        return 0
    return 1 if m.group(1) in ("an additional card", "a card") else (_NUM.get(m.group(2)) or 1)


def opponent_draws(c) -> int:
    """Cards each opponent draws when you cast this (wheels: 7; Vision Skeins: 2; Prosperity: ~3)."""
    o = (c.oracle or "").lower() if c else ""
    if re.search(r"each player (discards|shuffles) (their|his or her) hand[^.]*(then )?draws (seven|cards equal)", o):
        return 7
    m = re.search(r"(each player|each other player|each opponent|target player) draws (a card|(\w+) cards)", o)
    if not m:
        return 0
    if m.group(2) == "a card":
        return 1
    return 3 if m.group(3) == "x" else (_NUM.get(m.group(3)) or 0)


def canonical_names(p: Profile, db) -> int:
    """Rename cards in a profile to their real (Oracle) names, so a profile written with an alternate
    name (Starfleet HQ, Under Assault) matches a list that uses the real one (Phyrexian Tower).
    Returns how many names changed."""
    names = set(p.known_cards()) | {base_name(n) for k in p.kits for s in k.slots for n in s} | set(p.keep_if_any)
    names |= {n for k in p.kits for n in k.setup | k.earlier}
    db.ensure(names)
    ren = {}
    for n in names:
        c = db.get(n)
        if c is not None and c.name != n and c.name.split(" // ")[0] != n:
            ren[n] = c.name
    if not ren:
        return 0

    def r(n):
        b = base_name(n)
        return ren.get(b, b) + n[len(b):] if b in ren else n
    for attr in ("rocks", "oneshot", "commander_mox", "land_mox", "draw", "reducers", "land_drops", "untappers",
                 "doublers", "enablers", "damage_cards"):
        d = getattr(p, attr)
        setattr(p, attr, {r(k): v for k, v in d.items()})
    p.free_enablers = {r(n) for n in p.free_enablers}
    p.keep_if_any = {r(n) for n in p.keep_if_any}
    for t in p.tutors:
        t.name = r(t.name)
    for k in p.kits:
        k.slots = [{r(n): c for n, c in s.items()} for s in k.slots]
        k.setup = {r(n) for n in k.setup}
        k.earlier = {r(n) for n in k.earlier}
    return len(ren)
