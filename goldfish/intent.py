"""Plain-English deck requests -> settings for the engine ("casual, under $100, no tutors").

parse(text) returns only what the text actually asks for:
  bracket 1-5 | bracket_delta -1/+1 | deck_budget $ | card_budget $ | nogc | min_interaction n |
  min_interaction_delta n | max_swaps n | focus [themes] | drop [themes] | avoid [categories]
leftover(text) says whether words were left that the rules didn't understand, so the page can ask an
on-device model to help (its answer goes through clean() so it can only ever produce these settings).
"""
import json
import re

THEMES = ("tokens", "counters", "sacrifice", "graveyard", "spells", "artifacts", "enchantments", "landfall",
          "lifegain", "draw", "blink", "voltron")
AVOID = ("stax", "tutors", "extra_turns", "mld", "combos", "counterspells", "board_wipes")

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
             "fifty": 50, "hundred": 100}

_NUM = r"(\d+(?:\.\d+)?|(?:" + "|".join(sorted(NUM_WORDS, key=len, reverse=True)) + r")(?:\s+hundred)?)"

THEME_WORDS = {
    "tokens": r"tokens?|go[- ]?wide",
    "counters": r"\+1/\+1 counters?|\bcounters deck|counters (theme|matter)|proliferate",
    "sacrifice": r"aristocrats?|sacrifice|\bsac\b|sac outlets?",
    "graveyard": r"graveyard|reanimat\w*|self[- ]?mill|recursion|\byard\b",
    "spells": r"spell ?slinger|spells matter|instants and sorceries|instants? (and|&) sorcer",
    "artifacts": r"artifacts?",
    "enchantments": r"enchantments?|enchantress",
    "landfall": r"landfall|lands matter",
    "lifegain": r"life ?gain|gain(ing)? life",
    "draw": r"card draw|card advantage|draw (focus|engine)",
    "blink": r"blink|flicker|\betb\b",
    "voltron": r"voltron|commander damage|equipment|win(ning)? (through|with|via) combat",
}
AVOID_WORDS = {
    "stax": r"stax",
    "tutors": r"tutors?",
    "extra_turns": r"extra turns?",
    "mld": r"\bmld\b|land destruction|blows? up lands|armageddon|destroy(s|ing)? (all )?lands",
    "combos": r"(infinite|two[- ]card|2[- ]card)? ?combos?|infinites",
    "counterspells": r"counterspells?|\bcounters\b(?! deck)(?! theme)(?! matter)",
    "board_wipes": r"(board ?)?wipes?|wraths?|sweepers?",
}
NEG = r"(no|not|without|avoid|skip|hate|don'?t want|dont want|nothing that|leave out|reduce( the number of)?|cut|less|fewer|ban|nobody likes|get rid of)"
OK = r"(fine|ok|okay|allowed|don'?t mind|dont mind|keep)"


def _num(s: str) -> float | None:
    s = s.strip().lower()
    try:
        return float(s)
    except ValueError:
        pass
    parts = s.split()
    if parts and parts[0] in NUM_WORDS:
        n = NUM_WORDS[parts[0]]
        if len(parts) > 1 and parts[1] == "hundred":
            n *= 100
        return float(n)
    return None


def _clauses(t: str) -> list[str]:
    return [c.strip() for c in re.split(r"[.,;!?]|\band\b|\bbut\b|\bwith\b|/", t) if c.strip()]


