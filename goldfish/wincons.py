"""Win-condition finder.

Sources:
  * Commander Spellbook (find-my-combos): every known combo fully in your deck, and the ones you're
    one card away from.
  * EDHREC: the combos most played with your commander.
  * You: "winning board states" from the profile ([[win]] tables) or --win "A + B + C".

Each combo or board state is turned into a simulator kit, so `goldfish sim --auto-wincons` can
count it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import defaultdict
from dataclasses import dataclass, field

from .cards import CACHE_DIR, CardDB
from .decklist import Deck
from .net import FetchError, fetch_json
from .profile import Kit
from .suggest import fetch_edhrec
from .winstates import tags_from_features

SPELLBOOK = "https://backend.commanderspellbook.com/find-my-combos"
SPELLBOOK_SITE = "https://commanderspellbook.com/combo/"

WIN_RE = re.compile(r"win the game|loses? the game|infinite (lifeloss|life loss|damage|drain|mill)|"
                    r"opponents? lose|infinite combat damage", re.I)
DEATH_RE = re.compile(r"infinite (death|creature sacrifice|creature ltb)", re.I)
ETB_RE = re.compile(r"infinite creature etb", re.I)
STORM_RE = re.compile(r"infinite storm", re.I)


@dataclass
class Combo:
    id: str
    cards: list[str]
    zones: dict[str, str]
    needs_commander: bool
    produces: list[str]
    mana_value_needed: int = 0
    prerequisites: str = ""
    popularity: int = 0
    bracket: str = ""
    missing: list[str] = field(default_factory=list)
    templates: list[tuple[str, str, int]] = field(default_factory=list)   # (name, scryfall query, quantity)

    @property
    def wins(self) -> bool:
        return any(WIN_RE.search(p) for p in self.produces)

    @property
    def conditional(self) -> bool:
        """Needs a board/graveyard/life condition the simulator can't check (e.g. 'sufficient creature
        cards in graveyards'), or only goes near-infinite."""
        pre = self.prerequisites.lower()
        return any(p.lower().startswith("near-infinite") for p in self.produces) or \
            any(w in pre for w in ("sufficient", "at least", "or more", "enough "))

    @property
    def url(self) -> str:
        return SPELLBOOK_SITE + self.id


def _parse(v: dict, deck_names: set[str], commanders: set[str]) -> Combo:
    cards, zones, cmd = [], {}, False
    for u in v.get("uses", []):
        name = u["card"]["name"]
        if u.get("mustBeCommander") or name in commanders:
            cmd = True
            if name in commanders:
                continue
        cards.append(name)
        zones[name] = "".join(u.get("zoneLocations") or [])
    missing = [c for c in cards if c not in deck_names]
    return Combo(
        id=str(v.get("id")), cards=cards, zones=zones, needs_commander=cmd,
        produces=[p["feature"]["name"] for p in v.get("produces", [])],
        mana_value_needed=int(v.get("manaValueNeeded") or 0),
        prerequisites=((v.get("easyPrerequisites") or "") + " " + (v.get("notablePrerequisites") or "")).strip(),
        popularity=int(v.get("popularity") or 0), bracket=v.get("bracketTag") or "", missing=missing,
        templates=[(r["template"].get("name", ""), r["template"].get("scryfallQuery", ""), int(r.get("quantity", 1)))
                   for r in v.get("requires", []) if r.get("template")],
    )


# ---- offline copy (the web page can't call the API: CORS) -------------------------------------
_LOCAL = None
LOCAL_NAME = "data/spellbook.json"


