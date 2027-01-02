"""Deck shape analysis and card suggestions, using EDHREC averages and Scryfall card data.

Compares your deck's card types and mana curve with the EDHREC average for your commander (or one
of its themes, e.g. "clones" or "reanimator"), says which types / mana values you're over or under
on, and suggests specific cards to add and cut.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass

from .cards import CACHE_DIR, Card, CardDB
from .decklist import Deck
from .net import FetchError, fetch_json

TYPES = ["Creature", "Instant", "Sorcery", "Artifact", "Enchantment", "Planeswalker", "Battle", "Land"]
EDH_TYPE_KEYS = {"Creature": "creature", "Instant": "instant", "Sorcery": "sorcery", "Artifact": "artifact",
                 "Enchantment": "enchantment", "Planeswalker": "planeswalker", "Battle": "battle", "Land": "land"}
MV_BUCKETS = ["0", "1", "2", "3", "4", "5", "6", "7+"]


def mv_bucket(mv: float) -> str:
    return "7+" if mv >= 7 else str(int(mv))


def edhrec_slug(name: str) -> str:
    s = name.split(" // ")[0].lower()
    s = re.sub(r"[',\.]", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


BRACKETS = ["exhibition", "core", "upgraded", "optimized", "cedh"]


def fetch_edhrec(commanders: list[str], theme: str | None = None, cache_hours: int = 24,
                 bracket: str | None = None) -> dict:
    slug = "-".join(edhrec_slug(c) for c in sorted(commanders)) if len(commanders) > 1 else edhrec_slug(commanders[0])
    path = f"commanders/{slug}" + (f"/{theme}" if theme else "") + (f"/{bracket}" if bracket else "")
    cache = os.path.join(CACHE_DIR, "edhrec", path.replace("/", "__") + ".json")
    if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < cache_hours * 3600:
        with open(cache) as f:
            return json.load(f)
    data = fetch_json(f"https://json.edhrec.com/pages/{path}.json")
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, "w") as f:
        json.dump(data, f)
    return data


@dataclass
class Shape:
    types: Counter
    curve: Counter          # nonland cards by mana value bucket
    lands: int
    nonland: int
    roles: Counter
    game_changers: list[str]


def role_tags(c: Card) -> set[str]:
    o = c.oracle.lower()
    tags = set()
    if not c.is_land and c.produced and ("add {" in o or "add one mana" in o or "mana of any" in o):
        tags.add("ramp")
    if not c.is_land and re.search(r"search your library (and/or graveyard )?for (a|an|up to)", o) and "land card" not in o:
        tags.add("tutor")
    if re.search(r"\bdraw (a|two|three|x|\w+) cards?\b", o) or "draw a card" in o:
        tags.add("draw")
    if "counter target" in o:
        tags.add("counterspell")
    if re.search(r"(destroy|exile) (up to (one|two|three) )?(another )?target (creature|artifact|enchantment|permanent|nonland|planeswalker|attacking|tapped|nontoken|noncreature|legendary|card)", o) or \
            re.search(r"deals? (\d+|x|damage equal to [^.]*) (damage )?to (target|any target|another target|up to one target)( creature| planeswalker| attacking)?", o) or \
            re.search(r"target creature (an opponent controls |you don't control )?gets -(\d+|x)/-(\d+|x)", o) or \
            re.search(r"\bfights? (another )?(target|up to one target)", o) or \
            re.search(r"(target player|target opponent|each opponent) sacrifices (a|an|that many|two|three)", o) or \
            re.search(r"return (target|up to one target) (nonland permanent|creature|permanent|artifact|enchantment)[^.]* to (its|their) owner's hand", o) or \
            re.search(r"(put|shuffle)s? target (nonland permanent|creature|permanent)?[^.]*into (its|their) owner's library", o) or \
            re.search(r"gain control of target (creature|artifact|permanent)", o) or \
            re.search(r"the owner of target (permanent|creature|nonland permanent) shuffles it", o):
        tags.add("removal")
    if re.search(r"(put|return)s? (target|a|up to one target) creature card from (a|your|their|an opponent's) "
                 r"graveyard (onto|to) the battlefield", o):
        tags.add("reanimation")
    if "sacrifice a creature" in o and ":" in o:
        tags.add("sac outlet")
    if re.search(r"(destroy|exile) all (creatures|nonland permanents|artifacts|other|nonland|permanents|enchantments|attacking)", o) or \
            re.search(r"(all|each) (other )?creatures? (gets?|get) -(\d+|x)/-(\d+|x)", o) or \
            re.search(r"deals? (\d+|x|damage equal to [^.]*) (damage )?to each (other )?(creature|nonland|non-|player and each creature)", o) or \
            re.search(r"return (all|each) (nonland permanents|creatures|other nonland|nonland)[^.]* to (its|their) owners'? hands?", o) or \
            re.search(r"each player sacrifices (all|each|x|that many|three|two)", o):
        tags.add("board wipe")
    if re.search(r"return (target|up to \w+ target) [^.]*card[^.]* from your graveyard to your hand", o):
        tags.add("recursion")
    if re.search(r"(gains?|have) (hexproof|indestructible|shroud)|gains? protection from|ward \{", o):
        tags.add("protection")
    return tags


def shape(deck: Deck, db: CardDB) -> Shape:
    types, curve, roles = Counter(), Counter(), Counter()
    lands = nonland = 0
    gcs = []
    for name, q in deck.main.items():
        c = db.get(name)
        if c is None:
            continue
        types[c.main_type] += q
        if c.is_land:
            lands += q
        else:
            nonland += q
            curve[mv_bucket(c.mv)] += q
        for r in role_tags(c):
            roles[r] += q
        if c.game_changer:
            gcs.append(c.name)
    for name in deck.commanders:
        c = db.get(name)
        if c and c.game_changer:
            gcs.append(c.name)
    return Shape(types, curve, lands, nonland, roles, gcs)


def edhrec_targets(edh: dict, nonland_in_deck: int) -> tuple[dict, dict]:
    t = {k: float(edh.get(v, 0) or 0) for k, v in EDH_TYPE_KEYS.items()}
    raw_curve = (edh.get("panels") or {}).get("mana_curve") or {}
    total = sum(raw_curve.values()) or 1
    curve = Counter()
    for k, v in raw_curve.items():
        curve[mv_bucket(float(k))] += v
    scale = nonland_in_deck / total
    return t, {k: curve.get(k, 0) * scale for k in MV_BUCKETS}


def edhrec_cards(edh: dict) -> dict[str, dict]:
    """name -> {inclusion, synergy, list} from every EDHREC cardlist on the page."""
    out = {}
    for cl in (edh.get("container", {}).get("json_dict", {}).get("cardlists") or []):
        for cv in cl.get("cardviews", []):
            name = cv.get("name")
            if not name:
                continue
            pot = cv.get("potential_decks") or 0
            inc = (cv.get("num_decks") or cv.get("inclusion") or 0) / pot if pot else 0
            prev = out.get(name)
            if not prev or inc > prev["inclusion"]:
                out[name] = {"inclusion": inc, "synergy": cv.get("synergy") or 0, "list": cl.get("header", "")}
    return out


@dataclass
class Suggestion:
    name: str
    why: str
    card: Card | None = None
    score: float = 0.0


def pick_bracket(sh: "Shape") -> str | None:
    """Rough guess at which EDHREC bracket to compare against."""
    gc = len(sh.game_changers)
    if gc >= 4 and sh.lands <= 31:
        return "cedh"
    if gc >= 4:
        return "optimized"
    return None


GC_LIMITS = {"exhibition": 0, "core": 0, "upgraded": 3, "optimized": 6, "cedh": None}

# Commander Brackets (beta update of 14 December 2026). limits: Game Changers, of which permanent fast mana;
# None = no limit. Two-card combos only from Bracket 4.
BRACKETS = {
    1: {"name": "Exhibition", "gc": 0, "fast": 0, "two_card": False, "edhrec": "exhibition"},
    2: {"name": "Battlecruiser", "gc": 0, "fast": 0, "two_card": False, "edhrec": "core"},
    3: {"name": "Clash", "gc": 3, "fast": 0, "two_card": False, "edhrec": "upgraded"},
    4: {"name": "High-Power", "gc": 6, "fast": 3, "two_card": True, "edhrec": "optimized"},
    5: {"name": "Unlimited", "gc": None, "fast": None, "two_card": True, "edhrec": "cedh"},
}
FAST_MANA_GC = {"Ancient Tomb", "Chrome Mox", "Gaea's Cradle", "Gemstone Caverns", "Grim Monolith", "Lion's Eye Diamond",
                "Mana Vault", "Mishra's Workshop", "Mox Amber", "Mox Diamond", "Mox Opal", "Serra's Sanctum"}


def bracket_number(key) -> int | None:
    """'4', 4, 'optimized' or 'high-power' -> 4."""
    if key in (None, "", "auto", "all", "none"):
        return None
    if str(key).isdigit() and int(key) in BRACKETS:
        return int(key)
    k = str(key).lower()
    for n, b in BRACKETS.items():
        if k in (b["name"].lower(), b["edhrec"]):
            return n
    return {"core": 2, "upgraded": 3, "optimized": 4, "cedh": 5}.get(k)


_NORMS = None
NORM_ROLES = [("interaction", "Interaction (removal, wipes, counters)"), ("removal", "Removal"), ("board wipe", "Board wipes"),
              ("counterspell", "Counterspells"), ("ramp", "Ramp"), ("draw", "Card draw"), ("tutor", "Tutors"), ("lands", "Lands")]


def bracket_norms() -> dict:
    """What EDHREC average decks at each bracket run (data/bracket_norms.json, from tools/bracket_norms.py)."""
    global _NORMS
    if _NORMS is None:
        import json
        import os
        _NORMS = {}
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "bracket_norms.json")
        try:
            if os.path.exists(path):
                with open(path) as f:
                    _NORMS = json.load(f)
            else:
                from .net import IN_BROWSER, fetch
                if IN_BROWSER:
                    _NORMS = json.loads(fetch(os.environ.get("GOLDFISH_SITE", "") + "data/bracket_norms.json"))
        except Exception:
            _NORMS = {}
    return _NORMS


def norm_check(roles: dict, lands: int, bracket: int | None) -> list[dict]:
    """The deck's counts against what decks at its bracket typically run."""
    n = bracket_norms().get(str(bracket or 3))
    if not n:
        return []
    have = dict(roles)
    have["lands"] = lands
    have["interaction"] = sum(roles.get(k, 0) for k in ("removal", "board wipe", "counterspell"))
    out = []
    for k, label in NORM_ROLES:
        if k not in n:
            continue
        v, lo, typ, hi = have.get(k, 0), n[k]["low"], n[k]["typical"], n[k]["high"]
        verdict = "low" if v < lo else ("high" if v > hi else "ok")
        out.append({"role": k, "label": label, "have": v, "low": lo, "typical": typ, "high": hi, "verdict": verdict})
    return out


