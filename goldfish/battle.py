"""What a card does for the beatdown, read from its text.

Every EDHREC strategy ends in one of a handful of ways to take players out: combat damage (bigger,
wider, more often, double strike), commander damage, poison, milling, burn and drains, or an
alternate-win card. This module turns card text into effects the damage race in sim.py plays out:

  tokens      creature tokens made now (cast or enters), each turn, on attack, on landfall, per spell
  anthem      static +N/+N to creatures you control (all, tokens, a type, other creatures)
  scale       this creature gets +1/+N for each X / its power is the number of X
  pump        one-shot team pump before combat (Overrun; Craterhoof: +1/+1 for each creature)
  gear        equipment and auras: +N/+N (and double strike, infect, haste) on the best attacker
  counters    +1/+1 counters: enters with N (X), each turn / attack / landfall, on each creature
  doublers    token doublers, counter doublers, damage doublers (Fiery Emancipation, Torbran)
  double strike, extra combats, extra turns, haste for the team, exalted
  poison      infect, toxic, poisonous, proliferate
  mill        opponents mill N now / each turn / on landfall, mill doublers (Bruvac)
  cheat       put a creature onto the battlefield from hand or graveyard (Sneak Attack, Reanimate)
  toughness   creatures deal combat damage equal to toughness (Doran, Arcades)
  pinger      {T}: deal N damage
  lifegain    life gained per creature entering / lifelink, and payoffs that turn it into damage
  death       "whenever a creature dies, each opponent loses N" and Goblin Bombardment outlets
  storm       storm spells that deal damage, drain or mill per copy
  slug        punishers on opponents' upkeeps (Sulfuric Vortex, curses)
"""

from __future__ import annotations

import os
import re
from functools import lru_cache

NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
       "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "thirteen": 13, "twenty": 20, "x": -1}
X_GUESS = 3            # what X means when it's chosen when casting and nothing else says (Secure the Wastes)
TYPES = ("creature", "artifact", "enchantment", "land", "planeswalker", "instant", "sorcery")


_IRREG = {"elves": "elf", "dwarves": "dwarf", "wolves": "wolf", "werewolves": "werewolf", "fungi": "fungus",
          "mice": "mouse", "octopi": "octopus", "allies": "ally", "faeries": "faerie", "zombies": "zombie",
          "sphinxes": "sphinx", "foxes": "fox", "oxen": "ox", "wolfs": "wolf", "elve": "elf", "dwarve": "dwarf",
          "wolve": "wolf", "werewolve": "werewolf", "ally": "ally", "allie": "ally", "sphinxe": "sphinx", "foxe": "fox"}


def singular(w: str) -> str:
    """'elves' -> 'elf', 'goblins' -> 'goblin', 'merfolk' -> 'merfolk'."""
    w = w.strip()
    if w in _IRREG:
        return _IRREG[w]
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith("s") and not w.endswith("ss") and w not in ("merfolk",):
        w = w[:-1]
    return _IRREG.get(w, w)


def num(w: str | None, x: int = X_GUESS) -> int:
    if w is None:
        return 0
    w = w.strip()
    if w.isdigit():
        return int(w)
    n = NUM.get(w, 0)
    return x if n == -1 else n


def text(c) -> str:
    """Lower-case Oracle text with reminder text dropped and the card's own name as ~."""
    if c is None:
        return ""
    o = re.sub(r"\([^)]*\)", "", (c.oracle or "").lower().replace("\n", " \n "))
    front = c.name.split(" // ")[0].lower()
    o = o.replace(c.name.lower(), "~").replace(front, "~")
    if "," in c.name and "legendary" in c.type_line.lower():
        o = re.sub(r"\b" + re.escape(front.split(",")[0]) + r"\b", "~", o)
    o = re.sub(r"\bthis (creature|artifact|enchantment|permanent|card|spell|land|equipment|aura|vehicle)\b", "~", o)
    return o


_PT = r"(\d+|x)/(\d+|x)"
_COUNT = r"(a|an|one|two|three|four|five|six|seven|eight|ten|x|that many|\d+)"
_TOK = _COUNT + r"(?: tapped)? (?:(?:legendary|snow|colorless|white|blue|black|red|green|[a-z]+ and [a-z]+|[a-z]+, [a-z]+, and [a-z]+) )*" + _PT + r"([^.]*?)creature tokens?"


def _token_specs(seg: str, xval: int = X_GUESS) -> list[tuple[int, float, float, dict]]:
    """'create two 1/1 white soldier creature tokens with flying' -> [(2, 1, 1, {...})]."""
    out = []
    theirs = r"(its controller|that player|their controller|its owner|target opponent|each opponent|they|that creature's controller|defending player|target player) creates?$"
    for m in re.finditer(r"creates? " + _TOK + r"([^.]*)", seg):
        if re.search(theirs, seg[max(0, m.start() - 40): m.start() + 7]) and not re.search(r"\byou\b[^.]*$", seg[max(0, m.start() - 12): m.start()]):
            continue
        cnt = m.group(1)
        n = xval if cnt in ("x", "that many") else num(cnt)
        p = xval if m.group(2) == "x" else float(m.group(2))
        tg = xval if m.group(3) == "x" else float(m.group(3))
        tail = m.group(4) + " " + m.group(5)
        flags = {"haste": "haste" in tail, "infect": "infect" in tail, "double strike": "double strike" in tail,
                 "types": m.group(4).strip()}
        fe = re.match(r"[^.]*? for each ([a-z ]+?) (you control|on the battlefield|in your graveyard)", m.group(5))
        if fe:
            n, flags["x"] = -1, _kindword(fe.group(1), fe.group(2))
        out.append((n, p, tg, flags))
    # "create a token that's a copy of" / "create a token copy" count as one creature of unknown size
    for m in re.finditer(r"(?<!controller )(?<!player )creates? a number of " + _PT + r"[^.]*?creature tokens? equal to the number of ([a-z ]+?(?: you control named ~)?)(?: you control| on the battlefield|$|\.)", seg):
        out.append((-1, float(m.group(1)) if m.group(1) != "x" else xval, float(m.group(2)) if m.group(2) != "x" else xval,
                    {"x": _kindword(m.group(3), "")}))
    for m in re.finditer(r"creates? (a|two|x|that many) tokens? (that's a copy|that are copies) of (target |another |a |each )?(creature|~)", seg):
        out.append((num(m.group(1)), 3.0, 3.0, {"copy": True}))
    return out


def _x_count(seg: str) -> str | None:
    """'where x is the number of creatures you control' -> 'creature'."""
    m = re.search(r"(?:x is|equal to) the number of ([a-z]+)(?: cards)? (you control|on the battlefield|in your graveyard|in your hand|opponents you have|you have)", seg)
    if m:
        k = singular(m.group(1))
        if m.group(2) == "in your graveyard":
            return "graveyard"
        if m.group(2) == "in your hand" or k == "card" and "hand" in m.group(2):
            return "hand"
        if k in ("opponent",):
            return "opponents"
        return k
    if re.search(r"x is the number of opponents|for each opponent", seg):
        return "opponents"
    return None


def _sentences(o: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.\n])\s+", o) if s.strip()]


def _abilities(o: str) -> list[list[str]]:
    """Sentences grouped by ability (one per line of rules text)."""
    return [_sentences(line) for line in o.split("\n") if line.strip()]


TRIGGERS = [
    ("upkeep", r"at the beginning of (your|each) upkeep"),
    ("end", r"at the beginning of (your|each) end step|at the beginning of the end step"),
    ("combat", r"at the beginning of (combat on your turn|each combat|your combat)"),
    ("hit", r"deals? combat damage to (a player|an opponent|that player|one or more players|a player or battle)"),
    ("attack", r"whenever (~|a creature you control|one or more creatures you control|you) attacks?|whenever ~ attacks|whenever (a|another) [a-z]+ you control attacks"),
    ("landfall", r"landfall|whenever a land (you control )?enters( the battlefield)?( under your control)?"),
    ("cast", r"whenever you cast (a|an|your first) ([a-z ]+? )?spell"),
    ("creature_etb", r"whenever (a|another) (nontoken )?creature (you control )?enters"),
    ("death", r"whenever (a|another) (nontoken )?creature (you control )?dies|whenever (a|another) creature you control dies"),
    ("lifegain", r"whenever you gain life"),
    ("activated", r"\{t\}(, [^:]+)?:"),
]