def _local_index():
    """The compact export built by tools/build_spellbook_index.py, or None."""
    global _LOCAL
    if _LOCAL is not None:
        return _LOCAL or None
    from .net import IN_BROWSER, fetch
    data = None
    try:
        if IN_BROWSER:
            data = json.loads(fetch(os.environ.get("GOLDFISH_SITE", "") + LOCAL_NAME))
        else:
            for path in (os.environ.get("GOLDFISH_SPELLBOOK", ""),
                         os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", LOCAL_NAME)):
                if path and os.path.exists(path):
                    with open(path) as f:
                        data = json.load(f)
                    break
    except (FetchError, OSError, ValueError):
        data = None
    if not data:
        _LOCAL = False
        return None
    by_card = defaultdict(list)
    ident: dict[str, set] = {}
    for i, row in enumerate(data["variants"]):
        vid = set(row[8])
        for u in row[1]:
            by_card[u[0]].append(i)
            ident[u[0]] = ident[u[0]] & vid if u[0] in ident else set(vid)
    data["by_card"], data["ident"] = by_card, ident
    _LOCAL = data
    return data


def _local_find(deck: Deck, data: dict, max_almost: int = 600, db: CardDB | None = None) -> dict:
    """find-my-combos, done locally: combos fully in the deck, and those one card away."""
    names = set(deck.main) | set(deck.commanders)
    cmds = set(deck.commanders)
    pool = cmds or names                        # colour identity: commanders, else the whole deck
    identity = set().union(*(data["ident"].get(c, set("WUBRG")) for c in pool)) if pool else set("WUBRG")
    hits = defaultdict(int)
    for n in names:
        for i in data["by_card"].get(n, ()):
            hits[i] += 1
    feats = data["features"]

    def as_api(row):
        return {"id": row[0],
                "uses": [{"card": {"name": n}, "zoneLocations": list(z), "mustBeCommander": bool(c)} for n, z, c in row[1]],
                "produces": [{"feature": {"name": feats[f]}} for f in row[2]],
                "manaValueNeeded": row[3], "easyPrerequisites": row[4], "popularity": row[5], "bracketTag": row[6],
                "requires": [{"template": {"name": t, "scryfallQuery": q}, "quantity": k} for t, q, k in row[7]]}
    included, almost = [], []
    for i, h in hits.items():
        row = data["variants"][i]
        uses = row[1]
        if not set(row[8]) <= identity:
            continue
        if any(c and n not in cmds for n, _, c in uses if n in names):
            continue                            # needs to be the commander but is in the 99
        missing = [n for n, _, _ in uses if n not in names]
        if not missing:
            if row[7] and db is not None:        # templates ("a persist creature"): check the deck has them
                used = {n for n, _, _ in uses}
                try:
                    if any(len(template_cards(q, names - used, db)) < k for _, q, k in row[7]):
                        continue
                except FetchError:
                    pass
            included.append(row)
        elif len(missing) == 1 and len(uses) >= 2 and not row[7]:   # templates can't be checked offline
            almost.append(row)
    almost.sort(key=lambda r: -r[5])
    return {"included": [as_api(r) for r in included], "almostIncluded": [as_api(r) for r in almost[:max_almost]]}


def spellbook(deck: Deck, cache_hours: int = 24, db: CardDB | None = None) -> dict[str, list[Combo]]:
    names = set(deck.main) | set(deck.commanders)
    cmd = set(deck.commanders)
    from .net import IN_BROWSER
    if IN_BROWSER:                               # the API blocks other sites: use the copy on the page
        data = _local_index()
        if data is None:
            raise FetchError("the page's copy of Commander Spellbook (data/spellbook.json) isn't available")
        raw = _local_find(deck, data, db=db)
        return {"included": [_parse(v, names, cmd) for v in raw["included"]],
                "almost": [_parse(v, names, cmd) for v in raw["almostIncluded"]]}
    try:
        return _spellbook_api(deck, cache_hours)
    except FetchError:
        data = _local_index()                    # offline fallback, if a local copy was built
        if data is None:
            raise
        raw = _local_find(deck, data, db=db)
        return {"included": [_parse(v, names, cmd) for v in raw["included"]],
                "almost": [_parse(v, names, cmd) for v in raw["almostIncluded"]]}


def _spellbook_api(deck: Deck, cache_hours: int = 24) -> dict[str, list[Combo]]:
    payload = {"commanders": [{"card": c} for c in deck.commanders],
               "main": [{"card": c, "quantity": q} for c, q in deck.main.items()]}
    key = hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
    cache = os.path.join(CACHE_DIR, "spellbook", key + ".json")
    if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < cache_hours * 3600:
        with open(cache) as f:
            raw = json.load(f)
    else:
        raw, url = {}, SPELLBOOK
        while url:                                   # results are paginated
            page = fetch_json(url, payload)
            for k, v in (page.get("results") or {}).items():
                if isinstance(v, list):
                    raw.setdefault(k, []).extend(v)
            url = page.get("next")
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache, "w") as f:
            json.dump(raw, f)
    names = set(deck.main) | set(deck.commanders)
    cmd = set(deck.commanders)
    return {
        "included": [_parse(v, names, cmd) for v in raw.get("included", [])],
        "almost": [_parse(v, names, cmd) for v in raw.get("almostIncluded", [])],
    }