def parse(text: str) -> dict:
    t = " " + (text or "").lower().replace("’", "'") + " "
    out: dict = {}
    used: list[tuple[int, int]] = []

    def hit(m):
        used.append(m.span())
        return m

    # ---- bracket
    m = re.search(r"\b(?:bracket|b)\s*" + _NUM + r"\b", t)
    if m and _num(m.group(1)) and 1 <= _num(m.group(1)) <= 5:
        hit(m)
        out["bracket"] = int(_num(m.group(1)))
    else:
        for pat, b in ((r"\bc ?edh\b|competitive", 5), (r"high[- ]power|optimi[sz]ed(?! but)|optimized but not cedh", 4),
                       (r"upgraded|mid[- ]power", 3), (r"precon|\bcasual\b(?! *,)|casual", 2), (r"jank|meme|exhibition|nothing serious", 1)):
            m = re.search(pat, t)
            if m:
                if b == 5 and re.search(r"not (a )?c ?edh|but not c ?edh", t):
                    continue
                if b == 2 and re.search(r"more casual|less casual", t):
                    break
                hit(m)
                out["bracket"] = b
                break
        if re.search(r"optimi[sz]ed but not c ?edh", t):
            out["bracket"] = 4
    if "bracket" not in out:
        for pat, d in ((r"more casual|tone it down|turn it down|too strong|chill|weaker|less (strong|powerful)|newer player", -1),
                       (r"\bstronger\b|hit harder|more powerful|cutthroat|upgrade it|power it up|\bupgrade\b", 1)):
            m = re.search(pat, t)
            if m:
                hit(m)
                out["bracket_delta"] = d
                break

    # ---- money
    m = re.search(r"(no card (over|above|more than)|cards? (under|below|less than)|every card under|keep every card under|"
                  r"no cards? above|cost less than|\bmax per card)\s*\$?\s*" + _NUM, t)
    m2 = re.search(r"\$\s*" + _NUM + r"\s*(max )?per card", t) or re.search(r"\$?" + _NUM + r"\s*(dollars?|bucks)?\s*(max )?(per card|each)", t)
    if m:
        hit(m)
        out["card_budget"] = _num(m.groups()[-1])
    elif m2 and _num(m2.group(1)):
        hit(m2)
        out["card_budget"] = _num(m2.group(1))
    else:
        m = (re.search(r"\$\s*" + _NUM, t) or re.search(_NUM + r"\s*(dollars|bucks|usd)\b", t)
             or re.search(r"(budget of|cap the deck at|below|under)\s*" + _NUM + r"\s*(dollars|bucks)?", t))
        if m:
            n = next((_num(g) for g in m.groups() if g and _num(g)), None)
            if n and not re.search(r"\bswaps?|changes?|cards?\b", t[m.end():m.end() + 8]):
                hit(m)
                out["deck_budget"] = n
        if "deck_budget" not in out:
            m = re.search(r"\bbudget\b|\bcheap(er)?\b|broke|nothing expensive|inexpensive", t)
            if m and not re.search(r"no object|whatever", t):
                hit(m)
                out["card_budget"] = 5.0

    # ---- game changers
    m = re.search(r"(no|leave out|without|skip)( the)? game ?changers?", t)
    if m:
        hit(m)
        out["nogc"] = True

    # ---- interaction
    m = re.search(r"at least\s*" + _NUM + r"\s*(pieces of )?(interaction|removal)|(interaction|removal)( spells)? (at|to) " + _NUM
                  + r"|keep (at least )?" + _NUM + r" interaction|interaction at " + _NUM + r" minimum|at least " + _NUM
                  + r" removal", t)
    if m:
        n = next((_num(g) for g in m.groups() if g and _num(g)), None)
        if n:
            hit(m)
            out["min_interaction"] = int(n)
    if "min_interaction" not in out:
        m = re.search(r"more (interaction|removal)|needs more removal|more answers", t)
        if m:
            hit(m)
            out["min_interaction_delta"] = 2

    # ---- swaps
    m = re.search(r"(only change|max|at most|no more than|don'?t change more than|swap at most|change at most)\s*" + _NUM
                  + r"\s*(cards?|swaps?|changes?)", t)
    if m:
        hit(m)
        out["max_swaps"] = int(_num(m.group(2)))
    else:
        m = re.search(r"fewer than\s*" + _NUM + r"\s*(changes|swaps)", t)
        if m:
            hit(m)
            out["max_swaps"] = max(1, int(_num(m.group(1))) - 1)
        elif re.search(r"small tweaks|minor changes|light touch", t):
            out["max_swaps"] = 3
        elif re.search(r"overhaul|rebuild|completely", t):
            out["max_swaps"] = 20

    # ---- avoid / focus / drop, clause by clause
    avoid, focus, drop = [], [], []
    for cl in _clauses(t):
        neg = re.search(r"\b" + NEG + r"\b", cl)
        ok = re.search(r"\b" + OK + r"\b", cl)
        for k, pat in AVOID_WORDS.items():
            if k == "combos" and not re.search(r"combos?|infinites", cl):
                continue
            if re.search(pat, cl) and neg and not ok and k not in avoid:
                if k == "counterspells" and re.search(r"\+1/\+1", cl):
                    continue
                avoid.append(k)
        for k, pat in THEME_WORDS.items():
            if not re.search(pat, cl):
                continue
            if k == "artifacts" and re.search(r"no (cards?|artifacts? )?above|game changer", cl):
                continue
            if neg and not ok:
                if not any(re.search(AVOID_WORDS[a], cl) for a in AVOID_WORDS if a != "combos") or k == "artifacts":
                    if k not in drop:
                        drop.append(k)
            elif k not in focus:
                focus.append(k)
    # "no counters" means counterspells; "+1/+1 counters" is the theme
    if "counterspells" in avoid and "counters" in drop:
        drop.remove("counters")
    focus = [f for f in focus if f not in drop]
    if avoid:
        out["avoid"] = avoid
    if focus:
        out["focus"] = focus
    if drop:
        out["drop"] = drop
    return out


_STOP = set("""a an the it my me i to of for and or but please pls can you could would make keep with this that is
be want like some more less just so very really deck list cards card play plays playing at in on up do don't dont
lol it's its im i'm our we us your all any of them get""".split()) | set("""what think hello hi thanks thank good better is
are love commander same theme how""".split())


def leftover(text: str, parsed: dict | None = None) -> bool:
    """True if the request has deck-shaping words the rules didn't turn into a setting."""
    parsed = parse(text) if parsed is None else parsed
    words = re.findall(r"[a-z+/$0-9']+", (text or "").lower())
    content = [w for w in words if w not in _STOP and len(w) > 2]
    return bool(content) and not parsed


