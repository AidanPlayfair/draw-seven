"""Deck-specific advice: what a list is missing, which cards fill that gap, and what to cut.

The code does the parts that have right answers: it reads the deck's own themes and engines, finds
gaps (thin engines, payoff/enabler balance, curve holes, protection, recursion, mana, the roles a
bracket expects), builds a shortlist of legal, on-colour, in-bracket, in-budget candidates that do
the job, and ranks them without any model. An on-device model can then re-rank that shortlist with
reasons (prompts and strict parsers at the bottom); it never adds a card that isn't on the list.

Everything here is standard library only, so it runs in the browser (Pyodide) as well.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter

# --------------------------------------------------------------------------- deck themes
# theme -> (enablers: cards that feed the plan, payoffs: cards that turn it into value)
THEMES = {
    "tokens": (r"\bcreate (a|an|one|two|three|four|five|x|that many|\w+) [^.]*?(creature )?tokens?\b(?![^.]*\b(treasure|food|clue|blood|map|powerstone) token)|populate|amass|\bincubate",
               r"whenever (a|one or more|another) [^.]*?tokens? (you control )?(enters?|leaves?|dies)|creatures? you control get \+\d|"
               r"for each (creature|token) you control|whenever (a|another|one or more) (other )?(nontoken )?creatures? (you control )?enters?|tokens? you control (get|have)|"
               r"if (an effect|one or more tokens) would (create|be created)"),
    "counters": (r"put (a|an|one|two|three|x|\w+) \+1/\+1 counters? on|enters with [^.]*\+1/\+1 counters?|\bproliferate\b|\bbolster\b|\badapt\b|\boutlast\b|\bmodular\b|\bevolve\b|\bsupport\b|\bmentor\b",
                 r"creatures? you control with (a|one or more) \+1/\+1 counters?|whenever (one or more )?\+1/\+1 counters? (are|is) put|double the number of [^.]*counters|"
                 r"that many plus one|additional \+1/\+1 counter|with \+1/\+1 counters? on (it|them)|for each \+1/\+1 counter|\bproliferate\b"),
    "sacrifice": (r"sacrifice (a|an|another|two|x) (other )?(nontoken )?(creature|artifact|permanent|token)s?\b[^.]*:|^sacrifice (a|another) |as an additional cost to cast this spell, sacrifice|\bexploit\b|\bcasualty\b|\bemerge\b|\bdevour\b",
                  r"whenever (a|another|one or more) (other )?(nontoken )?(creature|creatures|artifact|permanent|token)s? (you control )?(die|dies|is put into a graveyard)|whenever you sacrifice|whenever a creature dies"),
    "graveyard": (r"\bmills?\b|\bsurveil\b|discard (a|two|three|x|your hand|any number)|put [^.]* into your graveyard|\bdredge\b|\bself-mill\b",
                  r"from (your|a|their) graveyards?|\bflashback\b|\bunearth\b|\bescape\b|card(s)? in your graveyard|\bdelve\b|\bthreshold\b|\bdisturb\b|\bembalm\b|\beternalize\b|\bretrace\b|\bjump-start\b|\bdescend\b"),
    "spells": (r"^$",
               r"whenever you cast (an? )?(instant or sorcery|noncreature|instant|sorcery) spell|\bmagecraft\b|\bprowess\b|copy (target|that) (instant|sorcery)|"
               r"instant and sorcery spells you cast|instants? and sorcer(y|ies) cards? in your graveyard|\bstorm\b"),
    "artifacts": (r"create [^.]*\b(treasure|clue|food|blood|map|powerstone|artifact)\b[^.]*tokens?|\bfabricate\b",
                  r"whenever (an|one or more|another) (nontoken )?artifacts? (you control )?(enters?|is put into)|for each artifact you control|artifacts? you control (get|have)|"
                  r"\baffinity for artifacts\b|\bimprovise\b|\bmetalcraft\b|whenever you cast an artifact spell|artifact spells you cast cost"),
    "enchantments": (r"^$",
                     r"whenever (you cast an|an|another) (nontoken )?enchantment|\bconstellation\b|for each enchantment you control|enchantment spells you cast|whenever you cast an aura|enchanted creatures? you control"),
    "landfall": (r"put (a|up to (one|two|three)|that card|it|those cards|any number of) [^.]*\blands?\b[^.]* onto the battlefield|play an additional land|you may play lands from|play two additional lands|search your library for (a|up to two) (basic )?lands?",
                 r"\blandfall\b|whenever a land (you control )?enters|whenever one or more lands (you control )?enter|for each land you control"),
    "lifegain": (r"you gain (\d+|x|\w+) life|\blifelink\b|gain (\d+|x|that much) life",
                 r"whenever you gain life|for each 1 life you gained|if you gained life this turn|you gained (\d+ or more )?life this turn"),
    "draw": (r"\bdraw (a|two|three|x|\w+) cards?\b|draw a card",
             r"whenever you draw (a|your second|your third) card|for each card you('ve)? drawn|cards you've drawn this turn"),
    "blink": (r"exile (up to (one|two) )?(another )?target [^.]*(creature|permanent)s? you (control|own)[^.]*\. return|exile [^.]*, then return (it|them|that card)|"
              r"return (it|them|that card|those cards) to the battlefield under (its|their) owner'?s?'? control",
              r"^when ~ enters|whenever (a|another) [^.]*creature (you control )?enters, [^.]*?(if it|that creature's)? ?(enters|abilities)? ?trigger"),
    "cheat": (r"(put|puts) (a|an|any number of|up to (one|two))( [a-z]+)? (creature|artifact|permanent|dragon) cards? [^.]*from your hand onto the battlefield|"
              r"\bwarp\b|cast (it|that card|them|those cards|a creature spell|[a-z ]*creature[a-z ]* cards?) without paying|pay \{0\} rather than pay|"
              r"creature spells you cast cost \{\d\} less|\bdash\b|\bdiscover\b|"
              r"exile (up to one )?(another )?target creature you control, then return|create a token that'?s a copy of[^.]*haste",
              r"^$"),
    "voltron": (r"\bequip\b|^enchant creature|equipped creature gets|enchanted creature gets|\breconfigure\b",
                r"whenever ~ (attacks|deals combat damage)|for each (aura|equipment) attached|equipped creatures? you control|whenever an equipment|equipment you control"),
}
_THEME_RE = {k: (re.compile(e, re.M), re.compile(p, re.M)) for k, (e, p) in THEMES.items()}
ROLE_LABEL = {"removal": "removal", "board wipe": "board wipes", "counterspell": "counterspells", "ramp": "ramp",
              "draw": "card draw", "tutor": "tutors", "protection": "protection", "recursion": "recursion"}


def text_of(c) -> str:
    """Oracle text, lower case, the card's own name as ~ (so "when Foo enters" reads "when ~ enters")."""
    o = (getattr(c, "oracle", "") or "").lower()
    name = (getattr(c, "name", "") or "").lower()
    for n in {name, name.split(" // ")[0], name.split(",")[0]}:
        if len(n) > 3:
            o = o.replace(n, "~")
    return re.sub(r"\([^)]*\)", "", o)


def subtypes(c) -> list[str]:
    tl = (getattr(c, "type_line", "") or "").split("//")[0]
    if "—" not in tl or "Creature" not in tl.split("—")[0]:
        return []
    return [w.lower() for w in tl.split("—", 1)[1].split()]


def _singular(w: str) -> str:
    irregular = {"elves": "elf", "dwarves": "dwarf", "wolves": "wolf", "mice": "mouse", "fungi": "fungus", "sphinxes": "sphinx",
                 "foxes": "fox", "octopuses": "octopus", "allies": "ally", "zombies": "zombie", "faeries": "faerie"}
    if w in irregular:
        return irregular[w]
    return w[:-1] if w.endswith("s") and not w.endswith("ss") else w


_HITS: dict = {}
_ROLES: dict = {}


def roles_of(c) -> set[str]:
    k = getattr(c, "name", "")
    if k not in _ROLES:
        from .suggest import role_tags
        _ROLES[k] = role_tags(c)
    return _ROLES[k]