def edhrec_combos(deck: Deck) -> list[dict]:
    try:
        edh = fetch_edhrec(deck.commanders)
    except FetchError:
        return []
    out = []
    names = {n.lower() for n in set(deck.main) | set(deck.commanders)}
    for c in (edh.get("panels") or {}).get("combocounts", []):
        cards = [x.strip() for x in (c.get("value") or "").split(" + ") if x.strip()]
        if not cards or cards[0].lower().startswith("see more"):
            continue
        miss = [x for x in cards if x.lower() not in names]
        out.append({"cards": cards, "missing": miss, "href": "https://edhrec.com" + c.get("href", "")})
    return out


# --- payoffs in the deck, for engine combos (infinite deaths / ETBs / storm) ---------------------
def deck_payoffs(deck: Deck, db: CardDB) -> dict[str, list[str]]:
    p = defaultdict(list)
    for name in deck.main:
        c = db.get(name)
        if c is None:
            continue
        o = c.oracle.lower().replace("\n", " ")
        if re.search(r"whenever [^.]*dies[^.]*(loses? \d+ life|deals? \d+ damage)", o):
            p["death"].append(name)
        if re.search(r"whenever [^.]*creature[^.]*enters[^.]*(loses? \d+ life|deals? \d+ damage)", o):
            p["etb"].append(name)
        if "Storm" in c.keywords:
            p["storm"].append(name)
        # mana sinks that kill with unlimited mana (Walking Ballista, Fireball, Torment of Hailfire)
        if re.search(r"\{x\}[^.]*(deals? x damage|loses? x life)|deals x damage to (any target|each opponent|target player)|"
                     r"put a \+1/\+1 counter on (it|this creature|" + re.escape(name.lower()) + r")[^.]*remove a \+1/\+1 counter[^.]*deals? 1 damage|"
                     r"remove a \+1/\+1 counter from (it|this creature|" + re.escape(name.lower()) + r"): [^.]*deals? 1 damage|"
                     r"repeat the following process x times", o):
            p["mana"].append(name)
    return p


def _cost(db: CardDB, name: str) -> int:
    c = db.get(name)
    return int(c.mv) if c else 3


def _is_permanent(db: CardDB, name: str) -> bool:
    c = db.get(name)
    return bool(c) and not (c.is_type("instant") or c.is_type("sorcery"))


_TEMPLATE_MEMO: dict[str, list[str]] = {}


def template_cards(query: str, deck_names: set[str], db: CardDB) -> list[str]:
    """Deck cards matching a Commander Spellbook template (a Scryfall query), e.g. "a Zombie"."""
    if not query:
        return []
    if query not in _TEMPLATE_MEMO:
        cache = os.path.join(CACHE_DIR, "spellbook", "templates",
                             hashlib.sha1(query.encode()).hexdigest()[:16] + ".json")
        if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < 7 * 86400:
            with open(cache) as f:
                names = json.load(f)
        else:
            names = [c.name for c in db.search(f"({query}) legal:commander", limit=3000, store=False)]
            os.makedirs(os.path.dirname(cache), exist_ok=True)
            with open(cache, "w") as f:
                json.dump(names, f)
        _TEMPLATE_MEMO[query] = names
    lower = {n.lower(): n for n in deck_names}
    return [lower[n.lower()] for n in _TEMPLATE_MEMO[query] if n.lower() in lower]