def interaction_floor(bracket: int | None) -> int | None:
    """How much interaction to keep at a bracket: the lower quartile of real decks there."""
    n = bracket_norms().get(str(bracket)) if bracket else None
    return int(round(n["interaction"]["low"])) if n and "interaction" in n else None


def deck_bracket(gc: int, fast: int, two_card: int) -> int:
    """The lowest bracket a deck fits by the rules this tool checks (Game Changers, fast mana, two-card combos)."""
    for n, b in BRACKETS.items():
        if n == 1:
            continue                            # Exhibition is about theme, not checkable from a list
        if (b["gc"] is None or gc <= b["gc"]) and (b["fast"] is None or fast <= b["fast"]) and (b["two_card"] or not two_card):
            return n
    return 5


@dataclass
class Filters:
    max_price: float | None = None     # USD, cheapest printing
    game_changers: str = "auto"        # auto (by bracket) | allow | none
    gc_limit: int | None = None        # explicit cap on Game Changers in the deck
    max_mv: int | None = None

    def ok(self, c: Card, gc_room: int | None) -> bool:
        if self.max_mv is not None and c.mv > self.max_mv:
            return False
        if self.max_price is not None and (c.price is None or c.price > self.max_price):
            return False
        if c.game_changer and (self.game_changers == "none" or (gc_room is not None and gc_room <= 0)):
            return False
        return True