def trigger_of(s: str) -> str | None:
    for name, pat in TRIGGERS:
        if re.search(pat, s):
            return name
    return None


@lru_cache(maxsize=20000)
def _read(name, type_line, oracle, power, toughness, keywords, mana_cost, mv) -> dict:
    class _C:
        pass
    c = _C()
    c.name, c.type_line, c.oracle = name, type_line, oracle
    o = text(c)
    t = type_line.lower()
    front = t.split(" // ")[0]
    kw = {k.lower() for k in keywords}
    is_creature = "creature" in front
    oneshot = "instant" in front or "sorcery" in front
    e: dict = {}
    sents = _sentences(o)

    # ---------------------------------------------------------------- keywords on the card itself
    m = re.search(r"\bcrew (\d+)", o)
    if "vehicle" in front and m:
        e["crew"] = int(m.group(1))
    if "cascade" in kw:
        e["cascade"] = max(1, len(re.findall(r"(?:^|\n|, )\s*cascade\b", o)))
    m = re.search(r"\bdiscover (\d+|x)", o)
    if m:
        e["discover"] = X_GUESS if m.group(1) == "x" else int(m.group(1))
    m = re.search(r"([a-z]+) spells you cast have cascade", o)
    if m:
        e["grant_cascade"] = singular(m.group(1))
    if re.search(r"you become the monarch", o):
        e["monarch"] = True
    if re.search(r"you take the initiative", o):
        e["initiative"] = True                         # venture into the Undercity now and every upkeep
    m = re.search(r"earthbend (\d+|x)", o)
    if m:
        n = X_GUESS if m.group(1) == "x" else int(m.group(1))
        e.setdefault("tokens", []).append(("now", 1, float(n), float(n), {"haste": True, "types": "land"}))
    if is_creature:
        for k in ("haste", "double strike", "infect", "lifelink", "trample"):
            if k in kw:
                e[k] = True
        m = re.search(r"\btoxic (\d+)", o)
        if m:
            e["toxic"] = int(m.group(1))
        m = re.search(r"\bpoisonous (\d+)", o)
        if m:
            e["toxic"] = max(e.get("toxic", 0), int(m.group(1)))
        if "exalted" in kw:
            e["exalted"] = 1
        if "prowess" in kw:
            e.setdefault("self_pump", []).append(("cast_noncreature", 1))
        if "defender" in kw:
            e["defender"] = True
        if "annihilator" in kw:
            pass
    elif "exalted" in kw:
        e["exalted"] = 1

    prev = None
    head = ""
    first_of: dict[int, str | None] = {}
    sent_line = []
    for li, ab in enumerate(_abilities(o)):
        for k, x in enumerate(ab):
            sent_line.append((li, k))
    sents = [x for ab in _abilities(o) for x in ab]
    for si, s in enumerate(sents):
        trig = trigger_of(s)
        li, k = sent_line[si]
        if k == 0:
            first_of[li] = trig
            head = s
        elif trig is None and first_of.get(li) in ("hit", "attack", "landfall", "upkeep", "end", "combat", "lifegain") and \
                re.match(r"(each opponent|that player|defending player|target opponent|you|then|if|create|put)", s):
            trig = first_of[li]                           # the rest of a triggered ability
        if trig is None and prev and (s.startswith("•") or s.startswith("choose")):
            trig = prev                                   # modal bullets keep their trigger (Retreat to Kazandu)
        prev = trig if trig else (prev if s.startswith("•") else None)
        # ------------------------------------------------------------ token makers
        specs = _token_specs(s)
        if specs and re.search(r"put x \+1/\+1 counters on it, where x is two plus [^.]*named ~", o):
            specs = [(1, 2.0, 2.0, {"named_bonus": True})]
        if specs:
            xk = _x_count(s)
            if xk:
                specs = [(n if n != X_GUESS else -1, p, tg, dict(f, x=xk)) for n, p, tg, f in specs]
            when = trig
            if when is None:
                if oneshot:
                    when = "now"
                elif re.search(r"when (~|this) enters|^when ~ enters|enters the battlefield", s) or (
                        not trig and re.search(r"^when ", s)):
                    when = "now"
                elif re.search(r"^[+−-]?\d+:|^\[[+−-]?\d+\]", s):          # planeswalker loyalty ability
                    when = "upkeep" if re.match(r"^\+", s) or re.match(r"^\[\+", s) else "now"
                elif re.search(r"^\{[^}]*\}(, )?[^:]*:", s):
                    when = "activated"
            if when == "landfall" and "enters" not in s and "landfall" not in s:
                when = None
            if when == "death" or when == "creature_etb" and "token" in s.split("create")[0]:
                when = None                                   # loops are combos (Spellbook's job)
            if when == "cast":
                mk = re.search(r"whenever you cast (?:a|an|your first) ([a-z ]+? )?spell", s)
                specs = [(n, p, tg, dict(f, spell=(mk.group(1) or "").strip() if mk else "")) for n, p, tg, f in specs]
            if re.search(r"if an opponent (is the monarch|controls more|has more)|if you're not the monarch", s):
                when = None                                   # conditions a goldfish never meets
            if when:
                e.setdefault("tokens", []).extend((when, n, p, tg, f) for n, p, tg, f in specs)
        # ------------------------------------------------------------ anthems and lords
        m = re.search(r"^(other )?([a-z ]*?)(creatures?|tokens?) you control (get|have) \+(\d+|x)/\+(\d+|x)(?! until)", s)
        if m and "until end of turn" not in s and not re.search(r"^(whenever|when|at)", s):
            scope = m.group(2).strip()
            if m.group(3).startswith("token"):
                scope = "token"
            amt = X_GUESS if m.group(5) == "x" else int(m.group(5))
            e.setdefault("anthem", []).append((amt, singular(scope) if scope else "creature", bool(m.group(1))))
        m = re.search(r"^(other )?([a-z]+) creatures (you control )?get \+(\d+)/\+(\d+)", s)
        if m and "anthem" not in e and "until end of turn" not in s and m.group(2) not in ("attacking", "blocking", "tapped", "untapped", "nontoken"):
            e.setdefault("anthem", []).append((int(m.group(4)), singular(m.group(2)), bool(m.group(1))))
        m = re.search(r"^other ([a-z]+) (you control )?get \+(\d+)/\+(\d+)", s)
        if m and "anthem" not in e and "until end of turn" not in s and m.group(1) not in ("creature", "token"):
            e.setdefault("anthem", []).append((int(m.group(3)), singular(m.group(1)), True))
        m = re.search(r"^attacking creatures you control get \+(\d+)/\+(\d+)", s)
        if m:
            e.setdefault("anthem", []).append((int(m.group(1)), "creature", False))
        # ------------------------------------------------------------ scaling creatures (*/*, +1/+1 for each)
        if is_creature:
            m = re.search(r"~'s power (and toughness are each|is) equal to the number of ([a-z ]+?)(?: cards)? (you control|in your graveyard|in all graveyards|on the battlefield|in your hand)", s)
            if m:
                e["scale"] = (1, _kindword(m.group(2), m.group(3)), 0)
            m = re.search(r"^~ gets \+(\d+)/\+(\d+) for each (other )?([a-z ]+?)(?: cards?)? (you control|in your graveyard|on the battlefield(?: named ~)?|in all graveyards)", s)
            if m:
                e["scale"] = (int(m.group(1)), _kindword(m.group(4), m.group(5)), 1 if m.group(3) else 0)
            m = re.search(r"^~ gets \+(\d+)/\+0 for each other ([a-z]+) you control", s)
            if m:
                e["scale"] = (int(m.group(1)), singular(m.group(2)), 1)
        # ------------------------------------------------------------ team pump until end of turn
        m = re.search(r"creatures you control ((?:gain [a-z ,]+? and )?get) \+(\d+|x)/\+(\d+|x)([^.]*)", s)
        if m and "until end of turn" in s and (oneshot or trig in ("attack", "combat") or re.search(r"when ~ enters", s) or "activated" == trig):
            amt = int(m.group(2)) if m.group(2).isdigit() else 0
            xk = re.search(r"\+1/\+1 for each ([a-z]+) you control", s) or re.search(r"where x is the number of ([a-z]+) you control", s)
            m = re.match(r"(.*)", m.group(1) + m.group(4))
            m = type("M", (), {"group": lambda self, i, _t=m.group(1): _t})()
            e.setdefault("pump", []).append({
                "when": "now" if (oneshot or re.search(r"when ~ enters", s)) else trig,
                "amount": amt or (0 if xk else X_GUESS), "each": singular(xk.group(1)) if xk else None,
                "double strike": "double strike" in m.group(4), "infect": "infect" in m.group(4),
                "haste": "haste" in m.group(4)})
        m = re.search(r"creatures you control get \+1/\+1 for each ([a-z]+) you control[^.]*until end of turn", s)
        if m and "pump" not in e:
            e.setdefault("pump", []).append({"when": "now", "amount": 0, "each": singular(m.group(1)),
                                             "double strike": False, "infect": False, "haste": False})
        m = re.search(r"target creature( you control)? gets \+(\d+|x)/\+(\d+|x)([^.]*)until end of turn", s)
        if m and oneshot:
            e["single_pump"] = {"amount": X_GUESS if m.group(2) == "x" else int(m.group(2)),
                                "grants": {k for k in ("double strike", "infect", "trample") if k in s}}
        m = re.search(r"target creature( you control)? gains? (double strike|infect)[^.]*until end of turn", s)
        if m and oneshot:
            e.setdefault("single_pump", {"amount": 0, "grants": set()})["grants"].add(m.group(2))
        m = re.search(r"~ gets \+(\d+)/\+(\d+) until end of turn", s)
        if m and is_creature and trig in ("landfall", "attack", "cast", "creature_etb"):
            if trig == "cast":
                mk = re.search(r"whenever you cast (?:a|an) ([a-z ]+? )?spell", s)
                trig = "cast_" + ((mk.group(1) or "").strip().replace(" ", "_") if mk else "")
            e.setdefault("self_pump", []).append((trig, int(m.group(1))))
        # ------------------------------------------------------------ equipment and auras
        if re.search(r"^(equipped|enchanted) creature (gets|has|gains)", s):
            m = re.search(r"gets \+(\d+|x)/\+(\d+|x)", s)
            gear = e.setdefault("gear", {"power": 0, "grants": set()})
            if m:
                gear["power"] += X_GUESS if m.group(1) == "x" else int(m.group(1))
            m2 = re.search(r"gets \+1/\+1 for each ([a-z ]+?) (you control|in your graveyard|attached)", s)
            if m2:
                gear["each"] = _kindword(m2.group(1), m2.group(2))
            for k in ("double strike", "infect", "haste", "lifelink", "trample", "toxic"):
                if re.search(r"\b" + k + r"\b", s):
                    gear["grants"].add(k)
        if "equipment" in front or "aura" in front:
            m = re.search(r"\bequip \{(\d+)\}", o)
            if m and "gear" in e:
                e["gear"]["equip"] = int(m.group(1))
            elif "gear" in e and "equipment" in front:
                e["gear"]["equip"] = 2 if "equip" in o else 0
            if "reconfigure" in o and "gear" in e:
                e["gear"]["equip"] = 2
        # ------------------------------------------------------------ +1/+1 counters
        m = re.search(r"~ enters (the battlefield )?with (\w+|x) \+1/\+1 counters?", s)
        if m and is_creature:
            e["etb_counters"] = -1 if m.group(2) == "x" else num(m.group(2))
        m = re.search(r"put (\w+|x) \+1/\+1 counters? on (each|target|another target|up to one target|~)( other)?(?: (?:[a-z]+ )?(creatures? you control|creature))?", s)
        if m and not re.search(r"when ~ enters|\bdies\b", s.split("put")[0]) or (m and oneshot):
            what = "each" if m.group(2) == "each" else ("self" if m.group(2) == "~" else "one")
            n = X_GUESS if m.group(1) == "x" else num(m.group(1))
            when = trig or ("now" if oneshot else None)
            if trig == "activated" and not is_creature:
                when = "upkeep"
            if when:
                e.setdefault("counters", []).append({"when": when, "n": n, "on": what})
        m = re.search(r"if one or more \+1/\+1 counters would be put on [^,]*, (twice that many|that many plus (one|two))", s)
        if m:
            e["counter_mult"] = (2, 0) if m.group(1) == "twice that many" else (1, num(m.group(2)))
        if re.search(r"if an effect would (put|place) one or more counters on a permanent you control, it (puts|places) twice that many", s):
            e["counter_mult"] = (2, 0)
        if re.search(r"if a creature dying causes a triggered ability of a permanent you control to trigger, that ability triggers an additional time", s):
            e["death_mult"] = 2
        if re.search(r"if one or more tokens would be created under your control, twice that many|if an effect would create one or more tokens under your control, it creates twice that many", s):
            e["token_mult"] = 2
        # ------------------------------------------------------------ damage doublers
        if re.search(r"(source you control|a source you control|creature you control) would deal damage to (a permanent or player|an opponent|a player|any target)[^.]*(deals|it deals) (double|triple) that damage", s) or \
                re.search(r"would deal damage to a permanent or player, it deals double that damage", s):
            e["damage_mult"] = 3 if "triple" in s else 2
        m = re.search(r"red source you control would deal damage to an opponent or a permanent an opponent controls, it deals that much damage plus (\d+)", s)
        if m:
            e["damage_plus"] = int(m.group(1))
        # ------------------------------------------------------------ double strike, haste, combats, turns
        if re.search(r"creatures you control (have|gain) [^.]*double strike", s) or re.search(r"attacking creatures you control have double strike", s):
            e["team_double_strike"] = "until end of turn" not in s or oneshot
        if re.search(r"creatures you control (have|gain) [^.]*haste", s) and "until end of turn" not in s:
            e["team_haste"] = True
        if re.search(r"additional combat phase", s):
            if oneshot or re.search(r"when ~ enters", s):
                e["extra_combat"] = ("now", 2 if "two additional" in s else 1)
            elif trig in ("attack", "combat", "landfall") or "first time each turn" in s:
                e["extra_combat"] = ("each", 1)
            else:
                e["extra_combat"] = ("each", 1)
        m = re.search(r"takes? (an|two) extra turns? after this one", s)
        if m:
            e["extra_turn"] = 2 if m.group(1) == "two" else 1
            if not oneshot and trig in ("upkeep", "end", "attack", "combat"):
                e["extra_turn_each"] = True
        # ------------------------------------------------------------ poison
        if re.search(r"creatures you control (have|gain) [^.]*\binfect\b", s) and "until end of turn" not in s:
            e["team_infect"] = True
        m = re.search(r"(each opponent|target (player|opponent)|that player|defending player) gets (\w+) poison counters?", s)
        if m:
            when = trig or ("now" if oneshot or re.search(r"when ~ enters", s) else None)
            if re.search(r"deals combat damage to a player", s):
                when = "hit"
            if when:
                e.setdefault("poison", []).append({"when": when, "n": num(m.group(3)), "each": m.group(1) == "each opponent"})
        if re.search(r"\bproliferate\b", s) and "proliferate" not in e:
            e["proliferate"] = trig or ("now" if oneshot or re.search(r"when ~ enters", s) else
                                       ("upkeep" if re.search(r"\{[^}]*\}[^:]*:", s) else "now"))
        # ------------------------------------------------------------ mill
        m = re.search(r"(each opponent|target player|target opponent|each player|that player|each other player|defending player) mills? (\w+|x|half)(?: cards)?", s) or \
            re.search(r"(target player|each opponent|target opponent) puts the top (\w+) cards of (their|his or her) library into (their|his or her) graveyard", s)
        if m and "you mill" not in s[:m.start()]:
            w = m.group(2)
            n = 20 if w == "half" else (X_GUESS * 2 if w == "x" else num(w))
            xk = _x_count(s)
            when = trig or ("now" if oneshot or re.search(r"when ~ enters", s) else None)
            if when is None and re.search(r"\{[^}]*\}[^:]*:", s):
                when = "activated"
            if re.search(r"deals combat damage to a player|whenever a creature you control deals combat damage", s):
                when = "hit"
            if when:
                e.setdefault("mill", []).append({"when": when, "n": n, "each": m.group(1) in ("each opponent", "each player", "each other player"),
                                                 "x": xk})
        if re.search(r"creatures you control have \"\{t\}: target player mills x cards, where x is (this creature's|its) toughness", s):
            e["team_mill_tap"] = True
        if re.search(r"if an opponent would mill one or more cards, they mill twice that many", s):
            e["mill_mult"] = 2
        if re.search(r"(mill|mills) cards equal to the number of cards (put|milled)", s) or re.search(r"put into that player's graveyard this turn", s):
            e["mill_mult"] = 2
        m = re.search(r"search your library for (a|an|up to (one|two|three)|two) ([a-z ]*?)(land|forest|plains|island|swamp|mountain)s?( cards?)?[^.]*?put (it|them|that card|those cards|one of them|one) onto the battlefield", s)
        if m and "land" not in front:
            e["land_ramp"] = 2 if (m.group(2) in ("two", "three") or m.group(1) == "two") and "one of them" not in s else 1
        if "land" in front and re.search(r"sacrifice ~[^:]*: search your library for [^.]*(land|forest|plains|island|swamp|mountain)", s):
            e["fetch"] = True
        if re.search(r"put (a|up to (one|two)) land cards? from your hand onto the battlefield", s):
            e["land_ramp"] = 1
        # ------------------------------------------------------------ cheating creatures in
        m = re.search(r"put (a|an|up to one|any number of)( [a-z]+)? (creature|permanent) cards?(?: or an? ([a-z]+) creature card)? "
                      r"(with mana value[^.]*? )?from your hand onto the battlefield", s)
        if m:
            e["cheat"] = {"from": "hand", "repeat": not oneshot and "sacrifice ~" not in s}
            kind = (m.group(2) or "").strip()
            if kind and kind not in ("nonland", "permanent", "creature"):
                e["cheat"]["kind"] = kind                           # Warren Instigator: Goblins; Minion of the Mighty: Dragons
                if m.group(4):
                    e["cheat"]["kind"] = kind + "|" + m.group(4)   # Purphoros: red creature or artifact creature
            mv = m.group(5) or ""
            if re.search(r"equal to the number of [a-z]+ counters|remove x [a-z]+ counters", s + " " + mv):
                e["cheat"]["mv"] = "counters"                       # Aether Vial, Mercadian Lift: one more each turn
            elif "less than that creature's" in mv:
                e["cheat"]["mv"] = "lt_attacker"                    # Arni Metalbrow
            elif (mm := re.search(r"mana value (\d+) or less", mv)):
                e["cheat"]["mv"] = int(mm.group(1))
        if re.search(r"(return|put) (target|enchanted|a|up to one target|all) creature cards? (from (a|your|all) graveyards? )?(to|onto) the battlefield|return enchanted creature card to the battlefield", s) and \
                re.search(r"graveyard", o):
            e["cheat"] = {"from": "graveyard", "repeat": False}
        if re.search(r"search your library for (a|an) ([a-z ]+)?creature card[^.]*put (it|that card) onto the battlefield", s) and \
                not re.search(r"mana value (less than|equal to|\d)|sacrifice (six|\w+) creatures named", s) and "cards named ~" not in o:
            e["cheat"] = {"from": "library", "repeat": False}
        if re.search(r"may put an? (artifact, )?creature[^.]*card from (their|your) hand onto the battlefield", s) and "cheat" not in e:
            e["cheat"] = {"from": "hand", "repeat": False}
        # ------------------------------------------------------------ free spells (Darksteel Monolith, Omniscience)
        m = re.search(r"(once each turn, )?you may pay \{0\} rather than pay the mana cost for (a|an) ([a-z ]+?) spells? you cast", s)
        if m:
            e["free_cast"] = {"kind": m.group(3), "per_turn": 1 if m.group(1) else 99}
        elif re.search(r"you may cast spells from your hand without paying their mana costs", s):
            e["free_cast"] = {"kind": "any", "per_turn": 99}
        # ------------------------------------------------------------ dash: cheaper, haste, back to hand at end step
        m = re.search(r"(?:^|\n)\s*dash ((\{[^}]+\})+)", o)
        if m:
            e["dash"] = _cost_mv(m.group(1))
        # ------------------------------------------------------------ what happens to a cheated creature at end step
        if e.get("cheat") and e["cheat"]["from"] == "hand":
            if re.search(r"return (that|the) creature to (your|its owner's) hand at the beginning of the next end step", s):
                e["cheat"]["leaves"] = "hand"                      # Ilharg
            elif re.search(r"sacrifice (it|that creature|the creature) at the beginning of the next end step", s):
                e["cheat"]["leaves"] = "sac"                       # Sneak Attack, Through the Breach
        # ------------------------------------------------------------ hasty token copies (Kiki-Jiki, Orthion, Flameshadow Conjuring)
        m = re.search(r"((\{[^}]+\})*),? ?\{t\}: create (a token|five tokens|two tokens) that'?s? (a )?cop(y|ies) of (another )?target (nonlegendary )?creature you control", s)
        if m:
            e["hasty_copy"] = {"when": "activated", "cost": _cost_mv(m.group(1) or ""), "n": {"a token": 1, "two tokens": 2, "five tokens": 5}[m.group(3)],
                               "nonlegendary": bool(m.group(7)), "instant": "activate only as a sorcery" not in o}
        m = re.search(r"whenever a nontoken creature you control enters, you may pay ((\{[^}]+\})+)\. if you do, create a token that'?s a copy of that creature", o)
        if m:
            e["hasty_copy"] = {"when": "etb", "cost": _cost_mv(m.group(1)), "n": 1, "nonlegendary": True}
        # ------------------------------------------------------------ myriad (copies attack every other opponent)
        m = re.search(r"(nonlegendary )?([a-z ]*?)creatures you control have myriad", s)
        if m:
            e["grant_myriad"] = {"nonlegendary": bool(m.group(1)), "kind": (m.group(2) or "").strip()}
        if re.search(r"(^|\n)\s*myriad\b", o):
            e["myriad"] = True
        # ------------------------------------------------------------ mass blink: everything comes back when it leaves (Worldgorger)
        if re.search(r"when ~ enters, exile all other (nonland )?permanents you control", o) and \
                re.search(r"when ~ leaves the battlefield, return the exiled cards to the battlefield", o):
            e["mass_blink"] = True
        if "blink" not in e:
            m = re.search(r"exile (two|up to two|any number of) target [a-z ,/]*?(creatures?|permanents?)[a-z ,/]* you control, then return (those cards|them)", s)
            if m:
                e["blink"] = {"when": trig or "now", "all": m.group(1) == "any number of", "n": 2}
        # ------------------------------------------------------------ free spells off the top (Etali, Sunbird's Invocation, Deep Space 9)
        if re.search(r"whenever ~ attacks, exile the top card of each player's library, then you may cast any number of spells from among (those cards|those|them) without paying", s):
            e["attack_free_cast"] = 1
        if re.search(r"whenever you cast a spell from your hand, reveal the top x cards of your library[^.]*\. you may cast a spell with mana value x or less from among cards revealed this way without paying", o):
            e["grant_cascade"] = "*"
        m = re.search(r"exile the top (two|three|four|five|\d+) cards of your library\. put all (permanent|creature) cards exiled this way onto the battlefield", o)
        if m:
            e["top_to_battlefield"] = {"n": num(m.group(1)), "upkeep": "beginning of your upkeep" in o}
        # ------------------------------------------------------------ mana equal to the power of what came in this turn (Alena)
        if re.search(r"\{t\}: add (?:an amount of \{r\}|x mana[^.]*|mana)[^.]*equal to the greatest power among creatures you control that entered (?:the battlefield )?this turn", o):
            e["power_mana"] = True
        # ------------------------------------------------------------ end the turn (Sundial, Obeka, Time Stop): end-step triggers never resolve
        if "end the turn" in o and "end_turn" not in e:
            m = re.search(r"((?:\{[^}]+\}, )*)\{t\}: (?:the player whose turn it is may )?end the turn", o)
            if m:
                e["end_turn"] = {"cost": _cost_mv(m.group(1)), "tap": True}
            elif oneshot:
                cost = mv
                m2 = re.search(r"during your turn, ~ costs ((\{[^}]+\})+) less", o)
                if m2:
                    cost = max(0, mv - _cost_mv(m2.group(1)))
                e["end_turn"] = {"cost": cost, "spell": True}
        # ------------------------------------------------------------ treasure tokens from combat and triggers
        m = re.search(r"whenever ~ attacks[^.]*create (a|one|two|three|\d+) treasure tokens?", s)
        if m:
            e["treasure"] = {"when": "attack", "n": num(m.group(1))}
        m = re.search(r"whenever (?:you attack|one or more creatures you control attack)[^.]*create (a|one|two|three|\d+) treasure tokens?", s)
        if m:
            e["treasure"] = {"when": "attack_any", "n": num(m.group(1))}
        m = re.search(r"whenever ~ deals combat damage to a player[^.]*create (a|one|two|three|\d+) treasure tokens?", s)
        if m:
            e["treasure"] = {"when": "hit", "n": num(m.group(1))}
        if re.search(r"deals combat damage to a player, roll a d20\. you create a number of treasure tokens equal to the result", o):
            e["treasure"] = {"when": "hit", "n": 10.5}                       # Ancient Copper Dragon
        if re.search(r"deals combat damage to a player, sacrifice it and create that many treasure tokens", o):
            e["treasure"] = {"when": "hit", "n": "damage", "sacrifice": True}  # RMS Titanic
        m = re.search(r"whenever (a|one or more) (nontoken )?creatures? you control deals? combat damage to a player[^.]*create (a|one|\d+) treasure", s)
        if m:
            e["treasure"] = {"when": "hit_any", "n": num(m.group(3))}
        if re.search(r"at the beginning of your upkeep[^.]*create (a|one) treasure", s):
            e["treasure"] = {"when": "upkeep", "n": 1}
        if re.search(r"whenever an opponent draws a card[^\n]*create a treasure", o):
            e["treasure"] = {"when": "opp_draw", "n": 0.5}                   # Smothering Tithe (some pay)
        m = re.search(r"treasures you control have \"\{t\}, sacrifice (?:this artifact|~): add (two|three) mana", o)
        if m:
            e["treasure_value"] = num(m.group(1))
        # ------------------------------------------------------------ mana after combat (Neheb), flash for everything (Orrery)
        if re.search(r"postcombat main phases?, add \{[wubrgc]\} for each 1 life your opponents have lost this turn", o):
            e["post_combat_mana"] = True
        if re.search(r"you may cast (spells|creature spells|nonland cards)[^.]*as though they had flash", s):
            e["flash_all"] = True
        # ------------------------------------------------------------ casting from exile
        m = re.search(r"(once (?:during )?each (?:of your )?turns?, )?you may pay \{0\} rather than pay the mana cost for a spell you cast from exile", o)
        if m:
            e["free_cast"] = {"kind": "exile", "per_turn": 1}
        if re.search(r"the first spell you cast from exile each turn has cascade", o):
            e["exile_cascade"] = True
        # ------------------------------------------------------------ more enter/attack effects
        m = re.search(r"whenever ~ enters or attacks, it deals (\d+) damage to any target", s)
        if m:
            e["burn"] = (int(m.group(1)), "one")
            e.setdefault("attack_burn", int(m.group(1)))
        if re.search(r"whenever another creature you control enters, ~ deals damage equal to that creature's power to", s):
            e["etb_power_burn"] = True                                        # Terror of the Peaks
        if re.search(r"creatures attacking your opponents have double strike", s):
            e["team_double_strike_attack"] = True
        m = re.search(r"when ~ enters, if you cast it, create (two|three|a) tokens? that are copies of it", s)
        if m:
            e["cast_copies"] = num(m.group(1))                                # Skitterbeam Battalion (warp counts as cast)
        m = re.search(r"remove an? indestructible counter from ~: it deals (\d+) damage to each of up to (three|two) targets", s)
        if m:
            e["burn"] = (int(m.group(1)), "each")                             # Myojin: 7 to each of three
            e["burn_from_hand"] = "if you cast it from your hand" in o
        if re.search(r"add \{[wubrg]\} for each card in target opponent's hand", o):
            e["ritual_opp_hand"] = True
        m = re.search(r"exile the top (two|three|four|\d+) cards of your library\. (?:until end of turn, )?you may play (them|those cards) this turn", o)
        if m and "beginning of your upkeep, exile the top" not in o:
            e["impulse"] = num(m.group(1))
        if re.search(r"at the beginning of your upkeep, exile the top card of your library\. you may play it this turn", o):
            e["impulse_upkeep"] = 1
        m = re.search(r"at the beginning of your end step, discover (\d+)", s)
        if m:
            e["end_discover"] = int(m.group(1))
            e.pop("discover", None)
        if re.search(r"at the beginning of your end step, if ~ attacked this turn, return it to its owner's hand\. if you do, create a number of 1/1", o):
            e["end_bounce_tokens"] = True                                    # Riders of the Mark
        m = re.search(r"whenever ~ attacks while saddled, choose a nonlegendary creature that saddled it[^.]*create a tapped and attacking token that'?s a copy of it", o)
        if m:
            e["hasty_copy"] = {"when": "activated", "cost": 0, "n": 2 if "repeat this process once" in o else 1, "nonlegendary": True}
            e["saddle_copy"] = True                                          # Calamity: the copies come in attacking
        # combat damage untaps the team and adds a combat (Port Razer): any copy of it each combat loops forever
        if re.search(r"whenever ~ deals combat damage to a player, untap (?:each creature|all creatures) you control\. after this (?:combat )?phase, there is an additional combat phase", o):
            e["combat_untap_all"] = True
        # ------------------------------------------------------------ warp (cast for less, exiled at end step)
        m = re.search(r"(?:^|\n)\s*warp ((\{[^}]+\})+)", o)
        if m:
            e["warp"] = _cost_mv(m.group(1))
        m = re.search(r"([a-z ,]+?) cards?(?: and ([a-z ]+?) cards?)? in your hand have warp ((\{[^}]+\})+)", s)
        if m:
            kinds = [k.strip() for k in re.split(r",| and | or ", (m.group(1) or "") + "," + (m.group(2) or "")) if k.strip()]
            e["grant_warp"] = {"cost": _cost_mv(m.group(3)), "kinds": kinds}
        if re.search(r"search your library for an? (aura|equipment) card[^.]*put (it|that card) onto the battlefield( attached to [^.]*)?", s):
            e["gear_tutor"] = "aura" if "aura card" in s else "equipment"
        if re.search(r"whenever an opponent casts a spell[^.]*(you may )?draw a card", s):
            e["opp_cast_draw"] = True
        # ------------------------------------------------------------ blink: enter-the-battlefield effects again
        if re.search(r"exile (up to one |another |any number of )?(other )?target (?:non-?[a-z]+ )?(creature|nonland permanent|permanent|artifact or creature|creature or artifact|nontoken creature)s?( cards?)? you (control|own)[^.]*?(then return|return (it|that card|those cards|them) to the battlefield)", s) or \
                re.search(r"exile [^.]*you control[^.]*\. (at the beginning of the next end step, )?return (it|that card|those cards|them|the exiled card) to the battlefield", o[o.find(s):o.find(s) + len(s) + 120]):
            when = trig or ("now" if oneshot or re.search(r"when ~ enters", s) else ("upkeep" if re.search(r"\{[^}]*\}[^:]*:", s) else "now"))
            e["blink"] = {"when": when, "all": bool(re.search(r"any number of|each", s))}
        # ------------------------------------------------------------ toughness instead of power
        if re.search(r"each creature( you control)?( with defender)? assigns? combat damage equal to its toughness", s):
            e["toughness_damage"] = "defender" if "defender" in s else "all"
        # ------------------------------------------------------------ pingers (repeatable damage)
        m = re.search(r"^\{t\}(, [^:]*)?: ~ deals (\w+) damage to (any target|target player|target opponent|each opponent|target player or planeswalker)", s)
        if m and not re.search(r"sacrifice", m.group(1) or ""):
            e["pinger"] = num(m.group(2)) * (3 if m.group(3) == "each opponent" else 1)
        # ------------------------------------------------------------ attack drains (Hellrider, Purphoros-style on attack)
        m = re.search(r"whenever (a creature you control|~|one or more creatures you control) attacks?[^.]*?(deals (\w+) damage to (the player or planeswalker it's attacking|defending player|each opponent|that player)|(each opponent|defending player) loses (\w+) life)", s)
        if m:
            amt = num(m.group(3) or m.group(6))
            per = "attacker" if m.group(1) == "a creature you control" else "once"
            each = (m.group(4) == "each opponent") or (m.group(5) == "each opponent")
            e.setdefault("attack_drain", []).append({"amount": amt, "per": per, "each": each})
        # combat damage -> drain (Yuriko: mana value of the revealed card; Edric-style excluded)
        if trig == "hit":
            m = re.search(r"(each opponent|that player|defending player|target opponent) loses life equal to (that card's|its|the revealed card's) mana value", s)
            if m:
                e.setdefault("hit_drain", []).append({"amount": "mv", "each": m.group(1) == "each opponent",
                                                      "who": "ninja" if "ninja" in head else ("self" if head.startswith("whenever ~") else "any")})
            m = re.search(r"(each opponent|that player|defending player|target opponent|target player) loses (\w+) life|~ deals (\w+) damage to (each opponent|that player|any target)", s)
            if m and not re.search(r"equal to", s):
                e.setdefault("hit_drain", []).append({"amount": num(m.group(2) or m.group(3)), "each": "each opponent" in m.group(0),
                                                      "who": "self" if head.startswith("whenever ~") else "any"})
        # ------------------------------------------------------------ lifegain
        m = re.search(r"whenever (a|another) (nontoken )?creature (you control )?enters[^.]*you gain (\w+) life", s)
        if m:
            e["gain_per_creature"] = num(m.group(4))
        if trig == "lifegain":
            if re.search(r"(target opponent|each opponent|target player) loses (that much|\w+) life|deals (that much|\w+) damage to (each opponent|any target|target)", s):
                mm = re.search(r"loses (that much|\w+) life|deals (that much|\w+) damage", s)
                w = mm.group(1) or mm.group(2)
                e["lifegain_payoff"] = {"each": "each opponent" in s, "amount": "same" if w == "that much" else num(w)}
            elif re.search(r"put (a|an|one|two) \+1/\+1 counters? on (~|target creature|each creature)", s):
                e["lifegain_counter"] = "each" if "each creature" in s else "one"
        if re.search(r"creatures you control have [^.]*\blifelink\b", s) and "until end of turn" not in s:
            e["team_lifelink"] = True
        if re.search(r"you gain life equal to (the life lost|the damage dealt|that much|the total)", s) and oneshot:
            e["gain_burn"] = True
        m = re.search(r"you gain (\w+|that much|x) life", s)
        if m and trig != "lifegain" and "gain_per_creature" not in e:
            w = m.group(1)
            amt = "same" if w == "that much" else (X_GUESS if w == "x" else num(w))
            when = trig or ("now" if oneshot or re.search(r"when ~ enters|^when ", s) else None)
            if when == "death" or re.search(r"\bdies\b", s):
                when = "death"
            if when and amt:
                e.setdefault("gain", []).append({"when": when, "amount": amt})
        # ------------------------------------------------------------ death triggers (aristocrats)
        m = re.search(r"whenever (?:~ or )?(a|an|another|a nontoken|another nontoken)(?: attacking)? (creature|permanent|creature or planeswalker|[a-z]+)( you control)? dies[^.]*?((target player|target opponent|each opponent|each player) loses (\w+) life|deals (\w+) damage to (each opponent|any target|target))", s)
        if m:
            n = num(m.group(6) or m.group(7))
            e["death_drain"] = (n, m.group(5) in ("each opponent", "each player") or m.group(8) == "each opponent")
        m = re.search(r"whenever (?:you|a player) sacrifices? (a|another) (creature|permanent)[^.]*deals (\w+) damage to (any target|each opponent)", s)
        if m:
            e["death_drain"] = (num(m.group(3)), m.group(4) == "each opponent")
        m = re.search(r"sacrifice (a|another) (creature|permanent|artifact|creature or artifact): ~ deals (\w+) damage to (any target|each opponent|target)", s)
        if m:
            e["fling_outlet"] = num(m.group(3)) * (3 if m.group(4) == "each opponent" else 1)
        # ------------------------------------------------------------ storm finishers
        if "storm" in kw and oneshot:
            m = re.search(r"deals (\w+) damage to any target|target player loses (\w+) life|target player mills (\w+)|creates? (\w+) 1/1", s)
            if m:
                if m.group(1):
                    e["storm"] = ("damage", num(m.group(1)))
                elif m.group(2):
                    e["storm"] = ("drain", num(m.group(2)))
                elif m.group(3):
                    e["storm"] = ("mill", num(m.group(3)))
                else:
                    e["storm"] = ("tokens", num(m.group(4)))
        # ------------------------------------------------------------ group slug on opponents' upkeeps
        m = re.search(r"at the beginning of (each player's|each opponent's|enchanted player's) upkeep, [^.]*?(deals (\w+) damage to (that player|him or her|them)|(that player|enchanted player) loses (\w+) life)", s)
        if m:
            e.setdefault("slug", []).append({"amount": num(m.group(3) or m.group(6)) or 1,
                                             "each": m.group(1) != "enchanted player's"})
        if re.search(r"at the beginning of each player's upkeep, that player loses half their life", s):
            e.setdefault("slug", []).append({"amount": "half", "each": True})
        if re.search(r"creatures you control have riot", s):
            e["team_haste"] = True
        if trig == "landfall":
            m = re.search(r"(target player|each opponent|target opponent) loses? (\w+) life|deals (\w+) damage to (each opponent|any target|target player|target opponent)", s)
            if m:
                e.setdefault("landfall_drain", []).append({"amount": num(m.group(2) or m.group(3)),
                                                           "each": "each opponent" in (m.group(1) or m.group(4) or "")})
        if re.search(r"whenever a permanent becomes untapped, that permanent's controller mills", s):
            e.setdefault("mill", []).append({"when": "opp_untap", "n": 1, "each": True, "x": None})
        if re.search(r"enchanted player mills x cards, where x is the number of cards put into their graveyard", s):
            e["mill_mult"] = 1.5
        m = re.search(r"tap (\w+) untapped ([a-z]+?)s? you control: (each opponent|target player|target opponent) loses (\w+) life", s)
        if m:
            e["tapgroup_drain"] = {"group": num(m.group(1)), "kind": singular(m.group(2)), "n": num(m.group(4)),
                                   "each": m.group(3) == "each opponent"}
        m = re.search(r"^tap (\w+) untapped ([a-z]+)s? you control: target player mills (\w+) cards", s)
        if m:
            e.setdefault("mill", []).append({"when": "tapgroup", "n": num(m.group(3)), "each": False, "x": None,
                                             "group": num(m.group(1))})
        # ------------------------------------------------------------ patterns found by the held-out benchmark
        _more(e, s, o, trig, front, is_creature, oneshot)
        # ------------------------------------------------------------ one-shot burn and drains ("x" scales with mana)
        if oneshot:
            m = re.search(r"(deals (x|\w+) damage to each opponent|each opponent loses (x|\w+) life)", s)
            if m:
                w = m.group(2) or m.group(3)
                e["burn"] = ("x" if w == "x" else num(w), "each")
            else:
                m = re.search(r"deals (x|\w+) damage (to any target|to target player|to target opponent|divided as you choose among any number of targets|divided evenly)", s)
                if m:
                    w = m.group(1)
                    e["burn"] = ("x" if w == "x" else num(w), "one")
    m = re.search(r"at the beginning of your upkeep, if you control (\w+) or more lands", o)
    if m and e.get("tokens"):                              # Dragonmaster Outcast: only with six lands
        e["tokens"] = [sp[:4] + ({**sp[4], "min_lands": num(m.group(1))},) if sp[0] == "upkeep" else sp for sp in e["tokens"]]
    return e