def combo_to_kit(cb: Combo, db: CardDB, payoffs: dict[str, list[str]],
                 deck_names: set[str] | None = None, engines: bool = False,
                 commanders: list[str] | None = None) -> Kit | None:
    slots, setup, earlier = [], set(), set()
    pre = (cb.prerequisites or "")
    for name in cb.cards:
        zone = cb.zones.get(name, "") or "B"
        cost = _cost(db, name)
        slot = {}
        # Commander Spellbook says where each piece starts: battlefield, hand, graveyard, library,
        # exile, command zone. Each allowed zone is one way to fill the slot.
        if "B" in zone:
            slot[name] = cost
            if _is_permanent(db, name):
                setup.add(name)
                if re.search(re.escape(name) + r"[^.]*(does not|doesn't|do not|don't) have summoning sickness", pre, re.I):
                    earlier.add(name)
        if "H" in zone or "E" in zone or ("C" in zone and name not in slot):
            slot.setdefault(name, 0)
        if "G" in zone:
            slot[name + "@gy"] = 0
        if "L" in zone:
            slot[name + "@lib"] = 0
        slots.append(slot or {name: cost})
    cmd_earlier = bool(cb.needs_commander and commanders and any(
        re.search(re.escape(c) + r"[^.]*(does not|doesn't) have summoning sickness", pre, re.I) for c in commanders))
    # template requirements ("a Zombie", "a permanent castable for {C}"): any matching deck card
    for tname, query, qty in cb.templates:
        if deck_names is None:
            continue
        matches = [m for m in template_cards(query, deck_names, db) if m not in cb.cards]
        if len(matches) < qty:
            return None
        group = {m: _cost(db, m) for m in matches}
        for _ in range(qty):
            slots.append(dict(group))
        setup |= {m for m in matches if _is_permanent(db, m)}
    tags = tags_from_features(cb.produces)
    name = f"Spellbook: {' + '.join(cb.cards)}"
    if not cb.wins:
        group = None
        for feat in cb.produces:
            if DEATH_RE.search(feat) and payoffs.get("death"):
                group = payoffs["death"]
            elif ETB_RE.search(feat) and payoffs.get("etb"):
                group = group or payoffs["etb"]
            elif STORM_RE.search(feat) and payoffs.get("storm"):
                group = group or payoffs["storm"]
            elif re.search(r"infinite [a-z ]*mana", feat, re.I) and payoffs.get("mana"):
                group = group or payoffs["mana"]          # Walking Ballista, Fireball
        if not group:
            if not engines or not tags:
                return None
            # an engine with no payoff: kept so alternate-win cards can use it
            return Kit(name=name, slots=slots, extra=cb.mana_value_needed, commander=cb.needs_commander,
                       setup=setup, produces=tags, engine=True, earlier=earlier, cmd_earlier=cmd_earlier)
        slots.append({n: _cost(db, n) for n in group})
        setup |= {n for n in group if _is_permanent(db, n)}
        return Kit(name=name, slots=slots, extra=cb.mana_value_needed, commander=cb.needs_commander,
                   setup=setup, produces=tags, payoff_slot=len(slots) - 1, earlier=earlier,
                   cmd_earlier=cmd_earlier)
    return Kit(name=name, slots=slots, extra=cb.mana_value_needed,
               commander=cb.needs_commander, enabler=False, setup=setup, produces=tags,
               earlier=earlier, cmd_earlier=cmd_earlier)