def theme_hits(c, tribe: str | None = None) -> dict[str, str]:
    """theme -> "enabler" / "payoff" / "both" for one card (cached by name)."""
    key = (getattr(c, "name", ""), tribe)
    if key not in _HITS:
        _HITS[key] = _theme_hits(c, tribe)
    return _HITS[key]


def _theme_hits(c, tribe: str | None = None) -> dict[str, str]:
    t = text_of(c)
    tl = getattr(c, "type_line", "") or ""
    out = {}
    for k, (e, p) in _THEME_RE.items():
        en = bool(e.search(t))
        if k == "spells":
            en = "Instant" in tl or "Sorcery" in tl
        elif k == "enchantments":
            en = "Enchantment" in tl
        elif k == "artifacts":
            en = en or ("Artifact" in tl and "Land" not in tl)
        elif k == "blink":
            en = en and "exile" in t
        pay = bool(p.search(t))
        if k == "cheat":                                 # what gets cheated in: big creatures and big artifacts
            en = en and "counter target spell" not in t
            mv = getattr(c, "mv", 0) or 0
            pay = mv >= 6 and ("Creature" in tl or ("Artifact" in tl and re.search(r"^when ~ enters", t, re.M) is not None))
        if k == "blink":
            pay = bool(re.search(r"^when ~ enters", t, re.M)) and "Creature" in tl
        if en or pay:
            out[k] = "both" if en and pay else ("enabler" if en else "payoff")
    if tribe:
        is_t = tribe in subtypes(c) or "changeling" in t or "all creature types" in t
        pays = bool(re.search(rf"\b{tribe}s?\b|\b{_plural(tribe)}\b", t)) or "chosen type" in t or "creature type" in t
        if is_t or pays:
            out[f"tribe:{tribe}"] = "both" if is_t and pays else ("enabler" if is_t else "payoff")
    return out


def _plural(w: str) -> str:
    special = {"elf": "elves", "dwarf": "dwarves", "wolf": "wolves", "mouse": "mice", "fungus": "fungi", "sphinx": "sphinxes",
               "fox": "foxes", "ally": "allies", "faerie": "faeries", "octopus": "octopuses"}
    return special.get(w, w + "s")


# --------------------------------------------------------------------------- reading a deck
class DeckView:
    """The facts about a list that the gap finder, candidates and prompts share."""

    def __init__(self, commanders: list[str], cards: dict[str, int], db, bracket: int | None = None):
        from .suggest import role_tags
        self.db = db
        self.commanders = [n for n in commanders if db.get(n)]
        self.cards = {n: q for n, q in cards.items() if db.get(n)}
        self.unknown = [n for n in cards if not db.get(n)]
        cmd = [db.get(n) for n in self.commanders]
        self.cmd_cards = cmd
        self.ci = set("".join(c.color_identity for c in cmd)) or set("WUBRG")
        objs = [(db.get(n), q) for n, q in self.cards.items()]
        self.lands = sum(q for c, q in objs if c.is_land)
        self.nonland = [(c, q) for c, q in objs if not c.is_land]
        self.curve = Counter(min(7, int(c.mv)) for c, q in self.nonland for _ in range(q))
        self.roles = Counter()
        self.role_cards: dict[str, list[str]] = {}
        for c, q in objs:
            for r in role_tags(c):
                self.roles[r] += q
                self.role_cards.setdefault(r, []).append(c.name)
        self.game_changers = [c.name for c, q in objs if c.game_changer] + [c.name for c in cmd if c.game_changer]
        # tribe: the commander names one, or a third of the creatures share one
        types = Counter(t for c, q in objs for t in subtypes(c) for _ in range(q))
        creatures = sum(q for c, q in objs if "Creature" in c.type_line)
        self.tribe = None
        cmd_text = " ".join(text_of(c) for c in cmd)
        for t, n in types.most_common(6):
            if t in ("human",) and n < creatures * 0.6:
                continue
            if re.search(rf"\b({t}|{_plural(t)})\b", cmd_text) or (n >= 12 and n >= creatures * 0.33):
                self.tribe = t
                break
        self.hits: dict[str, dict[str, str]] = {}
        self.theme_count = Counter()
        self.theme_en = Counter()
        self.theme_pay = Counter()
        for c, q in objs:
            if c.is_land and "landfall" not in text_of(c):
                continue
            h = theme_hits(c, self.tribe)
            self.hits[c.name] = h
            for k, v in h.items():
                self.theme_count[k] += q
                if v in ("enabler", "both"):
                    self.theme_en[k] += q
                if v in ("payoff", "both"):
                    self.theme_pay[k] += q
        self.cmd_themes = set()
        for c in cmd:
            self.cmd_themes |= set(theme_hits(c, self.tribe))
        self.themes = self._active()
        if bracket is None:
            from .suggest import FAST_MANA_GC, deck_bracket
            fast = sum(1 for n in self.cards if n in FAST_MANA_GC)
            bracket = deck_bracket(len(self.game_changers), fast, 0)
        self.bracket = bracket

    def _active(self) -> list[str]:
        scored = []
        for k, n in self.theme_count.items():
            if k in ("draw",) and k not in self.cmd_themes:
                continue                                     # every deck draws cards; only a theme if the commander cares
            if k == "voltron" and not (k in self.cmd_themes or self.theme_en[k] >= 6):
                continue
            if k in ("spells", "enchantments", "artifacts") and k not in self.cmd_themes and self.theme_pay[k] < 4:
                continue                                     # playing a card type isn't a plan without payoffs
            bonus = 8 if k in self.cmd_themes else 0
            if n + bonus >= 10 and (self.theme_pay[k] or k in self.cmd_themes):
                scored.append((n + bonus, k))
        return [k for _, k in sorted(scored, reverse=True)[:4]]

    def size(self) -> int:
        return sum(self.cards.values()) + len(self.commanders)

    def summary(self) -> dict:
        return {"commanders": self.commanders, "colors": "".join(sorted(self.ci, key="WUBRG".index)), "bracket": self.bracket,
                "lands": self.lands, "curve": {str(k) if k < 7 else "7+": v for k, v in sorted(self.curve.items())},
                "roles": dict(self.roles), "themes": [{"theme": k, "cards": self.theme_count[k], "enablers": self.theme_en[k],
                                                       "payoffs": self.theme_pay[k], "commander": k in self.cmd_themes}
                                                      for k in self.themes],
                "tribe": self.tribe, "game_changers": len(self.game_changers)}


def theme_label(k: str) -> str:
    if k.startswith("tribe:"):
        return _plural(k[6:]).capitalize()
    return {"tokens": "tokens", "counters": "+1/+1 counters", "sacrifice": "sacrifice", "graveyard": "graveyard",
            "spells": "instants and sorceries", "artifacts": "artifacts", "enchantments": "enchantments", "landfall": "landfall",
            "lifegain": "lifegain", "draw": "card draw", "blink": "blink", "voltron": "voltron",
            "cheat": "cheating big things into play"}.get(k, k)