def _more(e: dict, s: str, o: str, trig, front: str, is_creature: bool, oneshot: bool) -> None:
    """Patterns the readers above missed on held-out cards (tools/bench_impact.py): counters on
    entering creatures, damage equal to power, doubled life loss, clones, rad counters, d20 tokens,
    draw pingers, tribal enter drains and multi-target attack damage."""
    # Far Fortune: "whenever you attack, ~ deals 1 damage to each opponent"
    m = re.search(r"^whenever (you attack|(a|another) [a-z]+ you control attacks), [^.]*?(~ deals (\w+) damage to each opponent|each opponent loses (\w+) life)", s)
    if m and "attack_drain" not in e:
        e.setdefault("attack_drain", []).append({"amount": num(m.group(4) or m.group(5)), "each": True,
                                                 "per": "once" if m.group(1) == "you attack" else "attacker"})
    # Gisela: any source's damage to opponents is doubled
    if re.search(r"if a source would deal damage to an opponent or a permanent an opponent controls, that source deals (double|triple) that damage", s):
        e["damage_mult"] = 3 if "triple" in s else 2
    # Hallowed Haunting: */* tokens on casts
    m = re.search(r"whenever you cast (?:a|an) ([a-z ]+? )?spell, create an? [a-z ]*?([a-z]+ [a-z]+) creature token with \"this token's power and toughness are each equal", s)
    if m:
        e.setdefault("tokens", []).append(("cast", 1, 3.0, 3.0, {"spell": (m.group(1) or "").strip(), "types": m.group(2)}))
    # Prince Imrahil, Shabraz: "whenever you draw (your second) card" ~ once a turn
    if re.match(r"whenever you draw a card\b", s):
        for n, p, tg, f in _token_specs(s):
            e.setdefault("tokens", []).append(("upkeep", n, p, tg, f))
        if re.search(r"put (a|an|one) \+1/\+1 counter on ~", s):
            e.setdefault("counters", []).append({"when": "upkeep", "n": 1, "on": "self"})
    # Taurean Mauler: grows on opponents' spells
    m = re.search(r"^whenever an opponent casts a spell, (you may )?put (\w+) \+1/\+1 counters? on ~", s)
    if m:
        e.setdefault("counters", []).append({"when": "opp_cast", "n": num(m.group(2)), "on": "self"})
    # Vanquisher's Banner
    m = re.search(r"^creatures you control of the chosen type get \+(\d+)/\+(\d+)", s)
    if m:
        e.setdefault("anthem", []).append((int(m.group(1)), "chosen", False))
    # Wan Shi Tong: "when ~ enters, put x +1/+1 counters on him"
    m = re.search(r"^when ~ enters, put (x|\w+) \+1/\+1 counters on (him|her|it|them|~)\b", s)
    if m and is_creature and "etb_counters" not in e:
        e["etb_counters"] = -1 if m.group(1) == "x" else num(m.group(1))
    # creatures that enter with extra counters (Metallic Mimic, Giada, Oona's Blackguard)
    if re.search(r"each other ([a-z]+ )*(creature )?(you control )?(of the chosen type )?enters with (an )?additional \+1/\+1 counter", s):
        e.setdefault("counters", []).append({"when": "creature_etb", "n": 1, "on": "new"})
    # Tribute to the World Tree: counters on the creature that entered
    m = re.search(r"whenever (a|another) ([a-z]+ )?creature you control enters[^.]*?\.?\s?(otherwise, )?put (\w+) \+1/\+1 counters? on it", o[o.find(s):o.find(s) + len(s) + 80]) if re.match(r"whenever (a|another) ([a-z]+ )?creature you control enters", s) else None
    if m:
        e.setdefault("counters", []).append({"when": "creature_etb", "n": num(m.group(4)), "on": "new"})
    # Rakish Heir: counter on whichever creature connected
    if trig == "hit" and re.search(r"put (a|an|one) \+1/\+1 counter on it\b", s) and not re.search(r"^whenever ~", s):
        e.setdefault("counters", []).append({"when": "hit", "n": 1, "on": "each"})
    # Warstorm Surge, Champion of the Path
    m = re.search(r"whenever (a|another) ([a-z]+ )?(creature )?you control enters, it deals damage equal to its power to (any target|each opponent|target player|target opponent)", s)
    if m:
        e["creature_etb_power"] = "each" if m.group(4) == "each opponent" else "one"
    # Wound Reflection, Archfiend of Despair
    if re.search(r"each opponent loses life equal to the life (that player|they) lost this turn", s):
        e["double_loss"] = True
    # Spark Double, Clone-likes that copy your own creature
    if is_creature and re.search(r"enter as a copy of a creature or planeswalker you control", s):
        e["clone"] = True
    # Fallout rad counters: milling, roughly (rad mills one card per counter each turn)
    m = re.search(r"deals combat damage to a player, (they|that player) gets? (\w+|that many) rad counters?", s)
    if m:
        e.setdefault("mill", []).append({"when": "hit", "n": 2 if m.group(2) == "that many" else num(m.group(2)),
                                         "each": False, "x": None})
    # Ancient Gold Dragon: a d20's worth of tokens on a hit
    m = re.search(r"deals combat damage to a player, roll a d(\d+)[^.]*\. you create a number of (\d+)/(\d+)", o)
    if m and trig == "hit":
        e["hit_tokens"] = [(int(m.group(1)) + 1) // 2, float(m.group(2)), float(m.group(3))]
    # Niv-Mizzet, Parun and friends: damage per card you draw (natural draw plus a little extra)
    m = re.search(r"whenever you draw a card, ~ deals (\w+) damage to (any target|each opponent|target opponent|target player)", s)
    if m:
        e["pinger"] = num(m.group(1)) * 2 * (3 if m.group(2) == "each opponent" else 1)
    # Obyra, Weftstalker Ardent: tribal or "creature or artifact" enter drains
    m = re.search(r"whenever (a|an|another) (nontoken )?([a-z]+(?: or [a-z]+)?) (you control )?enters, [^.]*?(each opponent loses (\w+) life|deals? (\w+) damage to each opponent)", s)
    if m and "drain" not in e:
        kinds = []
        for w in m.group(3).split(" or "):
            w = singular(w)
            if w in ("shrine", "aura", "saga", "equipment", "vehicle", "food", "clue", "treasure", "class", "room"):
                w = "enchantment" if w in ("shrine", "aura", "saga", "class", "room") else "artifact"
            kinds.append(w if w in ("creature", "artifact", "enchantment", "land") else "creature")
        n = num(m.group(6) or m.group(7))
        if n and "land" not in kinds:                    # lands entering is landfall, read elsewhere
            e["drain"] = [{"when": "etb", "amount": n, "kind": "|".join(dict.fromkeys(kinds))}]
    # The Scarab God: upkeep drain per creature of a type
    m = re.search(r"at the beginning of your upkeep, each opponent loses x life[^.]*where x is the number of ([a-z]+) you control", s)
    if m and "drain" not in e:
        e["drain"] = [{"when": "upkeep", "amount": 0, "count": singular(m.group(1))}]
    # Kambal: opponents' noncreature spells cost them life (about one each per turn cycle)
    m = re.search(r"whenever an opponent casts a [^.]*spell, (that player|they) loses? (\w+) life", s)
    if m and "unless" not in s:
        e.setdefault("slug", []).append({"amount": num(m.group(2)), "each": True})
    # Drakuseth: several damage clauses on one attack trigger
    if trig == "attack" and re.search(r"whenever ~ attacks", s) and "attack_drain" not in e:
        tot = 0
        for a, b in re.findall(r"(\w+) damage to (any target|each of up to \w+ other targets|target player|defending player|each opponent)", s):
            k = re.search(r"each of up to (\w+)", b)
            tot += num(a) * (num(k.group(1)) if k else 1)
        if tot:
            e.setdefault("attack_drain", []).append({"amount": tot, "per": "once", "each": "each opponent" in s})
    # Ajani's Anguish: a permanent whose enter trigger burns
    m = re.search(r"^when (~|this [a-z]+) enters, (it|~|he|she|they) deals (x|\w+) damage to (any target|target player|target opponent|each opponent)", s)
    if m and not oneshot and "burn" not in e:
        e["burn"] = ("x" if m.group(3) == "x" else num(m.group(3)), "each" if m.group(4) == "each opponent" else "one")
    # Vraska's Fall: poison mixed into another clause
    m = re.search(r"each opponent [^.]*?\band gets (a|an|one|two|three|\w+) poison counters?", s)
    if m and "poison" not in e:
        e.setdefault("poison", []).append({"when": trig or "now" if oneshot or re.search(r"when ~ enters", s) else (trig or "now"),
                                           "n": num(m.group(1)) or 1, "each": True})
    # Ultron: "other robots and constructs you control get +2/+2"
    m = re.search(r"^other ([a-z]+) and ([a-z]+) you control get \+(\d+)/\+(\d+)", s)
    if m and "until end of turn" not in s:
        e.setdefault("anthem", []).extend([(int(m.group(3)), singular(m.group(1)), True),
                                          (int(m.group(3)), singular(m.group(2)), True)])
    # Deeproot Pilgrimage: tapping nontoken creatures to attack makes tokens
    if re.search(r"whenever one or more (nontoken )?([a-z]+ )?(creatures? )?you control become tapped, create", s):
        specs = _token_specs(s)
        if specs:
            e.setdefault("tokens", []).extend(("attack", n, p, tg, f) for n, p, tg, f in specs)


def _kindword(w: str, where: str) -> str:
    w = w.strip()
    if "named ~" in w or "named ~" in where:
        return "named"
    if "graveyard" in where:
        return "graveyard"
    if "hand" in where:
        return "hand"
    for k in TYPES:
        if k in w:
            return k
    return singular(w.split()[-1]) if w else "creature"


_OVERRIDES: dict | None = None
EXTRA: dict = {}          # readings added at run time (the on-device AI), name -> effects


def overrides() -> dict:
    """Hand-checked readings for cards the text readers get wrong (data/card_effects.json)."""
    global _OVERRIDES
    if _OVERRIDES is None:
        import json
        import os
        _OVERRIDES = {}
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "card_effects.json")
        try:
            if os.path.exists(path):
                with open(path) as f:
                    _OVERRIDES = json.load(f)
            else:
                from .net import IN_BROWSER, fetch
                if IN_BROWSER:
                    _OVERRIDES = json.loads(fetch(os.environ.get("GOLDFISH_SITE", "") + "data/card_effects.json"))
        except Exception:
            _OVERRIDES = {}
    return _OVERRIDES