def board_state_kit(name: str, cards: list[str], db: CardDB, commander_name: str | None,
                    commander: bool | None = None, enabler: bool = False, extra: int = 0) -> Kit:
    """A user-defined winning board state. Each entry may list alternatives: "Viscera Seer|Carrion Feeder"."""
    slots, setup = [], set()
    needs_cmd = bool(commander)
    for entry in cards:
        alts = [a.strip() for a in entry.split("|") if a.strip()]
        if commander_name and any(a.lower() == commander_name.lower() for a in alts):
            needs_cmd = True
            continue
        slot = {a: _cost(db, a) for a in alts}
        setup |= {a for a in alts if _is_permanent(db, a)}
        slots.append(slot)
    return Kit(name=f"Board state: {name}", slots=slots, extra=extra, commander=needs_cmd,
               enabler=enabler, setup=setup)


def auto_kits(deck: Deck, db: CardDB, engines: bool = True) -> list[Kit]:
    """Winning combos as simulator kits; with engines=True also infinite engines with no payoff
    (marked engine=True, used only for alternate-win cards)."""
    res = spellbook(deck, db=db)
    db.ensure({c for cb in res["included"] for c in cb.cards})
    pay = deck_payoffs(deck, db)
    names = set(deck.main)
    kits, seen = [], set()
    for cb in sorted(res["included"], key=lambda c: -c.popularity):
        dig = any("self-mill" in f.lower() for f in cb.produces)
        if cb.conditional and not (engines and dig and cb.needs_commander):
            continue              # a commander's self-mill engine is kept even with conditions: it only digs
        k = combo_to_kit(cb, db, pay, names, engines=engines, commanders=list(deck.commanders))
        if k is not None and cb.conditional:
            k.engine, k.produces = True, set(k.produces) | {"dig"}
        if k is None:
            continue
        sig = tuple(sorted(tuple(sorted(s)) for s in k.slots))
        if sig in seen:
            continue
        seen.add(sig)
        kits.append(k)
    return kits


def format_report(deck: Deck, db: CardDB, profile_pieces: set[str] | None = None, limit: int = 15) -> str:
    try:
        res = spellbook(deck, db=db)
        sb_error = None
    except FetchError as e:
        res, sb_error = {"included": [], "almost": []}, str(e)
    db.ensure({c for cb in res["included"] + res["almost"] for c in cb.cards})
    pay = deck_payoffs(deck, db)
    L = [f"# Win conditions for {' + '.join(deck.commanders) or 'deck'}", ""]
    if sb_error:
        L += [f"Commander Spellbook couldn't be reached ({sb_error}).",
              "In the web page this is expected: Spellbook doesn't allow browser requests. Run the "
              "'Run goldfish' GitHub Action or the command line for the full report.", ""]

    inc = sorted(res["included"], key=lambda c: (-c.wins, -c.popularity))
    wins = [c for c in inc if c.wins]
    engines = [c for c in inc if not c.wins]
    L.append(f"## Complete in your deck: {len(inc)} combos ({len(wins)} win on their own)")
    for cb in wins[:limit]:
        L.append(f"* {' + '.join(cb.cards)}{' (+ commander)' if cb.needs_commander else ''} — "
                 f"{', '.join(cb.produces[:3])}{'  (conditional: not simulated)' if cb.conditional else ''}  [{cb.url}]")
        if cb.prerequisites:
            L.append(f"    needs: {cb.prerequisites[:160]}")
    if engines:
        L.append("")
        L.append("Engines (infinite something, need a payoff):")
        for cb in engines[:limit]:
            k = combo_to_kit(cb, db, pay)
            fin = (" → wins with " + ", ".join(sorted({n for s in k.slots[-1:] for n in s}))) if k else " → no payoff in deck"
            L.append(f"* {' + '.join(cb.cards)}{' (+ commander)' if cb.needs_commander else ''} — "
                     f"{', '.join(cb.produces[:2])}{fin}")

    L.append("")
    by_missing = defaultdict(list)
    for cb in res["almost"]:
        if len(cb.missing) == 1:
            by_missing[cb.missing[0]].append(cb)
    ranked = sorted(by_missing.items(), key=lambda kv: (-sum(c.wins for c in kv[1]), -max(c.popularity for c in kv[1])))
    L.append(f"## One card away: {len(res['almost'])} combos. Best single additions:")
    for card, cbs in ranked[:limit]:
        best = max(cbs, key=lambda c: c.popularity)
        c = db.get(card)
        gc = " [Game Changer]" if c and c.game_changer else ""
        L.append(f"+ {card}{gc}: completes {len(cbs)} combo(s), {sum(x.wins for x in cbs)} winning — e.g. "
                 f"{' + '.join(best.cards)}  [{best.url}]")

    ec = edhrec_combos(deck)
    if ec:
        L.append("")
        L.append("## Most-played combos for this commander on EDHREC")
        for c in ec[:limit]:
            state = "✓ in deck" if not c["missing"] else "missing " + ", ".join(c["missing"])
            L.append(f"* {' + '.join(c['cards'])} — {state}  [{c['href']}]")

    if profile_pieces is not None:
        L.append("")
        L.append("Lines from your profile are counted separately by the simulator; add the ones above "
                 "with `goldfish sim --auto-wincons` or as [[win]] entries.")
    return "\n".join(L)


