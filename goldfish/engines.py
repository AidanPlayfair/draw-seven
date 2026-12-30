"""Deck engines read from card text, for any deck in any format.

  death-copy engines  "whenever (another) (nontoken) [Type] creature you control dies, create two
                      tokens that are copies of it" (Uugguu), on the commander or in the deck
  type enablers       make your creatures the type an engine cares about (Maskwood Nexus,
                      Arcane Adaptation, Leyline of Transformation, Conspiracy, Xenograft,
                      Unnatural Selection, Artificial Evolution); changelings already qualify
  sac outlets         "sacrifice a creature:" with no mana cost (Viscera Seer, Phyrexian Altar,
                      Phyrexian Tower) and sacrifice spells (Culling the Weak, Sacrifice)
  ETB drains          "when this enters, each opponent loses X life, where X is your devotion"
                      (Gray Merchant) or a fixed amount
  tutor bursts        an engine plus a creature that tutors when it enters (Spellseeker,
                      Rune-Scarred Demon): the creature and its token copies tutor 1 + N times,
                      which is enough to assemble a combo the deck already has (Spellseeker into
                      Scholar of the Ages). New kits are built for those.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .profile import _NUM, Kit, Profile, Tutor, base_name, finds_match

COLORS = {"white": "W", "blue": "U", "black": "B", "red": "R", "green": "G"}


def _o(c) -> str:
    o = re.sub(r"\([^)]*\)", "", (c.oracle or "").lower().replace("\n", " ")) if c else ""
    o = o.replace(c.name.lower(), "~") if c else o
    if c and "," in c.name and "legendary" in c.type_line.lower():
        o = re.sub(r"\b" + re.escape(c.name.split(",")[0].lower()) + r"\b", "~", o)
    return re.sub(r"\bthis (creature|artifact|enchantment|permanent|card)\b", "~", o)


@dataclass
class CopyEngine:
    card: str
    commander: bool
    copies: int
    ctype: str | None        # creature type it cares about (None: any creature)
    nontoken: bool


def copy_engines(cards: dict, commanders: list[str]) -> list[CopyEngine]:
    out = []
    for n, c in cards.items():
        o = _o(c)
        m = re.search(r"whenever (another )?(nontoken )?([a-z]+ )?creature you control dies, create (a|one|two|three) "
                      r"tokens? that (?:are|is|'s) (?:a )?cop(?:y|ies) of (?:that creature|it)", o)
        if m:
            t = (m.group(3) or "").strip()
            out.append(CopyEngine(n, n in commanders, _NUM[m.group(4)], t or None, bool(m.group(2))))
    return out


def is_type_enabler(c) -> bool:
    o = _o(c)
    return bool(re.search(r"creatures you control are (every creature type|the chosen type|.{0,40}in addition)|"
                          r"(each|all) creatures?[^.]* (are|is) (every creature type|the chosen type)|"
                          r"is every creature type|becomes? the creature type of your choice|"
                          r"replacing all instances of one (color word|creature type)", o))


def qualifies(c, eng: CopyEngine) -> bool:
    if c is None or not c.is_type("creature"):
        return False
    if eng.ctype is None:
        return True
    return eng.ctype in c.type_line.lower() or "Changeling" in (c.keywords or []) or "changeling" in _o(c)


def sac_outlet(c) -> str | None:
    """'free' (repeatable, no mana), 'spell' (one sacrifice), or None."""
    o = _o(c)
    if c.is_type("instant") or c.is_type("sorcery"):
        if re.search(r"as an additional cost to cast this spell, sacrifice a creature", o):
            return "spell"
        return None
    m = re.search(r"((?:\{[^}]+\}, )*)sacrifice (a|another) creature: ", o)
    if m and not re.search(r"\{\d+\}|\{[wubrg]\}", m.group(1) or ""):
        return "free"
    return None


def etb_drain(c) -> tuple[int, str] | None:
    """(fixed amount, devotion colour) for 'when ~ enters, each opponent loses ...'."""
    o = _o(c)
    m = re.search(r"when ~ enters[^.]*each opponent loses (\w+) life([^.]*where x is your devotion to (\w+))?", o)
    if not m:
        m2 = re.search(r"when ~ enters[^.]*deals (\w+) damage to each opponent", o)
        if not m2:
            return None
        return (_NUM.get(m2.group(1)) or (int(m2.group(1)) if m2.group(1).isdigit() else 0), "")
    if m.group(1) == "x" and m.group(3) in COLORS:
        return (0, COLORS[m.group(3)])
    n = _NUM.get(m.group(1)) or (int(m.group(1)) if m.group(1).isdigit() else 0)
    return (n, "") if n else None


def add_enablers(p: Profile, cards: dict, engines: list[CopyEngine]) -> list[str]:
    """Type-changing cards count as enablers when an engine cares about a creature type."""
    if not any(e.ctype for e in engines):
        return []
    out = []
    for n, c in cards.items():
        if n in p.enablers or n in p.free_enablers or not is_type_enabler(c):
            continue
        o = _o(c)
        cost = int(c.mv)
        act = re.search(r"\{(\d)\}: target creature becomes", o)
        if act:
            cost += 2 * int(act.group(1))      # a couple of activations
        p.enablers[n] = cost
        out.append(n)
    return out


def burst_kits(p: Profile, cards: dict, commanders: list[str], engines: list[CopyEngine], db, limit: int = 90,
               per_tutor: int = 6) -> list[Kit]:
    """Engine + ETB-tutor creature: the creature and its token copies tutor 1 + N times. For each win
    line the deck already has whose pieces those tutors can find (a graveyard piece counts as a
    graveyard tutor plus the card), make a kit: the creature, the found pieces from the library, and
    the line's other pieces as usual."""
    out = []
    if not engines:
        return out
    eng = max(engines, key=lambda e: e.copies)
    etb_tutors = []
    for t in p.tutors:
        c = cards.get(t.name)
        if c is None or not c.is_type("creature") or t.timing in ("graveyard", "battlefield"):
            continue
        if not re.search(r"when ~ (enters|exploits a creature)(?:[^.]*\.)?[^.]*search your library", _o(c)):
            continue
        etb_tutors.append((t, c))
    if not etb_tutors:
        return out
    gy_tutors = [t for t in p.tutors if t.timing == "graveyard"]
    reanim = {n for n, c in cards.items() if re.search(r"(return|puts?)[^.]*creature cards?[^.]*(from|of) (your|a|their) graveyards? (to|onto) the battlefield", _o(c))}
    outlets = {n: sac_outlet(c) for n, c in cards.items() if sac_outlet(c)}
    in_deck = set(cards)
    seen = set()
    for t, tc in sorted(etb_tutors, key=lambda x: x[1].mv):     # cheapest tutor creatures first
        hits = 1 + eng.copies
        made = 0
        enabler = eng.ctype is not None and not qualifies(tc, eng)

        def findable(name):
            c = cards.get(name) or db.get(name)
            return c is not None and name in in_deck and finds_match(t.finds, c)
        for k in sorted(p.kits, key=lambda k: len(k.slots)):
            if k.engine or k.name.startswith("Burst:"):
                continue
            found, rest, extra, used = [], [], 0, 0
            taken = set()                              # each card can only be found once
            for slot in k.slots:
                best = None
                for name, cost in slot.items():
                    real = base_name(name)
                    if real not in in_deck:
                        continue
                    if real in taken:
                        continue
                    if name.endswith("@gy"):
                        g = next((g for g in gy_tutors if g.name not in taken and findable(g.name)
                                  and finds_match(g.finds, cards.get(real) or db.get(real))), None)
                        if g:
                            best = ("gy", real, g.name, g.cost)
                            break
                    elif findable(real):
                        c = cards.get(real)
                        best = ("find", real, None, int(c.mv) if c else cost)
                        break
                if best is None or (best[0] == "find" and best[3] >= 5):
                    # a creature piece can come from the graveyard: graveyard tutor + a reanimation spell
                    # the burst also finds (or one already in the line, like Shallow Grave)
                    for name in slot:
                        real = base_name(name)
                        c = cards.get(real)
                        if c is None or not c.is_type("creature") or real not in in_deck:
                            continue
                        g = next((g for g in gy_tutors if g.name not in taken and findable(g.name) and finds_match(g.finds, c)), None)
                        line_has = any(base_name(x) in reanim for s2 in k.slots for x in s2)
                        if g and line_has and (best is None or g.cost < best[3]):
                            best = ("gy", real, g.name, g.cost)
                            break
                if best and used + 1 <= hits:
                    used += 1
                    found.append(best)
                    taken |= {best[1]} | ({best[2]} if best[2] else set())
                    extra += best[3]
                else:
                    rest.append(slot)
            # a loop that recurs instants and sorceries (Scholar of the Ages) and a graveyard tutor it
            # found can fetch the payoff too: loop Entomb onto Tendrils, or Entomb + Unearth a drainer
            loop_spells = any(re.search(r"return[^.]*(instant|sorcery)[^.]*cards? from your graveyard to your hand",
                                        _o(cards.get(base_name(x)))) for s2 in k.slots for x in s2 if cards.get(base_name(x)))
            has_gy = any(f[2] or f[0] == "gy" for f in found) or any(f[1] in {g.name for g in gy_tutors} for f in found)
            if loop_spells and has_gy and k.payoff_slot is not None and "mana" in k.produces:
                pay = k.slots[k.payoff_slot]
                rest = [r for r in rest if r is not pay]
                found.append(("loop", "/".join(sorted(base_name(x) for x in pay)), None, 0))
            if not found or len(found) < len(k.slots) - 1:
                continue                       # the burst must do most of the work
            # something has to sacrifice the creature: a found sacrifice spell, or an outlet
            found_names = {f[1] for f in found if f[0] != "loop"} | {f[2] for f in found if f[2]}
            outlet_found = any(outlets.get(n) for n in found_names)
            key = (t.name, tuple(sorted(found_names)))
            if key in seen:
                continue
            seen.add(key)
            slots = [{t.name: int(tc.mv)}]
            for kind, real, g, _ in found:
                if kind == "loop":                     # payoff fetched by the loop: any one in the deck
                    slots.append({x + "@lib": 0 for x in real.split("/")})
                    continue
                slots.append({real + "@lib": 0})
                if g:
                    slots.append({g + "@lib": 0})
            slots += [dict(s) for s in rest]
            if not outlet_found:
                opts = {n: (0 if v == "free" and cards[n].is_land else int(cards[n].mv)) for n, v in outlets.items()}
                if not opts:
                    continue
                slots.append(opts)
            gains = sum(int(p.oneshot.get(n, {}).get("gain", 0)) for n in found_names)
            label = ", ".join(sorted(found_names))
            ex = max(0, extra - gains - 1)
            setup = {n for s in rest for n in s} | {t.name}
            out.append(Kit(f"Burst: {t.name} finds {label}", slots, extra=ex, commander=eng.commander,
                           enabler=enabler, setup=setup, produces=set(k.produces)))
            # other ways to get the tutor creature onto the battlefield
            body = slots[1:]
            rean = {n: int(cards[n].mv) for n in reanim if n not in found_names and _reanimates(cards[n], tc)}
            if rean:                                   # Entomb / self-mill it, then Reanimate / Exhume / Necromancy
                out.append(Kit(f"Burst: {t.name} (reanimated) finds {label}", [{t.name + "@gy": 0}, rean] + body,
                               extra=ex, commander=eng.commander, enabler=enabler, setup=setup - {t.name},
                               produces=set(k.produces)))
                for led, o in p.oneshot.items():       # Lion's Eye Diamond: discard it, reanimate with the mana
                    if o.get("empties_hand") and led in in_deck:
                        out.append(Kit(f"Burst: {t.name} + {led} + reanimation finds {label}",
                                       [{t.name: 0}, {led: 0}, rean] + body, extra=ex, commander=eng.commander,
                                       enabler=enabler, setup=setup - {t.name}, produces=set(k.produces)))
            if enabler:                                # a changeling clone of it doesn't need an enabler
                ch = {n: int(cards[n].mv) for n, c in cards.items() if _changeling_clone(c)}
                if ch:
                    out.append(Kit(f"Burst: {t.name} + changeling clone finds {label}", [{t.name: int(tc.mv)}, ch] + body,
                                   extra=ex, commander=eng.commander, enabler=False, setup=setup | set(ch),
                                   produces=set(k.produces)))
            made += 1
            if len(out) >= limit:
                return out
            if made >= per_tutor:
                break
    return out