def normalise(e: dict) -> dict:
    """Readings from JSON (labels, the AI) in the shapes the race uses."""
    e = dict(e)
    if "tokens" in e:
        e["tokens"] = [tuple(x[:4]) + (dict(x[4]) if len(x) > 4 else {},) for x in e["tokens"]]
    if "anthem" in e:
        e["anthem"] = [tuple(x) for x in e["anthem"]]
    if "gear" in e:
        g = dict(e["gear"])
        g["grants"] = set(g.get("grants") or ())
        g.setdefault("power", 0)
        e["gear"] = g
    for k in ("burn", "death_drain", "token_drain", "storm", "extra_combat"):
        if k in e and isinstance(e[k], list):
            e[k] = tuple(e[k])
    if "single_pump" in e:
        e["single_pump"] = dict(e["single_pump"], grants=set(e["single_pump"].get("grants") or ()))
    return e


_PATTERNS: list | None = None


def patterns() -> list:
    """Checked text patterns added per set (data/patterns.json, drafted by tools/draft_patterns.py)."""
    global _PATTERNS
    if _PATTERNS is None:
        import json
        import os
        rows = []
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "patterns.json")
        try:
            if os.path.exists(path):
                with open(path) as f:
                    rows = json.load(f)
            else:
                from .net import IN_BROWSER, fetch
                if IN_BROWSER:
                    rows = json.loads(fetch(os.environ.get("GOLDFISH_SITE", "") + "data/patterns.json"))
        except Exception:
            rows = []
        _PATTERNS = []
        for r in rows if isinstance(rows, list) else []:
            try:
                _PATTERNS.append((re.compile(r["re"]), r["set"]))
            except (re.error, KeyError, TypeError):
                pass
    return _PATTERNS