def combo_size(cb: Combo) -> int:
    """Cards in the combo, counting the commander if it's needed."""
    return len(cb.cards) + (1 if cb.needs_commander else 0)


def report_data(deck: Deck, db: CardDB, limit: int = 25) -> dict:
    """The win-con report as data, for the web page."""
    try:
        res = spellbook(deck, db=db)
        err = None
    except FetchError as e:
        res, err = {"included": [], "almost": []}, str(e)
    db.ensure({c for cb in res["included"] + res["almost"] for c in cb.cards})
    pay = deck_payoffs(deck, db)

    def card(cb):
        return {"cards": cb.cards, "commander": cb.needs_commander, "produces": cb.produces[:4], "wins": cb.wins,
                "conditional": cb.conditional, "url": cb.url, "needs": cb.prerequisites[:200],
                "mana_value": cb.mana_value_needed, "popularity": cb.popularity}
    inc = sorted(res["included"], key=lambda c: (-c.wins, -c.popularity))
    complete = [card(cb) for cb in inc if cb.wins][:limit]
    engines = []
    for cb in [c for c in inc if not c.wins][:limit]:
        k = combo_to_kit(cb, db, pay)
        d = card(cb)
        d["payoffs"] = sorted({n for s in k.slots[-1:] for n in s}) if k else []
        engines.append(d)
    by_missing = defaultdict(list)
    for cb in res["almost"]:
        if len(cb.missing) == 1:
            by_missing[cb.missing[0]].append(cb)
    ranked = sorted(by_missing.items(), key=lambda kv: (-sum(c.wins for c in kv[1]), -max(c.popularity for c in kv[1])))
    db.ensure({c for c, _ in ranked[:limit]}, prices=True)
    away = []
    for name, cbs in ranked[:limit]:
        best = max(cbs, key=lambda c: c.popularity)
        c = db.get(name)
        away.append({"card": name, "combos": len(cbs), "winning": sum(x.wins for x in cbs), "example": card(best),
                     "game_changer": bool(c and c.game_changer), "price": c.price if c else None,
                     "mv": c.mv if c else None, "type": c.main_type if c else ""})
    return {"kind": "wincons", "error": err, "complete": complete, "engines": engines,
            "total_complete": len(inc), "total_almost": len(res["almost"]), "one_away": away,
            "edhrec": edhrec_combos(deck)[:limit]}


def kits_to_toml(kits: list[Kit]) -> str:
    out = []
    for k in kits:
        slots = ", ".join("{ " + ", ".join(f'"{n}" = {c}' for n, c in s.items()) + " }" for s in k.slots)
        out.append("[[kit]]")
        out.append(f'name = "{k.name}"')
        out.append(f"commander = {str(k.commander).lower()}")
        if k.extra:
            out.append(f"extra = {k.extra}")
        out.append(f"slots = [{slots}]")
        if k.setup:
            out.append("setup = [" + ", ".join(f'"{n}"' for n in sorted(k.setup)) + "]")
        out.append("")
    return "\n".join(out)