def _reanimates(r, target) -> bool:
    """Can this reanimation spell return the target? (Unearth: mana value 3 or less.)"""
    m = re.search(r"mana value (\d+) or less", _o(r))
    return target is not None and (not m or target.mv <= int(m.group(1)))


def _changeling_clone(c) -> bool:
    from .profile import is_clone
    return c is not None and is_clone(c) and ("Changeling" in (c.keywords or []) or "changeling" in _o(c))


def prepare(p: Profile, cards: dict, commanders: list[str], db) -> list[str]:
    """Read engines off the deck and add what they imply to the profile. Returns notes."""
    allc = dict(cards)
    for n in commanders:
        if db.get(n):
            allc[n] = db.get(n)
    engines = copy_engines(allc, commanders)
    notes = []
    if engines:
        notes.append("copy engine: " + ", ".join(f"{e.card} ({e.copies} copies of dying {e.ctype or 'creatures'})" for e in engines))
        en = add_enablers(p, cards, engines)
        if en:
            notes.append("type enablers: " + ", ".join(en))
        have = {k.name for k in p.kits}
        bk = [k for k in burst_kits(p, cards, commanders, engines, db) if k.name not in have]
        if bk:
            p.kits += bk
            notes.append(f"{len(bk)} tutor-burst lines")
    p.copy_engines = engines
    return notes