# --------------------------------------------------------------------------- gaps
def find_gaps(v: DeckView, bottleneck: dict | None = None) -> list[dict]:
    """What this list is short of, most important first. Each gap names the job and how many cards."""
    from .suggest import bracket_norms
    gaps = []
    norms = (bracket_norms().get(str(v.bracket or 3)) or {}) if v.bracket != 5 else (bracket_norms().get("5") or {})
    # 1. the deck's own themes: payoffs vs enablers, thin engines, cheap pieces
    for k in v.themes:
        en, pay, tot = v.theme_en[k], v.theme_pay[k], v.theme_count[k]
        label = theme_label(k)
        if pay <= 2 or pay < 0.25 * en:
            need = max(2, min(5, round(0.3 * en) - pay))
            gaps.append({"id": f"payoff:{k}", "kind": "payoff", "theme": k, "need": need, "weight": 3 + (k in v.cmd_themes),
                         "why": f"{en} cards feed {label} but only {pay} turn {'it' if pay == 1 else 'them'} into value"
                                + (" — a thin engine" if pay <= 2 else "")})
        if k not in ("spells", "enchantments", "draw") and en < max(8, 1.5 * pay):
            need = max(2, min(5, round(1.5 * pay) - en))
            gaps.append({"id": f"enabler:{k}", "kind": "enabler", "theme": k, "need": need, "weight": 2 + (k in v.cmd_themes),
                         "why": f"{pay} {label} payoffs but only {en} cards feed them"})
        cheap = sum(q for c, q in v.nonland if k in v.hits.get(c.name, {}) and c.mv <= 2)
        if tot >= 10 and cheap < 4:
            gaps.append({"id": f"cheap:{k}", "kind": "cheap", "theme": k, "need": 4 - cheap, "weight": 1.5,
                         "why": f"only {cheap} {label} card{'s' if cheap != 1 else ''} at 2 mana or less, so the plan starts late"})
    # 2. protecting what the deck relies on
    engine_cmd = any(k in v.cmd_themes for k in v.themes) or "voltron" in v.cmd_themes
    prot_low = (norms.get("protection") or {}).get("typical", 2)
    if engine_cmd and v.roles["protection"] < prot_low:
        gaps.append({"id": "role:protection", "kind": "role", "role": "protection", "need": max(1, round(prot_low - v.roles["protection"])),
                     "weight": 2.5, "why": "the commander drives the plan and has little protection"})
    if any(k in ("graveyard", "sacrifice") for k in v.themes) and v.roles["recursion"] < (norms.get("recursion") or {}).get("typical", 2):
        gaps.append({"id": "role:recursion", "kind": "role", "role": "recursion", "weight": 1.5,
                     "need": max(1, round((norms.get("recursion") or {}).get("typical", 2) - v.roles["recursion"])),
                     "why": "a graveyard or sacrifice plan with little recursion to rebuy key pieces"})
    # 3. the roles a deck at this bracket usually runs
    for role in ("removal", "ramp", "draw", "board wipe", "counterspell", "tutor"):
        n = norms.get(role) or {}
        if role == "counterspell" and "U" not in v.ci:
            continue
        if role == "tutor" and (v.bracket or 3) <= 2:
            continue
        low, typ = n.get("low"), n.get("typical")
        if low is not None and v.roles[role] < low and not any(g.get("role") == role for g in gaps):
            gaps.append({"id": f"role:{role}", "kind": "role", "role": role, "need": max(1, round(typ - v.roles[role])),
                         "weight": {"removal": 2.5, "ramp": 2.5, "draw": 2.5}.get(role, 1),
                         "why": f"{v.roles[role]} {ROLE_LABEL[role]} — decks at bracket {v.bracket or 3} usually run {typ:g}"})
    # 4. mana: land count and colours the lands can't pay for
    ln = norms.get("lands") or {}
    if ln.get("low") and v.lands < ln["low"] - 1:
        gaps.append({"id": "mana:lands", "kind": "lands", "need": round(ln.get("typical", 36) - v.lands), "weight": 2,
                     "why": f"{v.lands} lands — decks at this bracket usually run {ln.get('typical', 36):g}"})
    pips = Counter()
    for c, q in v.nonland:
        for col in "WUBRG":
            pips[col] += c.mana_cost.count("{" + col + "}") * q
    src = Counter()
    for n, q in v.cards.items():
        c = v.db.get(n)
        if c.is_land:
            for col in set(c.produced or ""):
                src[col] += q
    tp, ts = sum(pips[c] for c in v.ci if c in "WUBRG"), sum(src[c] for c in v.ci if c in "WUBRG")
    if tp and ts and len(v.ci) > 1:
        for col in sorted(v.ci):
            if col not in "WUBRG":
                continue
            short = pips[col] / tp - src[col] / ts
            if short > 0.12:
                gaps.append({"id": f"mana:{col}", "kind": "fixing", "color": col, "need": 2 + (short > 0.2), "weight": 1.5,
                             "why": f"{round(100 * pips[col] / tp)}% of the deck's coloured pips are {col} but "
                                    f"{round(100 * src[col] / ts)}% of its land sources make it"})
    # 5. what the simulator saw stall (optional, from the web page's run)
    if bottleneck:
        if bottleneck.get("mana_screw", 0) > 0.25 and not any(g["kind"] in ("lands",) or g.get("role") == "ramp" for g in gaps):
            gaps.append({"id": "role:ramp", "kind": "role", "role": "ramp", "need": 2, "weight": 2.5,
                         "why": f"the simulator stalled for mana in {round(100 * bottleneck['mana_screw'])}% of games"})
        if bottleneck.get("ran_out", 0) > 0.25 and not any(g.get("role") == "draw" for g in gaps):
            gaps.append({"id": "role:draw", "kind": "role", "role": "draw", "need": 2, "weight": 2.5,
                         "why": f"the simulator ran out of cards in {round(100 * bottleneck['ran_out'])}% of games"})
    gaps.sort(key=lambda g: -(g["weight"] * min(g["need"], 4)))
    return gaps


# --------------------------------------------------------------------------- candidates
_COLOUR = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}


def _colour_ok(c, v) -> bool:
    """A "red creature spells cost less" / "red creature cards have warp" card only helps a deck with red creatures."""
    m = re.search(r"\b(white|blue|black|red|green) (creature )?(spells|cards?)", text_of(c))
    return m is None or _COLOUR[m.group(1)] in v.ci


# what a card needs from the rest of the deck, read from its text: "put a multicolored creature card from your hand
# onto the battlefield", "Dragon spells you cast cost {1} less", "whenever you cast an artifact spell", ...
_NEED_RE = [
    r"put (?:a|an|any number of|up to \w+) ([a-z \-]+?) cards? from your (?:hand|graveyard)",
    r"(?:^|[.,;] )([a-z \-]+?) spells you cast cost",
    r"(?:^|[.,;] )([a-z \-]+?) spells cost \{\d\} less",
    r"whenever you cast (?:a|an) ([a-z \-]+?) spell",
    r"(?:^|[.,;] )other ([a-z \-]+?) creatures you control get",
    r"(?:^|[.,;] )([a-z \-]+?) creatures you control (?:get|have)",
]
_NEED_SKIP = {"a", "an", "the", "one", "each", "other", "another", "your", "spell", "spells", "card", "cards", "or", "and",
              "permanent", "nonland", "noncreature", "creature", "token", "nontoken", "that", "with", "of", "mana", "value"}
_NEED_WORDS = {"multicolored", "colorless", "legendary", "artifact", "enchantment", "instant", "sorcery", "planeswalker",
               "white", "blue", "black", "red", "green", "historic"}


def needs(c) -> list[str]:
    """What kinds of card this one only works with ("multicolored creature", "dragon"), from its rules text. Only
    specific asks count: a plain "creature card" or "spell" fits any deck."""
    t = text_of(c)
    out = []
    for rx in _NEED_RE:
        for m in re.finditer(rx, t):
            words = m.group(1).split()
            if any(w in ("or", "and") or w.startswith("non") and w != "noncreature" for w in words):
                continue                                   # "artifact or creature": too loose to judge
            spec = [w for w in words if w not in _NEED_SKIP]
            if not spec or len(spec) > 2:
                continue
            if all(w in _NEED_WORDS or w.isalpha() for w in spec):
                out.append(" ".join(_singular(w) if w not in _NEED_WORDS else w for w in spec)
                           + (" creature" if "creature" in words else ""))
    return sorted(set(out))


def _matches(pred: str, c) -> bool:
    from .profile import finds_match
    if "historic" in pred.split():
        rest = " ".join(w for w in pred.split() if w != "historic")
        return (c.is_type("artifact") or "legendary" in c.type_line.lower() or c.is_type("saga")) and \
            (not rest or finds_match(rest, c))
    return finds_match(pred, c)


def works_with(c, v: DeckView, min_cards: int = 4) -> tuple[bool, str]:
    """Does the deck have enough of what this card needs? (Dragon Arch in a mono-coloured deck: no.)"""
    need = needs(c)
    if not need:
        return True, ""
    objs = [(v.db.get(n), q) for n, q in v.cards.items()] + [(x, 1) for x in v.cmd_cards]
    for pred in need:
        n = sum(q for x, q in objs if x is not None and x.name != c.name and _matches(pred, x))
        if n < min_cards:
            return False, f"needs {pred} cards; this deck has {n}"
    return True, ""