def gc_room(filters: Filters, bracket: str | None, current: int) -> int | None:
    """How many more Game Changers fit (None = no limit)."""
    if filters.game_changers == "none":
        return 0
    if filters.gc_limit is not None:
        return filters.gc_limit - current
    n = bracket_number(bracket)
    if filters.game_changers == "auto" and n and BRACKETS[n]["gc"] is not None:
        return BRACKETS[n]["gc"] - current
    return None


def suggest(deck: Deck, db: CardDB, theme: str | None = None, count: int = 8,
            protect: set[str] | None = None, scryfall_fill: bool = True, max_mv: int | None = None,
            bracket: str | None = "auto", filters: "Filters | None" = None, two_card: int = 0) -> dict:
    if not deck.commanders:
        raise ValueError("No commander found in the deck. Add a 'Commander' section or pass --commander.")
    db.ensure(deck.all_names())
    cmdr = [db.get(c) for c in deck.commanders]
    identity = "".join(sorted(set("".join(c.color_identity for c in cmdr if c)), key="WUBRG".index)) or "C"
    sh = shape(deck, db)
    fast_now = sum(1 for n in deck.main if n in FAST_MANA_GC)
    if bracket == "auto":
        bracket = str(deck_bracket(len(sh.game_changers), fast_now, two_card))
    if bracket in ("all", "none", ""):
        bracket = None
    num = bracket_number(bracket)
    slug = BRACKETS[num]["edhrec"] if num else bracket
    try:
        edh = fetch_edhrec(deck.commanders, theme, bracket=slug)
    except Exception:
        if not (theme or slug):
            raise
        try:
            edh = fetch_edhrec(deck.commanders, theme)       # theme+bracket page may not exist
        except Exception:
            edh = fetch_edhrec(deck.commanders)
        slug = None
    t_types, t_curve = edhrec_targets(edh, sh.nonland)

    type_delta = {k: sh.types.get(k, 0) - t_types.get(k, 0) for k in TYPES if t_types.get(k, 0) or sh.types.get(k, 0)}
    curve_delta = {k: sh.curve.get(k, 0) - t_curve.get(k, 0) for k in MV_BUCKETS}

    # what to add: under-represented (type, mv) buckets
    need_types = {k for k, d in type_delta.items() if d <= -1.5 and k != "Land"}
    need_mv = {k for k, d in curve_delta.items() if d <= -1.5}
    over_types = {k for k, d in type_delta.items() if d >= 1.5 and k != "Land"}
    over_mv = {k for k, d in curve_delta.items() if d >= 1.5}

    filters = filters or Filters()
    if max_mv is not None:
        filters.max_mv = max_mv
    room = gc_room(filters, bracket, len(sh.game_changers))
    fast_room = None
    if num and BRACKETS[num]["fast"] is not None:
        fast_room = BRACKETS[num]["fast"] - fast_now
    pool = edhrec_cards(edh)
    db.ensure(pool.keys(), prices=filters.max_price is not None)
    in_deck = {n.lower() for n in deck.all_names()}
    try:                                           # cards that need what the deck doesn't have (Dragon Arch, mono-colour)
        from .deckai import DeckView, works_with
        view = DeckView(deck.commanders, dict(deck.main), db, None)
        def works(c):
            return works_with(c, view)[0]
    except Exception:                                  # noqa: BLE001
        def works(c):
            return True
    adds: list[Suggestion] = []
    for name, info in pool.items():
        c = db.get(name)
        if c is None or name.lower() in in_deck or c.is_land:
            continue
        if not filters.ok(c, room) or not works(c):
            continue
        if name in FAST_MANA_GC and fast_room is not None and fast_room <= 0:
            continue
        if not set(c.color_identity) <= set(identity):
            continue
        fit_t = c.main_type in need_types
        fit_m = mv_bucket(c.mv) in need_mv
        score = info["inclusion"] + 0.75 * max(info["synergy"], 0) + 0.15 * fit_t + 0.15 * fit_m
        why = f"{info['inclusion']:.0%} of {deck.commanders[0]} decks, synergy {info['synergy']:+.0%}"
        if fit_t or fit_m:
            why += " — fills " + " / ".join(x for x in (c.main_type if fit_t else "", f"MV {mv_bucket(c.mv)}" if fit_m else "") if x)
        adds.append(Suggestion(name, why, c, score))
    adds.sort(key=lambda s: -s.score)

    # Scryfall fill for buckets EDHREC doesn't cover well
    fill: list[Suggestion] = []
    if scryfall_fill:
        for t in sorted(need_types):
            for mvb in sorted(need_mv) or [None]:
                mv_q = "" if mvb is None else (" mv>=7" if mvb == "7+" else f" mv={mvb}")
                q = f"id<={identity} t:{t.lower()}{mv_q} f:commander -t:land"
                if filters.max_price is not None:
                    q += f" usd<={filters.max_price}"
                if filters.game_changers == "none" or (room is not None and room <= 0):
                    q += " -is:gamechanger"
                for c in db.search(q, limit=6):
                    if c.name.lower() in in_deck or any(s.name == c.name for s in adds[:count] + fill):
                        continue
                    if not filters.ok(c, room) or not works(c):
                        continue
                    fill.append(Suggestion(c.name, f"Scryfall: popular {t.lower()}" + (f" at MV {mvb}" if mvb else ""), c,
                                           1.0 / (1 + (c.edhrec_rank or 99999) / 1000)))
                    if len(fill) >= count:
                        break

    # what to cut: over-represented buckets, lowest EDHREC inclusion, protecting combo pieces
    protect = {p.lower() for p in (protect or set())}
    cuts: list[Suggestion] = []
    for name, q in deck.main.items():
        c = db.get(name)
        if c is None or c.is_land or name.lower() in protect:
            continue
        info = pool.get(name)
        known = info is not None
        info = info or {"inclusion": 0.25, "synergy": 0.0}
        over = (c.main_type in over_types) + (mv_bucket(c.mv) in over_mv)
        roles = role_tags(c)
        interaction = bool(roles & {"counterspell", "removal"})
        score = over * 0.3 + (1 - info["inclusion"]) + 0.03 * c.mv - max(info["synergy"], 0) - 0.4 * interaction
        why = f"in {info['inclusion']:.0%} of decks" if known else "not in EDHREC's lists for this commander"
        if interaction:
            why += " (interaction: the goldfish sim can't value it)"
        if over:
            why += " — in an over-full " + " / ".join(x for x in (c.main_type if c.main_type in over_types else "",
                                                               f"MV {mv_bucket(c.mv)}" if mv_bucket(c.mv) in over_mv else "") if x)
        cuts.append(Suggestion(name, why, c, score))
    cuts.sort(key=lambda s: -s.score)

    themes = [(t.get("value"), t.get("slug"), t.get("count")) for t in (edh.get("panels") or {}).get("taglinks", [])]
    return {
        "commander": deck.commanders, "identity": identity, "theme": theme, "shape": sh,
        "bracket": (f"Bracket {num} ({BRACKETS[num]['name']})" if num else bracket), "edhrec_page": slug, "bracket_key": num,
        "fast_mana": fast_now, "fast_room": fast_room,
        "target_types": t_types, "target_curve": t_curve, "type_delta": type_delta, "curve_delta": curve_delta,
        "need_types": need_types, "need_mv": need_mv, "over_types": over_types, "over_mv": over_mv,
        "adds": adds[:count], "fill": fill[:count], "cuts": cuts[:count], "themes": themes,
        "filters": filters, "gc_room": room,
        "deck_size": deck.size,
    }


