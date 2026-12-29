"""Non-combo win states: alternate-win cards fed by infinite engines, and damage thresholds."""

from __future__ import annotations

import re

from .profile import AltWin, Kit, Threshold

# Commander Spellbook feature names -> resource tags
FEATURE_TAGS = [
    (r"infinite .*mana", "mana"),
    (r"infinite lifegain", "life"),
    (r"infinite (creature tokens|tokens|creature etb)", "creatures"),
    (r"infinite (death|creature ltb|creature sacrifice)", "death"),
    (r"infinite (card )?draw", "draw"),
    (r"infinite treasure", "treasures"),
    (r"infinite artifact", "artifacts"),
    (r"infinite storm", "storm"),
    (r"infinite (creature )?etb", "etb"),
    (r"infinite self-mill|mill your (entire )?library", "dig"),
]


def tags_from_features(features) -> set[str]:
    out = set()
    for f in features:
        for pat, tag in FEATURE_TAGS:
            if re.search(pat, f, re.I) and not f.lower().startswith("near-infinite"):
                out.add(tag)
    return out


# Alternate-win cards and what they need. Used automatically when the card is in the deck.
# (Cards whose condition is a specific board, like Biovisionary or Thassa's Oracle, are better
# covered by Commander Spellbook combos.)
ALT_WIN_CATALOG: dict[str, tuple[str, bool]] = {
    "Helix Pinnacle": ("mana", True),
    "Felidar Sovereign": ("life", True),
    "Test of Endurance": ("life", True),
    "Chance Encounter": ("storm", True),          # needs coin flips; storm-style engines stand in
    "Laboratory Maniac": ("draw", False),
    "Jace, Wielder of Mysteries": ("draw", False),
    "Epic Struggle": ("creatures", True),
    "Mortal Combat": ("death", True),
    "Revel in Riches": ("treasures", True),
    "Hellkite Tyrant": ("artifacts", True),
    "Mechanized Production": ("artifacts", True),
    "Simic Ascendancy": ("etb", True),
    "Halo Fountain": ("mana", False),
    "Approach of the Second Sun": ("mana", False),
}


def parse_alt(spec: str) -> AltWin:
    """"Helix Pinnacle=mana" or "Helix Pinnacle=mana@upkeep"."""
    card, _, needs = spec.partition("=")
    upkeep = needs.endswith("@upkeep")
    needs = needs.replace("@upkeep", "").strip()
    if not needs and card.strip() in ALT_WIN_CATALOG:
        needs, upkeep = ALT_WIN_CATALOG[card.strip()]
    if not needs:
        raise ValueError(f"Say what {card.strip()!r} needs, e.g. \"{card.strip()}=mana\"")
    return AltWin(card.strip(), needs, upkeep)


def catalog_altwins(deck_cards) -> list[AltWin]:
    return [AltWin(c, *ALT_WIN_CATALOG[c]) for c in sorted(set(deck_cards)) if c in ALT_WIN_CATALOG]


def derive_altwin_kits(kits: list[Kit], altwins: list[AltWin], db) -> list[Kit]:
    """For every alt-win card and every kit that produces what it needs, a kit for 'engine + card'."""
    out, seen = [], set()
    for a in altwins:
        c = db.get(a.card)
        cost = int(c.mv) if c else 3
        perm = bool(c) and not (c.is_type("instant") or c.is_type("sorcery"))
        for k in kits:
            if a.needs not in k.produces:
                continue
            # the alt-win card replaces the kit's payoff (Blood Artist etc.), if it has one
            slots = [dict(s) for i, s in enumerate(k.slots)
                     if k.payoff_slot is None or i != (k.payoff_slot % len(k.slots))]
            slots.append({a.card: cost})
            sig = (a.card, tuple(sorted(tuple(sorted(x)) for x in slots)))
            if sig in seen:
                continue
            seen.add(sig)
            out.append(Kit(
                name=f"{a.card} + {k.name.replace('Spellbook: ', '')}" + (" (wins next upkeep)" if a.upkeep else ""),
                slots=slots, extra=k.extra, commander=k.commander, enabler=k.enabler,
                setup=set(k.setup) | ({a.card} if perm else set()), produces=set(k.produces)))
    return out


def default_amount(t: Threshold, life: int | None, opponents: int | None) -> int:
    life, opponents = life or 40, opponents or 3
    if t.amount is not None:
        return int(t.amount)
    if t.kind == "commander_damage":
        return 21
    return life * opponents