def fits(c, gap: dict, v: DeckView) -> bool:
    """Does this card do the job the gap asks for?"""
    from .suggest import role_tags
    k = gap.get("theme")
    if gap["kind"] in ("payoff", "enabler", "cheap"):
        h = theme_hits(c, v.tribe).get(k)
        if not h:
            return False
        if gap["kind"] == "payoff" and h not in ("payoff", "both"):
            return False
        if gap["kind"] == "enabler" and h not in ("enabler", "both"):
            return False
        if gap["kind"] == "cheap" and c.mv > 2:
            return False
        if k == "cheat" and not _colour_ok(c, v):
            return False
        return not c.is_land or k == "landfall"
    if gap["kind"] == "focus":
        return bool(theme_hits(c, v.tribe).get(k)) and not c.is_land
    if gap["kind"] == "role":
        return gap["role"] in roles_of(c)
    if gap["kind"] == "lands":
        return c.is_land and len(set(c.produced or "") & v.ci) >= min(2, len(v.ci))
    if gap["kind"] == "fixing":
        col = gap["color"]
        if c.is_land:
            return col in (c.produced or "") and len(set(c.produced or "") & v.ci) >= 2
        return "ramp" in roles_of(c) and (col in (c.produced or "") or "any color" in (c.oracle or "").lower())
    return False


def legal_for(c, v: DeckView, budget: float | None = None, gc_room: int | None = None) -> str | None:
    """Why this card can't go in the deck, or None. These are rules, so the model is never asked."""
    if (c.legalities or {}).get("commander", "legal") != "legal":
        return "not legal in Commander"
    if not set(c.color_identity or "") <= v.ci:
        return "outside the commander's colours"
    if c.name in v.cards or c.name in v.commanders:
        return "already in the deck"
    if c.game_changer and gc_room is not None and gc_room <= 0:
        return "a Game Changer, over the bracket's limit"
    if budget is not None and c.price is not None and c.price > budget:
        return f"over budget (${c.price:.2f})"
    if "Basic" in (c.type_line or "") and "Land" in (c.type_line or ""):
        return "a basic land"
    return None


def gc_room_for(v: DeckView) -> int | None:
    lim = {1: 0, 2: 0, 3: 3}.get(v.bracket or 0)
    return None if lim is None else lim - len(v.game_changers)