def report_json(r: dict) -> dict:
    """The suggest report as data, for the web page."""
    sh: Shape = r["shape"]

    def sug(x: Suggestion):
        c = x.card
        return {"name": x.name, "why": x.why, "mv": c.mv if c else None, "type": c.main_type if c else "",
                "price": c.price if c else None, "game_changer": bool(c and c.game_changer),
                "roles": sorted(role_tags(c)) if c else []}
    f = r.get("filters")
    return {"kind": "suggest", "commander": r["commander"], "identity": r["identity"], "bracket": r["bracket"],
            "deck_size": r["deck_size"], "lands": sh.lands, "nonland": sh.nonland,
            "types": {k: [sh.types.get(k, 0), round(r["target_types"].get(k, 0), 1)] for k in TYPES if k in r["type_delta"]},
            "curve": {k: [sh.curve.get(k, 0), round(r["target_curve"].get(k, 0), 1)] for k in MV_BUCKETS},
            "roles": dict(sh.roles), "game_changers": sorted(sh.game_changers), "gc_room": r.get("gc_room"),
            "fast_mana": r.get("fast_mana", 0), "fast_room": r.get("fast_room"),
            "max_price": f.max_price if f else None,
            "adds": [sug(x) for x in r["adds"]], "fill": [sug(x) for x in r["fill"]], "cuts": [sug(x) for x in r["cuts"]],
            "themes": [{"name": v, "slug": slug, "decks": n} for v, slug, n in r["themes"][:12]],
            "norms": norm_check(dict(sh.roles), sh.lands, bracket_number(r.get("bracket_key")) or 3),
            "norm_bracket": bracket_number(r.get("bracket_key")) or 3}