SCHEMA = ('{"bracket": 1-5, "bracket_delta": -1|1, "deck_budget": dollars, "card_budget": dollars, "nogc": true, '
          '"min_interaction": n, "min_interaction_delta": n, "max_swaps": n, "focus": [themes], "drop": [themes], '
          '"avoid": [categories]}')


def model_prompt(text: str) -> dict:
    return {"system": "You turn a Magic: The Gathering Commander player's request about their deck into settings. "
                      "Reply with JSON only, using only the keys the request asks for, from: " + SCHEMA
                      + ". themes: " + ", ".join(THEMES) + ". categories: " + ", ".join(AVOID)
                      + ". Brackets: 1 jank, 2 precon/casual, 3 upgraded, 4 high power/optimized, 5 cEDH. "
                        "A vague 'budget' or 'cheap' means card_budget 5. Leave out every key the request doesn't mention. "
                        "If nothing applies reply {}.\nExamples:\n"
                        "it feels too oppressive for my friends -> {\"bracket_delta\": -1}\n"
                        "the deck must cost under 80 -> {\"deck_budget\": 80}\n"
                        "nothing over $2 a card, more aristocrats -> {\"card_budget\": 2, \"focus\": [\"sacrifice\"]}\n"
                        "please take out the wraths and tutors -> {\"avoid\": [\"board_wipes\", \"tutors\"]}\n"
                        "run at least 11 interaction -> {\"min_interaction\": 11}\n"
                        "nice deck -> {}",
            "user": text}


def clean(d) -> dict:
    """Keep only valid settings from a model's answer (it can't invent anything else)."""
    if isinstance(d, str):
        m = re.search(r"\{.*\}", d, re.S)
        try:
            d = json.loads(m.group(0)) if m else {}
        except ValueError:
            d = {}
    if not isinstance(d, dict):
        return {}
    out = {}

    def num(x, lo, hi):
        try:
            x = float(x)
        except (TypeError, ValueError):
            return None
        return x if lo <= x <= hi else None
    if num(d.get("bracket"), 1, 5) is not None:
        out["bracket"] = int(d["bracket"])
    elif d.get("bracket_delta") in (-1, 1):
        out["bracket_delta"] = d["bracket_delta"]
    for k, lo, hi in (("deck_budget", 1, 100000), ("card_budget", 0.1, 10000)):
        if num(d.get(k), lo, hi) is not None:
            out[k] = float(d[k])
    if d.get("nogc") is True:
        out["nogc"] = True
    for k, lo, hi in (("min_interaction", 0, 40), ("min_interaction_delta", 1, 10), ("max_swaps", 1, 40)):
        if num(d.get(k), lo, hi) is not None:
            out[k] = int(d[k])
    for k, allowed in (("focus", THEMES), ("drop", THEMES), ("avoid", AVOID)):
        v = [x for x in (d.get(k) or []) if isinstance(x, str) and x in allowed]
        if v:
            out[k] = list(dict.fromkeys(v))
    return out


def merge(rules: dict, model: dict) -> dict:
    """Rules win where both answer; the model only fills what the rules left out."""
    out = dict(model)
    out.update(rules)
    if "bracket" in out:
        out.pop("bracket_delta", None)
    return out


def describe(s: dict) -> list[str]:
    lab = {"tokens": "tokens", "counters": "+1/+1 counters", "sacrifice": "sacrifice", "graveyard": "graveyard",
           "spells": "spells matter", "artifacts": "artifacts", "enchantments": "enchantments", "landfall": "landfall",
           "lifegain": "lifegain", "draw": "card draw", "blink": "blink", "voltron": "voltron",
           "stax": "stax", "tutors": "tutors", "extra_turns": "extra turns", "mld": "land destruction",
           "combos": "combos", "counterspells": "counterspells", "board_wipes": "board wipes"}
    out = []
    if "bracket" in s:
        out.append(f"Bracket {s['bracket']}")
    if s.get("bracket_delta"):
        out.append("One bracket " + ("higher" if s["bracket_delta"] > 0 else "lower"))
    if "deck_budget" in s:
        out.append(f"Deck under ${s['deck_budget']:g}")
    if "card_budget" in s:
        out.append(f"Cards under ${s['card_budget']:g} each")
    if s.get("nogc"):
        out.append("No Game Changers")
    if "min_interaction" in s:
        out.append(f"At least {s['min_interaction']} interaction")
    if s.get("min_interaction_delta"):
        out.append(f"{s['min_interaction_delta']} more interaction")
    if "max_swaps" in s:
        out.append(f"At most {s['max_swaps']} swaps")
    out += ["More " + lab[x] for x in s.get("focus", [])]
    out += ["Less " + lab[x] for x in s.get("drop", [])]
    out += ["No " + lab[x] for x in s.get("avoid", [])]
    return out