class CoPlay:
    """How often cards are played together across a corpus of real decks (lift over chance)."""

    def __init__(self, decks: list[set[str]] | None = None, data: dict | None = None):
        if data is not None:
            self.n, self.count, self.pairs = data["n"], Counter(data["count"]), {k: Counter(v) for k, v in data["pairs"].items()}
            return
        self.n = len(decks or [])
        self.count = Counter(c for d in decks or [] for c in d)
        self.pairs: dict[str, Counter] = {}
        for d in decks or []:
            for a in d:
                if self.count[a] < 3:
                    continue
                p = self.pairs.setdefault(a, Counter())
                for b in d:
                    if b != a:
                        p[b] += 1

    def lift(self, cand: str, deck: list[str]) -> float:
        """Mean log-lift of a candidate with the deck's less-common cards (staples say nothing about fit)."""
        n_c = self.count.get(cand, 0)
        if not self.n or n_c < 2:
            return 0.0
        vals = []
        for d in deck:
            n_d = self.count.get(d, 0)
            if n_d < 3 or n_d > 0.15 * self.n:
                continue
            both = (self.pairs.get(d) or {}).get(cand, 0)
            vals.append(math.log((both + 0.5) * self.n / (n_c * n_d + 0.5 * self.n)))
        if not vals:
            return 0.0
        vals.sort(reverse=True)
        top = vals[: max(5, len(vals) // 3)]
        return sum(top) / len(top)

    def top(self, deck: list[str], k: int = 300) -> list[str]:
        """Cards most played alongside this deck's distinctive cards."""
        score = Counter()
        for d in deck:
            n_d = self.count.get(d, 0)
            if n_d < 3 or n_d > 0.15 * self.n:
                continue
            for b, m in (self.pairs.get(d) or {}).items():
                score[b] += m / n_d
        return [b for b, _ in score.most_common(k)]

    def compact(self, keep: int = 40) -> dict:
        """A small copy for the web page: each card's top partners."""
        return {"n": self.n, "count": {k: v for k, v in self.count.items() if v >= 3},
                "pairs": {a: dict(p.most_common(keep)) for a, p in self.pairs.items()}}


class CardVecs:
    """64 numbers per card (tools/cardvec.py): cards doing similar jobs point the same way."""

    def __init__(self, data: dict):
        import base64
        self.dim = data["dim"]
        raw = base64.b64decode(data["vec"])
        self.idx = {n: i for i, n in enumerate(data["names"])}
        try:
            import numpy as np
            self.np = np
            self.M = np.frombuffer(raw, dtype=np.int8).reshape(len(data["names"]), self.dim).astype(np.float32) / 127.0
        except ImportError:
            self.np = None
            vals = [b - 256 if b > 127 else b for b in raw]
            self.M = [[x / 127.0 for x in vals[i * self.dim:(i + 1) * self.dim]] for i in range(len(data["names"]))]
        self._deck_key, self._deck = None, None

    def has(self, name: str) -> bool:
        return name in self.idx

    def _deck_rows(self, deck: list[str]):
        key = tuple(deck)
        if key != self._deck_key:
            rows = [self.idx[n] for n in deck if n in self.idx]
            self._deck_key = key
            self._deck = self.M[rows] if self.np is not None else [self.M[i] for i in rows]
        return self._deck

    def pair(self, a: str, b: str) -> float:
        i, j = self.idx.get(a), self.idx.get(b)
        if i is None or j is None:
            return 0.0
        if self.np is not None:
            return float(self.M[i] @ self.M[j])
        return sum(x * y for x, y in zip(self.M[i], self.M[j]))

    def neighbours(self, name: str, k: int = 20) -> list[str]:
        i = self.idx.get(name)
        if i is None:
            return []
        names = list(self.idx)
        if self.np is not None:
            s = self.M @ self.M[i]
            order = self.np.argsort(-s)[:k + 1]
            return [names[j] for j in order if j != i][:k]
        v = self.M[i]
        s = sorted(((sum(a * b for a, b in zip(r, v)), j) for j, r in enumerate(self.M)), reverse=True)
        return [names[j] for _, j in s[:k + 1] if j != i][:k]

    def sim(self, cand: str, deck: list[str], top: int = 5) -> float:
        """Mean similarity to the deck's `top` most similar cards (0 if unknown)."""
        i = self.idx.get(cand)
        if i is None:
            return 0.0
        D = self._deck_rows(deck)
        if len(D) == 0:
            return 0.0
        if self.np is not None:
            s = D @ self.M[i]
            s = self.np.sort(s)[::-1]
            s = s[1:top + 1] if cand in self.idx and cand in deck else s[:top]
            return float(s.mean()) if len(s) else 0.0
        v = self.M[i]
        s = sorted((sum(a * b for a, b in zip(r, v)) for r in D), reverse=True)
        s = s[1:top + 1] if cand in deck else s[:top]
        return sum(s) / len(s) if s else 0.0


VECS: CardVecs | None = None     # set by the caller when data/cardvec.json is loaded


# weights of the no-model ranker (tools/advice.py tune fits them on training commanders only)
WEIGHTS = {"multi": 0.0, "co": 3.6, "pop": 0.85, "curve": 0.0, "tribe": 2.5, "cmd": 0.0, "edh_inc": 4.5, "edh_syn": 4.25, "sim": 0.0}
# refit with card similarity (tools/simeval.py, bench/similarity.json): used when data/cardvec.json is loaded
WEIGHTS_SIM = {"multi": 0.25, "co": 2.1, "pop": 1.85, "curve": 0.0, "tribe": 1.25, "cmd": 0.0, "edh_inc": 4.5, "edh_syn": 4.25, "sim": 0.5}
WEIGHTS_SIM_NO_EDH = {"multi": 0.25, "co": 4.35, "pop": 4.35, "curve": 0.0, "tribe": 2.0, "cmd": 0.25, "edh_inc": 0.0, "edh_syn": 0.0, "sim": 1.0}


def weights_for(edh) -> dict:
    if VECS is None:
        return WEIGHTS
    return WEIGHTS_SIM if edh else WEIGHTS_SIM_NO_EDH


def candidates(v: DeckView, gap: dict, pool, coplay: CoPlay | None = None, budget: float | None = None,
               k: int = 20, exclude: set[str] | None = None, edh: dict | None = None) -> list[dict]:
    """Legal cards that do the gap's job, ranked by fit to THIS list (not by popularity alone)."""
    room = gc_room_for(v)
    deck_names = list(v.cards) + v.commanders
    out = []
    for c in pool:
        if exclude and c.name in exclude:
            continue
        if not fits(c, gap, v) or legal_for(c, v, budget, room) or not works_with(c, v)[0]:
            continue
        out.append(_score(c, gap, v, coplay, deck_names, edh))
    out.sort(key=lambda x: -x["score"])
    return out[:k]


def features(c, gap, v: DeckView, coplay, deck_names, edh: dict | None = None) -> dict:
    h = theme_hits(c, v.tribe)
    multi = [t for t in v.themes if t in h and t != gap.get("theme")]
    e = (edh or {}).get(c.name) or {}
    return {"multi": float(len(multi)), "co": coplay.lift(c.name, deck_names) if coplay else 0.0,
            "pop": -math.log(c.edhrec_rank or 30000) / 4 + 2.5 if c.edhrec_rank else -0.5,
            "curve": -0.15 * max(0, c.mv - 3), "tribe": 1.0 if v.tribe and v.tribe in subtypes(c) else 0.0,
            "cmd": 1.0 if any(t in v.cmd_themes for t in h) else 0.0,
            "edh_inc": 3.0 * e.get("inclusion", 0.0), "edh_syn": 3.0 * e.get("synergy", 0.0),
            "sim": 4.0 * VECS.sim(c.name, deck_names) if VECS else 0.0}, multi


def _score(c, gap, v: DeckView, coplay, deck_names, edh: dict | None = None) -> dict:
    f, multi = features(c, gap, v, coplay, deck_names, edh)
    w = weights_for(edh)
    s = sum(w[k] * f[k] for k in w)
    co, tribe = f["co"], f["tribe"]
    why = []
    if multi:
        why.append("also " + ", ".join(theme_label(t) for t in multi))
    if co > 0.4:
        why.append("often played with this deck's cards")
    if tribe:
        why.append(f"is a {v.tribe}")
    if f["edh_syn"] > 0.6:
        why.append("high synergy with the commander on EDHREC")
    if f.get("sim", 0) > 2.6:
        why.append("does a similar job to cards already in the deck")
    return {"name": c.name, "score": round(s, 3), "mv": c.mv, "type": c.type_line, "price": c.price,
            "text": re.sub(r"\s+", " ", (c.oracle or ""))[:220], "why": why, "coplay": round(co, 2), "f": f}


# --------------------------------------------------------------------------- what a card does for the plan
_RAMP_KEYS = ("treasure", "treasure_value", "power_mana", "post_combat_mana", "ritual_opp_hand", "free_cast")
_CARDS_KEYS = ("impulse", "impulse_upkeep", "end_discover", "cascade", "discover", "grant_cascade", "exile_cascade",
               "top_to_battlefield", "attack_free_cast")
_CHEAT_KEYS = ("cheat", "grant_warp", "warp", "hasty_copy", "cast_copies", "end_turn", "team_haste", "blink", "mass_blink",
               "flash_all", "dash", "free_cast", "grant_myriad")
_DAMAGE_KEYS = ("burn", "attack_burn", "etb_power_burn", "extra_combat", "team_double_strike_attack", "myriad", "grant_myriad",
                "combat_untap_all", "damage_mult", "double_loss", "drain", "attack_drain", "hit_drain", "pinger", "poison",
                "infect", "toxic", "token_drain", "death_drain", "etb_drain", "mill")


_PLAN_CACHE: dict = {}


def plan_roles(c) -> set[str]:
    hit = _PLAN_CACHE.get(c.name)
    if hit is None:
        hit = _PLAN_CACHE[c.name] = frozenset(_plan_roles(c))
    return set(hit)


def _plan_roles(c) -> set[str]:
    """Jobs the simulator's card reading finds that the generic role tags miss: mana from treasure, cost
    reducers and the like; extra cards from cascade, discover and impulse draw; cheating things in, copies,
    haste and ending the turn; damage engines and big threats; temporary theft; redirect spells."""
    from . import battle
    try:
        e = battle.read(c)
    except Exception:                                    # noqa: BLE001
        e = {}
    o = (c.oracle or "").lower()
    out = set()
    if any(e.get(k) for k in _RAMP_KEYS) or re.search(r"(?<!this )spells?\b[^.]*\bcosts? \{[^}]+\} less|"
                                                       r"\{t\}: add (one|two|three|four|five|x|\w+) mana|\{t\}: add \{", o):
        out.add("ramp")
    if any(e.get(k) for k in _CARDS_KEYS) or re.search(r"exile the top [^.]*cards? of your library[^.]*\. (until end of turn, )?you may (play|cast)|"
                                                     r"look at the top \w+ cards of your library[^.]*put (up to )?(two|three|\w+) [^.]*onto the battlefield", o):
        out.add("card advantage")
    if any(e.get(k) for k in _CHEAT_KEYS) or e.get("top_to_battlefield") or (e.get("gear") and "haste" in e["gear"].get("grants", ())):
        out.add("enabler")
    if any(e.get(k) for k in _DAMAGE_KEYS) or e.get("double strike") or (c.is_type("creature") and (c.power or 0) >= 6) or \
            re.search(r"creatures you control get \+\d+/\+\d+", o):
        out.add("threat")
    if re.search(r"gain control of (up to one )?target creature[^.]*until end of turn|for each opponent, gain control", o):
        out.add("steal")
    if re.search(r"chooses? a permanent they control at random and sacrifices it|change the target of target spell or ability", o):
        out.add("interaction")
    if re.search(r"\b(has|have|gains?)\b[^.]*\b(hexproof|shroud|indestructible)\b|can't be sacrificed", o):
        out.add("protection")
    if re.search(r"search your library for (a|an|up to \w+) (?!basic )[^.]*land cards?", o):
        out.add("tutor")                                 # land tutors (Expedition Map, Crop Rotation)
    if re.search(r"\buntap (target|enchanted|another target|up to one target|a|all|each)\b[^.]*\b(creature|land|artifact|permanent)s?\b|"
                 r"adds? an additional|tap an untapped creature you control: untap", o):
        out.add("ramp")
    if re.search(r"as though (it|they|those creatures) had haste|has all activated abilities|copy target activated", o):
        out.add("enabler")
    if re.search(r"you take the initiative|you become the monarch", o):
        out.add("card advantage")
    if re.search(r"(?:^|\n)\s*sacrifice (another|a|an) [^:.]*:", o):
        out.add("sac outlet")
    if re.search(r"loses all abilities|exile target spell|counter target", o):
        out.add("interaction")
    if re.search(r"can't cast (more than one|additional)|can't cast spells from anywhere|would search a library|while they're searching|"
                 r"(spells|abilities) (your opponents cast |cast by your opponents )?[^.]*cost \{\d\} more|"
                 r"(players|opponents|each player|each opponent) can't (cast|untap|search|draw more)|don't untap during|skip (their|your) untap", o):
        out.add("stax")
    if re.search(r"enters with (a|one|two|three|four|x|\w+) [^.]*counters?|put (a|one|two|x) \+1/\+1 counters? on (~|this creature|it)\b|"
                 r"\bproliferate\b|\bendures? \w+", o):
        out.add("counters")
    return out


def effective_mv(v, c) -> float:
    """What the card really costs in this deck: the commander's warp cost, or nothing extra for a big payoff
    in a deck built to cheat things in (Sneak Attack, Monolith, warp)."""
    from . import battle
    grants = getattr(v, "_grants", None)
    if grants is None:
        grants = []                                      # warp the commander gives (Tannuk: artifacts and red creatures for 3)
        for cc in getattr(v, "cmd_cards", ()):
            g = battle.read(cc).get("grant_warp") if cc else None
            if g:
                grants.append(g)
        v._grants = grants
    m = c.mv
    tl = (c.type_line or "").lower()
    col = {"red": "R", "blue": "U", "black": "B", "white": "W", "green": "G"}
    for g in grants:
        for k in g["kinds"]:
            ws = [w for w in k.split() if w != "card"]
            if all((col[w] in (c.colors or ())) if w in col else (w in tl) for w in ws):
                m = min(m, g["cost"])
    if "cheat" in v.themes and v.hits.get(c.name, {}).get("cheat") in ("payoff", "both"):
        m = min(m, 4)
    return m


# --------------------------------------------------------------------------- cuts
def cut_scores(v: DeckView, coplay: CoPlay | None = None, values: dict | None = None,
               protect: set[str] | None = None, edh: dict | None = None, use_model: bool = True) -> list[dict]:
    """Every nonland card, least useful to this list first. `values` = simulator leave-one-out deltas if known."""
    from .suggest import bracket_norms, role_tags
    norms = bracket_norms().get(str(v.bracket or 3)) or {}
    deck_names = list(v.cards) + v.commanders
    out = []
    keep = {}
    if use_model:
        try:
            from . import cutnet
            keep = cutnet.keep_scores(v, "commander" if v.commanders else "60", coplay, VECS)
        except Exception as e:                           # noqa: BLE001  no numpy / no model: the formula alone
            print(f"(cut model unavailable: {type(e).__name__}: {e})")
            keep = {}

    def eff_mv(c):
        return effective_mv(v, c)
    for c, q in v.nonland:
        if protect and c.name in protect:
            continue                                     # a piece of one of the deck's winning lines
        h = v.hits.get(c.name, {})
        on_plan = [t for t in v.themes if t in h]
        roles = role_tags(c)
        protected = [r for r in roles if v.roles[r] <= (norms.get(r) or {}).get("low", 0)]
        roles = roles | plan_roles(c)
        co = coplay.lift(c.name, [n for n in deck_names if n != c.name]) if coplay else 0.0
        pop = -math.log(c.edhrec_rank or 30000) / 4 + 2.5 if c.edhrec_rank else -0.5
        inc = ((edh or {}).get(c.name) or {}).get("inclusion", 0.0)
        em = eff_mv(c)
        s = 0.6 * len(on_plan) + 1.2 * len(roles) + 1.4 * co - 0.2 * max(0, em - 4) + 0.8 * pop + 3.0 * inc
        if c.game_changer:
            s += 1.0
        interaction = bool(roles & {"removal", "counterspell", "board wipe", "protection"})
        if values and c.name in values and not interaction:
            s += -6 * values[c.name]                     # value < 0 means the deck is worse without it
        why = []
        if not on_plan and v.themes:
            why.append("does nothing for the deck's themes")
        if edh and inc < 0.05:
            why.append("rarely played with this commander")
        if em >= 6:
            why.append(f"costs {c.mv:g}")
        if interaction:
            why.append("interaction: a goldfish can't value it, so it's judged by fit")
        if not roles:
            why.append("fills no role")
        else:
            extra = sorted(plan_roles(c) - role_tags(c))
            if extra and not on_plan:
                why.append("does: " + ", ".join(extra))
        out.append({"name": c.name, "score": round(s, 3), "keep_for": protected, "why": why, "mv": c.mv, "type": c.type_line,
                    "experts": keep[c.name]["experts"] if keep.get(c.name) else None,
                    "text": re.sub(r"\s+", " ", (c.oracle or ""))[:200]})
    if keep:                                             # trained theme experts + this formula (goldfish/cutnet.py)
        from .cutnet import with_formula
        both = [x for x in out if x["name"] in keep]
        for x, s2 in zip(both, with_formula([keep[x["name"]]["score"] for x in both], [x["score"] for x in both])):
            x["score"] = round(s2, 3)
    out.sort(key=lambda x: x["score"])
    return out


# --------------------------------------------------------------------------- the model's jobs
SYSTEM = ("You are a Magic: The Gathering Commander deckbuilder. Answer only with one JSON object. Recommend only cards "
          "from the list you are given, and judge them by how they fit this exact deck, not by popularity.")


def _deck_lines(v: DeckView) -> str:
    s = v.summary()
    th = "; ".join(f"{theme_label(t['theme'])} ({t['enablers']} enablers, {t['payoffs']} payoffs"
                   + (", commander" if t["commander"] else "") + ")" for t in s["themes"]) or "none clear"
    roles = ", ".join(f"{k} {n}" for k, n in sorted(s["roles"].items()))
    return (f"Commander: {' + '.join(s['commanders'])} ({s['colors']}). Bracket {s['bracket'] or '?'}. Lands {s['lands']}. "
            f"Curve {s['curve']}. Themes: {th}. Roles: {roles}.")


def rank_prompt(v: DeckView, gap: dict, cands: list[dict], pick: int = 5) -> dict:
    lines = "\n".join(f"- {c['name']} | {c['mv']:g} mana | {c['type']} | {c['text']}" for c in cands)
    deck = ", ".join(sorted(v.cards))
    user = (f"{_deck_lines(v)}\nGap: {gap['why']} (needs about {gap['need']}).\nDeck list: {deck}\n\nCandidates:\n{lines}\n\n"
            f"Pick the {pick} candidates that best fill this gap in THIS deck. Reply "
            '{"picks": [{"card": "<exact name>", "why": "<one short reason tied to this deck>"}]}')
    return {"system": SYSTEM, "user": user}


def gap_prompt(v: DeckView, gaps: list[dict]) -> dict:
    lines = "\n".join(f"- {g['id']}: {g['why']}" for g in gaps)
    user = (f"{_deck_lines(v)}\nDeck list: {', '.join(sorted(v.cards))}\n\nPossible gaps:\n{lines}\n\n"
            'Which gaps matter most for this deck? Reply {"order": ["<gap id>", ...]} most important first.')
    return {"system": SYSTEM, "user": user}


def cut_prompt(v: DeckView, cuts: list[dict], pick: int = 5) -> dict:
    lines = "\n".join(f"- {c['name']} | {c['mv']:g} mana | {c['type']} | {c['text']}" for c in cuts)
    user = (f"{_deck_lines(v)}\n\nThese are the cards the numbers rate lowest:\n{lines}\n\n"
            f"Pick the {pick} this deck should cut. Keep cards its plan relies on. Reply "
            '{"cuts": [{"card": "<exact name>", "why": "<one short reason>"}]}')
    return {"system": SYSTEM, "user": user}


COUNT_ROLES = ["removal", "board wipe", "counterspell", "protection", "ramp", "draw", "tutor", "recursion", "lands"]


def counts_prompt(v: DeckView, bracket: int, hide_roles: bool = False) -> dict:
    lines = _deck_lines(v)
    if hide_roles:
        lines = re.sub(r" Roles: [^.]*\.", "", lines)
        lines = re.sub(r" Lands \d+\.", "", lines)
    user = (f"{lines}\n\nFor this deck at bracket {bracket}, how many of each should it run? Reply "
            '{"removal": n, "board wipe": n, "counterspell": n, "protection": n, "ramp": n, "draw": n, "tutor": n, "recursion": n, "lands": n}')
    return {"system": SYSTEM, "user": user}


def mull_prompt(v: DeckView, hand: list[str], on_play: bool = True) -> dict:
    db = v.db
    lines = "\n".join(f"- {n} | {db.get(n).type_line} | {db.get(n).mana_cost or 'no cost'}" for n in hand if db.get(n))
    user = (f"{_deck_lines(v)}\nOpening hand ({'on the play' if on_play else 'on the draw'}):\n{lines}\n\n"
            'Keep or mulligan, for winning as fast as possible? Reply {"keep": true or false, "why": "<one sentence>"}')
    return {"system": SYSTEM, "user": user}


def explain_prompt(v: DeckView, lines: list[dict], speed: dict | None = None) -> dict:
    ls = "\n".join(f"- {round(100 * l.get('share', 0))}% of wins: {' + '.join(l.get('cards', []))} ({l.get('route', '')})" for l in lines)
    sp = f" Median win turn {speed.get('median')}, {round(100 * speed.get('t8', 0))}% by turn 8." if speed else ""
    user = (f"{_deck_lines(v)}{sp}\nWinning lines the simulator found:\n{ls}\n\n"
            "Explain in 2-4 plain sentences how this deck wins. Name only cards listed above. Reply {\"text\": \"...\"}")
    return {"system": SYSTEM, "user": user}


def _json(text: str) -> dict | None:
    text = re.sub(r"<think>[\s\S]*?</think>", "", text or "")
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except ValueError:
        try:
            return json.loads(re.sub(r",\s*([}\]])", r"\1", m.group(0)))
        except ValueError:
            return None


def parse_picks(text: str, allowed: list[str], key: str = "picks") -> list[dict]:
    """Model picks, kept only if they are on the shortlist (exact or case-insensitive)."""
    d = _json(text) or {}
    by_low = {a.lower(): a for a in allowed}
    out, seen = [], set()
    for p in d.get(key) or []:
        name = p.get("card") if isinstance(p, dict) else p
        real = by_low.get(str(name or "").lower().strip())
        if real and real not in seen:
            seen.add(real)
            out.append({"card": real, "why": (p.get("why") if isinstance(p, dict) else "") or ""})
    return out


def parse_order(text: str, ids: list[str]) -> list[str]:
    d = _json(text) or {}
    got = [i for i in d.get("order") or [] if i in ids]
    return list(dict.fromkeys(got + ids))


def parse_counts(text: str) -> dict | None:
    d = _json(text)
    if not isinstance(d, dict):
        return None
    out = {}
    for r in COUNT_ROLES:
        try:
            out[r] = max(0, min(60, float(d.get(r))))
        except (TypeError, ValueError):
            return None
    return out


def parse_keep(text: str) -> bool | None:
    d = _json(text)
    if isinstance(d, dict) and isinstance(d.get("keep"), bool):
        return d["keep"]
    return None


def faithful(text: str, v: DeckView, lines: list[dict]) -> dict:
    """Does an explanation name only real deck cards, and only pair cards that win together?"""
    names = set(v.cards) | set(v.commanders)
    low = (text or "").lower()
    named = [n for n in names if len(n) > 3 and n.split(" // ")[0].lower() in low]
    line_sets = [set(l.get("cards", [])) for l in lines]
    sentences = [x for x in re.split(r"(?<=[.!?;])\s+|;\s*", text or "") if x.strip()]
    bad_pairs = 0
    for s in sentences:
        in_s = [n for n in named if n.split(" // ")[0].lower() in s.lower()]
        if len(in_s) >= 2 and not any(set(in_s) <= ls | set(v.commanders) for ls in line_sets):
            bad_pairs += 1
    # capitalised multi-word phrases that look like card names but aren't in the deck
    phantom = [p for p in re.findall(r"\b([A-Z][a-z']+(?:,? (?:of|the|[A-Z][a-z']+))+)", text or "")
               if not any(p.lower() in n.lower() for n in names) and len(p.split()) >= 2]
    used = set(named)
    covered = sum(1 for ls in line_sets[:3] if ls & used) / max(1, min(3, len(line_sets)))
    return {"named": len(named), "bad_pairs": bad_pairs, "phantom": phantom, "covers_top_lines": round(covered, 2),
            "ok": bad_pairs == 0 and not phantom}


def template_explain(v: DeckView, lines: list[dict], speed: dict | None = None) -> str:
    """The no-model explanation (also the baseline the model must beat)."""
    if not lines:
        return "The simulator found no reliable winning line."
    parts = []
    for i, l in enumerate(lines[:3]):
        cards = " and ".join(l.get("cards", [])[:3]) or "combat damage"
        lead = "Most wins come from" if i == 0 else "Next is"
        parts.append(f"{lead} {cards} ({round(100 * l.get('share', 0))}% of wins).")
    sp = f" It usually wins around turn {speed['median']}." if speed and speed.get("median") else ""
    return " ".join(parts) + sp


# --------------------------------------------------------------------------- finding candidates live (web page)
_SCRY_THEME = {
    ("tokens", "payoff"): '(o:"creatures you control get" or o:"whenever a creature you control enters" or o:"tokens you control" or o:"for each creature you control")',
    ("tokens", "enabler"): 'o:/create (a|an|two|three|x) .*creature tokens?/',
    ("counters", "payoff"): '(o:"+1/+1 counter on it" or o:"with a +1/+1 counter" or o:"counters are put" or o:proliferate or o:"double the number")',
    ("counters", "enabler"): '(o:"+1/+1 counter" or o:proliferate)',
    ("sacrifice", "payoff"): '(o:"whenever a creature you control dies" or o:"whenever another creature dies" or o:"whenever you sacrifice" or o:"whenever a creature dies")',
    ("sacrifice", "enabler"): 'o:/sacrifice (a|another) (creature|artifact|permanent)/',
    ("graveyard", "payoff"): '(o:"from your graveyard" or kw:flashback or kw:escape or kw:unearth or o:"cards in your graveyard")',
    ("graveyard", "enabler"): '(o:mill or kw:surveil or o:"discard a card")',
    ("spells", "payoff"): '(o:"whenever you cast an instant or sorcery" or o:"whenever you cast a noncreature" or kw:magecraft or kw:prowess)',
    ("artifacts", "payoff"): '(o:"whenever an artifact you control enters" or o:"for each artifact you control" or o:"artifacts you control" or kw:improvise or kw:affinity)',
    ("artifacts", "enabler"): '(t:artifact or o:"create a treasure" or o:"create a clue")',
    ("enchantments", "payoff"): '(o:"whenever you cast an enchantment" or kw:constellation or o:"for each enchantment you control" or o:"whenever an enchantment")',
    ("landfall", "payoff"): '(kw:landfall or o:"whenever a land you control enters" or o:"whenever a land enters")',
    ("landfall", "enabler"): '(o:"additional land" or o:"onto the battlefield" o:land or o:"play lands from")',
    ("lifegain", "payoff"): '(o:"whenever you gain life" or o:"life you gained")',
    ("lifegain", "enabler"): '(o:"you gain" or kw:lifelink)',
    ("draw", "payoff"): '(o:"whenever you draw a card" or o:"whenever you draw your second card")',
    ("blink", "payoff"): 'o:"when ~ enters" t:creature',
    ("blink", "enabler"): '(o:"then return it to the battlefield" or o:"return it to the battlefield" or o:"return that card to the battlefield")',
    ("cheat", "payoff"): '(t:creature mv>=6 (o:"when ~ enters" or o:"whenever ~ attacks" or kw:annihilator or kw:trample))',
    ("cheat", "enabler"): '(o:"from your hand onto the battlefield" or kw:warp or o:"creature spells you cast cost" or o:"rather than pay the mana cost for" or (o:"without paying" o:creature))',
    ("voltron", "payoff"): '(o:"equipped creature" or o:"enchanted creature" or o:"whenever ~ attacks")',
    ("voltron", "enabler"): '(t:equipment or (t:aura o:"enchanted creature gets"))',
}
_SCRY_ROLE = {"removal": "otag:removal", "ramp": "otag:ramp -t:land", "draw": "otag:card-advantage", "board wipe": "otag:board-wipe",
              "counterspell": "otag:counterspell", "tutor": "otag:tutor", "recursion": 'o:"from your graveyard to your hand"',
              "protection": '(o:"gains hexproof" or o:"gain hexproof" or o:"gains indestructible" or o:"gain indestructible" or o:"have hexproof" or o:"have indestructible")'}


def scryfall_query(gap: dict, v: DeckView, budget: float | None = None) -> str:
    ci = "".join(sorted(v.ci & set("WUBRG"), key="WUBRG".index)) or "c"
    base = f"id<={ci} f:commander -t:basic"
    if budget:
        base += f" usd<={budget:g}"
    k = gap.get("theme") or ""
    if gap["kind"] in ("payoff", "enabler", "cheap"):
        if k.startswith("tribe:"):
            t = k[6:]
            q = f"(t:{t} or o:{_plural(t)} or o:{t})" if gap["kind"] != "payoff" else f"(o:{_plural(t)} or o:\"chosen type\")"
        else:
            q = _SCRY_THEME.get((k, "enabler" if gap["kind"] == "enabler" else "payoff")) or _SCRY_THEME.get((k, "payoff"), "")
        if gap["kind"] == "cheap":
            q += " mv<=2"
        return f"{q} {base}"
    if gap["kind"] == "role":
        return f"{_SCRY_ROLE.get(gap['role'], '')} {base}"
    if gap["kind"] == "lands":
        return f"t:land -t:basic {base}"
    if gap["kind"] == "fixing":
        return f"(t:land produces:{gap['color'].lower()} or (otag:ramp produces:{gap['color'].lower()})) {base}"
    return base


def advise(v: DeckView, db, edh: dict | None = None, coplay: CoPlay | None = None, budget: float | None = None,
           search=None, gaps_n: int = 5, per_gap: int = 8, nogc: bool = False, protect: set[str] | None = None,
           values: dict | None = None, request: dict | None = None) -> dict:
    """Gaps, ranked fills for each (with the model's prompt), and cut candidates, for the web page.

    `request` = goldfish.intent settings: focus themes become gaps of their own, dropped themes and
    avoided categories are kept out of the fills and their cards in the deck are listed to cut."""
    req = request or {}
    avoid, drop, focus = set(req.get("avoid") or ()), set(req.get("drop") or ()), list(req.get("focus") or ())
    gaps = [g for g in find_gaps(v) if g.get("theme") not in drop]
    lead = [{"id": f"focus:{k}", "kind": "focus", "theme": k, "need": 4, "weight": 99,
             "why": f"you asked for more {theme_label(k)}"} for k in focus]
    gaps = (lead + [g for g in gaps if g.get("theme") not in focus])[:max(gaps_n, len(lead))]
    room = 0 if nogc else gc_room_for(v)
    deck_names = list(v.cards) + v.commanders
    out = []
    for g in gaps:
        pool = {}
        for n in (edh or {}):
            c = db.get(n)
            if c:
                pool[c.name] = c
        if coplay:
            for n in coplay.top(deck_names, 200):
                c = db.get(n)
                if c:
                    pool[c.name] = c
        if search:
            try:
                for c in search(scryfall_query(g, v, budget)):
                    pool[c.name] = c
            except Exception:                                    # noqa: BLE001  offline: use what we have
                pass
        ranked = []
        for c in pool.values():
            if fits(c, g, v) and not legal_for(c, v, budget, room) and not (avoid and avoided(c) & avoid) and works_with(c, v)[0]:
                if drop and set(theme_hits(c, v.tribe)) & drop and not set(theme_hits(c, v.tribe)) & (set(v.themes) - drop):
                    continue
                ranked.append(_score(c, g, v, coplay, deck_names, edh))
        ranked.sort(key=lambda x: -x["score"])
        top = ranked[: max(per_gap, 14)]
        for x in top:
            x.pop("f", None)
            x["game_changer"] = bool(getattr(db.get(x["name"]), "game_changer", False))
        out.append({**g, "label": theme_label(g["theme"]) if g.get("theme") else ROLE_LABEL.get(g.get("role"), g["kind"]),
                    "cards": top[:per_gap], "prompt": rank_prompt(v, g, top, pick=min(5, len(top))), "allowed": [x["name"] for x in top]})
    cuts = cut_scores(v, coplay, values=values, protect=protect, edh=edh)[:12]
    against = against_request(v, avoid, drop, protect if "combos" in avoid else None)
    return {"summary": v.summary(), "gaps": out, "cuts": cuts[:8], "cut_prompt": cut_prompt(v, cuts, pick=5),
            "cut_allowed": [c["name"] for c in cuts], "gap_prompt": gap_prompt(v, gaps) if len(gaps) > 1 else None,
            "gap_ids": [g["id"] for g in gaps], "against": against,
            "cheaper": cheaper_swaps(v, db, budget, pool_names=list(edh or {}) + (coplay.top(deck_names, 300) if coplay else []),
                                     avoid=avoid) if budget else []}


# --------------------------------------------------------------------------- what the player asked to avoid
AVOID_RX = {
    "stax": r"(players|opponents|each player|each opponent) can't (cast|untap|search|draw more)|don't untap during|"
            r"(spells|abilities) (your opponents cast )?cost \{\d\} more|enter(s)? (the battlefield )?tapped\b(?!.*you control)|"
            r"can't cast more than one spell|skip (their|your) untap",
    "extra_turns": r"extra turn",
    "mld": r"destroy all (nonbasic )?lands|each player sacrifices (all|[a-z]+) lands|destroy all (artifacts, creatures, and )?lands|"
           r"lands don't untap",
}
AVOID_ROLES = {"tutors": "tutor", "counterspells": "counterspell", "board_wipes": "board wipe"}


def avoided(c) -> set[str]:
    """Which of goldfish.intent.AVOID's categories a card falls in (combos are judged by the simulator's lines)."""
    t = text_of(c)
    out = {k for k, rx in AVOID_RX.items() if re.search(rx, t)}
    r = roles_of(c)
    out |= {k for k, role in AVOID_ROLES.items() if role in r}
    if "tutors" in out and re.search(r"search your library for (a|an|up to (one|two)) (basic )?(land|forest|island|swamp|mountain|plains)", t) \
            and not re.search(r"search your library for (a|an) (card|creature|instant|sorcery|artifact|enchantment)", t):
        out.discard("tutors")
    return out


def against_request(v: DeckView, avoid: set, drop: set, combo_pieces: set | None = None) -> list[dict]:
    out = []
    for c, q in v.nonland:
        if c.name in v.commanders:
            continue
        why = sorted(avoided(c) & avoid)
        lab = {"stax": "stax", "tutors": "a tutor", "extra_turns": "extra turns", "mld": "land destruction",
               "counterspells": "a counterspell", "board_wipes": "a board wipe"}
        reasons = [lab[w] for w in why]
        if combo_pieces and c.name in combo_pieces and "combos" in avoid:
            reasons.append("part of a winning combo line")
        h = set(v.hits.get(c.name, {}))
        if drop and h & drop and not h & (set(v.themes) - drop):
            reasons.append("only helps " + " / ".join(theme_label(t) for t in sorted(h & drop)))
        if reasons:
            out.append({"name": c.name, "why": reasons, "mv": c.mv, "type": c.type_line})
    return out


def cheaper_swaps(v: DeckView, db, budget: float, pool_names: list[str], avoid: set | None = None, k: int = 3) -> list[dict]:
    """Cards over the price cap, each with the most similar cards (data/cardvec.json) under it that do the same job."""
    out = []
    pricey = [c for c, q in v.nonland if c.price and c.price > budget and c.name not in v.commanders]
    if not pricey:
        return out
    names = set(pool_names)
    if VECS is not None:
        for c in pricey:
            names.update(VECS.neighbours(c.name, 25))
    if hasattr(db, "ensure"):
        try:
            db.ensure(sorted(names), prices=True)
        except Exception:                                        # noqa: BLE001
            pass
    cands = [db.get(n) for n in names]
    cands = [c for c in cands if c and not c.is_land and c.price and c.price <= budget and c.name not in v.cards
             and set(c.color_identity) <= v.ci and (c.legalities or {}).get("commander", "legal") == "legal"
             and not (avoid and avoided(c) & avoid)]
    def kind(x):
        t = (x.type_line or "").lower()
        if "creature" in t:
            return "creature"
        if "instant" in t or "sorcery" in t:
            return "spell"
        for k in ("planeswalker", "artifact", "enchantment", "battle"):
            if k in t:
                return k
        return t
    for c in sorted(pricey, key=lambda c: -c.price):
        if avoid and avoided(c) & avoid:
            continue                                     # already listed as against the request
        roles = roles_of(c)
        scored = []
        for d in cands:
            if kind(d) != kind(c) or not roles <= roles_of(d):
                continue                                 # same kind of card, and it does every job this one does
            sim = VECS.pair(c.name, d.name) if VECS is not None else 0.0
            if VECS is not None and sim < 0.2:
                continue
            scored.append((sim - 0.15 * abs((d.mv or 0) - (c.mv or 0)), d))
        scored.sort(key=lambda x: -x[0])
        if scored:
            out.append({"name": c.name, "price": c.price,
                        "options": [{"name": d.name, "price": d.price, "mv": d.mv, "type": d.type_line} for _, d in scored[:k]]})
        if len(out) >= 10:
            break
    return out