def _fill(v, m):
    """A pattern's value with $1, $2 ... replaced by the matched numbers ("two" -> 2, x -> X_GUESS)."""
    if isinstance(v, str) and re.fullmatch(r"\$\d", v):
        return num(m.group(int(v[1:])))
    if isinstance(v, list):
        return [_fill(x, m) for x in v]
    if isinstance(v, dict):
        return {k: _fill(x, m) for k, x in v.items()}
    return v


def apply_patterns(e: dict, live: str, pats: list | None = None) -> dict:
    for rx, sets in (patterns() if pats is None else pats):
        m = rx.search(live)
        if m:
            for k, v in sets.items():
                if k not in e:
                    e[k] = _fill(v, m)
    return e


def _cost_mv(cost: str) -> int:
    n = 0
    for sym in re.findall(r"\{([^}]+)\}", cost):
        n += int(sym) if sym.isdigit() else (0 if sym.lower() == "x" else 1)
    return n


_FORGE_FX: dict = {}


def forge_fx(name: str, oracle: str) -> dict:
    """What Forge's script for the card says about putting creatures onto the battlefield (see forge.translate).
    Only looked up for cards whose text could do that, so the browser fetches few script shards."""
    if name in _FORGE_FX:
        return _FORGE_FX[name]
    out = {}
    if re.search(r"onto the battlefield", oracle or "", re.I):
        try:
            from .rules.carddata import script_text
            from . import forge
            t = script_text(name)
            if t:
                out = forge.translate(forge.parse_script(t))
        except Exception:                                  # noqa: BLE001  a script the translator can't read
            out = {}
    _FORGE_FX[name] = out
    return out


def read(c) -> dict:
    if c is None:
        return {}
    e = _read(c.name, c.type_line or "", c.oracle or "", c.power, c.toughness, tuple(c.keywords or ()),
              c.mana_cost or "", c.mv)
    fx = forge_fx(c.name, c.oracle) if os.environ.get("GOLDFISH_NO_FORGE") != "1" else {}
    if fx.get("cheat"):
        ch = dict(e.get("cheat") or {})
        f = fx["cheat"]
        if not ch:
            ch = {"from": f["from"], "repeat": f["repeat"]}
        elif ch.get("from") != f["from"] and f["from"] == "hand":
            ch["from"] = "hand"
        for k in ("kind", "mv", "leaves"):
            if f.get(k) is not None:
                ch[k] = f[k]
        if ch.get("kind") and ch["kind"] in ("creature",):
            ch.pop("kind")
        e = {**e, "cheat": ch}
    if patterns():
        e = apply_patterns(dict(e), text(c))
    fix = overrides().get(c.name) or overrides().get(c.name.split(" // ")[0]) or EXTRA.get(c.name)
    if fix:
        e = {**e, **normalise(fix)}
    return e