def format_report(r: dict) -> str:
    sh: Shape = r["shape"]
    L = []
    L.append(f"# {' + '.join(r['commander'])}  ({r['identity']})" + (f" — theme: {r['theme']}" if r["theme"] else ""))
    L.append("Compared with: EDHREC " + (f"{r['bracket']} bracket" if r["bracket"] else "average of all decks")
             + " (change with --bracket)")
    L.append(f"Deck size: {r['deck_size']} (lands {sh.lands}, nonland {sh.nonland})")
    nb = bracket_number(r.get("bracket_key")) or 3
    rows = norm_check(dict(sh.roles), sh.lands, nb)
    if rows:
        L.append(f"Against typical bracket {nb} decks (EDHREC averages; low-typical-high):")
        for x in rows:
            flag = {"low": "  ← below most decks", "high": "  ← above most decks"}.get(x["verdict"], "")
            L.append(f"  {x['label']:40s} {x['have']:>3}   {x['low']:g}–{x['typical']:g}–{x['high']:g}{flag}")
    if sh.game_changers:
        L.append(f"Game Changers ({len(sh.game_changers)}): " + ", ".join(sorted(sh.game_changers)))
    f = r.get("filters")
    if f:
        bits = []
        if f.max_price is not None:
            bits.append(f"price ≤ ${f.max_price:g}")
        if r.get("gc_room") is not None:
            bits.append("no more Game Changers" if r["gc_room"] <= 0 else f"up to {r['gc_room']} more Game Changer(s)")
        if f.max_mv is not None:
            bits.append(f"MV ≤ {f.max_mv}")
        if bits:
            L.append("Suggestion filters: " + ", ".join(bits))
    L.append("")
    L.append("## Card types vs EDHREC average")
    L.append(f"{'type':<13}{'you':>5}{'avg':>7}{'diff':>7}")
    for k in TYPES:
        if k in r["type_delta"]:
            L.append(f"{k:<13}{sh.types.get(k, 0):>5}{r['target_types'][k]:>7.1f}{r['type_delta'][k]:>+7.1f}")
    L.append("")
    L.append("## Mana curve (nonland) vs EDHREC average, scaled to your nonland count")
    L.append(f"{'MV':<5}{'you':>5}{'avg':>7}{'diff':>7}")
    for k in MV_BUCKETS:
        if sh.curve.get(k, 0) or r["target_curve"].get(k, 0) >= 0.5:
            L.append(f"{k:<5}{sh.curve.get(k, 0):>5}{r['target_curve'][k]:>7.1f}{r['curve_delta'][k]:>+7.1f}")
    L.append("")
    L.append("## Roles (from rules text; a card can have several)")
    total = max(1, sh.lands + sh.nonland)
    for k, v in sorted(sh.roles.items(), key=lambda x: -x[1]):
        L.append(f"{k:<13}{v:>4}  {v / total:>4.0%} of the deck")
    L.append("")
    adds = []
    if r["need_types"]:
        adds.append("types: " + ", ".join(sorted(r["need_types"])))
    if r["need_mv"]:
        adds.append("mana values: " + ", ".join(sorted(r["need_mv"])))
    cuts = []
    if r["over_types"]:
        cuts.append("types: " + ", ".join(sorted(r["over_types"])))
    if r["over_mv"]:
        cuts.append("mana values: " + ", ".join(sorted(r["over_mv"])))
    L.append("## Shape")
    L.append("Under on → " + ("; ".join(adds) if adds else "nothing notable"))
    L.append("Over on  → " + ("; ".join(cuts) if cuts else "nothing notable"))
    L.append("")
    L.append("## Suggested adds (EDHREC)")
    def price(c):
        return f", ${c.price:.2f}" if c and c.price is not None else ""
    for s in r["adds"]:
        gc = " [Game Changer]" if s.card and s.card.game_changer else ""
        L.append(f"+ {s.name} — {s.card.main_type if s.card else '?'}, MV {int(s.card.mv) if s.card else '?'}{price(s.card)}{gc}: {s.why}")
    if r["fill"]:
        L.append("")
        L.append("## More options for the gaps (Scryfall, sorted by EDHREC popularity)")
        for s in r["fill"]:
            gc = " [Game Changer]" if s.card and s.card.game_changer else ""
            L.append(f"+ {s.name} — {s.card.main_type}, MV {int(s.card.mv)}{price(s.card)}{gc}: {s.why}")
    L.append("")
    L.append("## Suggested cuts (combo pieces from your profile are protected)")
    for s in r["cuts"]:
        L.append(f"- {s.name} — {s.card.main_type if s.card else '?'}, MV {int(s.card.mv) if s.card else '?'}: {s.why}")
    if r["themes"]:
        L.append("")
        L.append("## EDHREC themes for this commander (use --theme SLUG)")
        L.append(", ".join(f"{v} [{slug}] ({n})" for v, slug, n in r["themes"][:15]))
    return "\n".join(L)
