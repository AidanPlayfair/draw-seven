"""Format presets: deck size, life, opponents, mulligans, play/draw and the Scryfall legality key."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Format:
    key: str
    name: str
    deck_size: int            # cards in the library at the start (commanders excluded)
    life: int
    opponents: int
    free_mulligan: bool       # multiplayer Commander: first mulligan is free
    on_play_default: bool     # 1v1: the starting player skips the first draw
    singleton: bool
    commander: bool           # uses a commander / oathbreaker in the command zone
    legality: str             # Scryfall legality key
    edhrec: bool = False      # EDHREC has commander data for it

    @property
    def multiplayer(self) -> bool:
        return self.opponents > 1


FORMATS = {f.key: f for f in [
    Format("commander", "Commander (multiplayer)", 99, 40, 3, True, False, True, True, "commander", True),
    Format("cedh", "cEDH (multiplayer Commander)", 99, 40, 3, True, False, True, True, "commander", True),
    Format("duel", "Duel Commander (1v1)", 99, 20, 1, False, True, True, True, "duel", True),
    Format("brawl", "Brawl (1v1)", 59, 25, 1, False, True, True, True, "brawl", True),
    Format("standardbrawl", "Standard Brawl (1v1)", 59, 25, 1, False, True, True, True, "standardbrawl", True),
    Format("oathbreaker", "Oathbreaker (multiplayer)", 58, 20, 3, True, False, True, True, "oathbreaker"),
    Format("paupercommander", "Pauper Commander", 99, 30, 3, True, False, True, True, "paupercommander"),
    Format("predh", "PreDH", 99, 40, 3, True, False, True, True, "predh", True),
    Format("standard", "Standard", 60, 20, 1, False, True, False, False, "standard"),
    Format("pioneer", "Pioneer", 60, 20, 1, False, True, False, False, "pioneer"),
    Format("modern", "Modern", 60, 20, 1, False, True, False, False, "modern"),
    Format("legacy", "Legacy", 60, 20, 1, False, True, False, False, "legacy"),
    Format("vintage", "Vintage", 60, 20, 1, False, True, False, False, "vintage"),
    Format("pauper", "Pauper", 60, 20, 1, False, True, False, False, "pauper"),
    Format("premodern", "Premodern", 60, 20, 1, False, True, False, False, "premodern"),
    Format("timeless", "Timeless", 60, 20, 1, False, True, False, False, "timeless"),
    Format("historic", "Historic", 60, 20, 1, False, True, False, False, "historic"),
    Format("limited", "Limited (draft / sealed)", 40, 20, 1, False, True, False, False, ""),
    Format("constructed", "Constructed (60 cards, no legality check)", 60, 20, 1, False, True, False, False, ""),
]}


def guess_format(deck) -> Format:
    """From the list itself: a commander and ~100 cards means Commander; 40 means Limited; else 60-card."""
    n = sum(deck.main.values())
    if deck.commanders:
        if n <= 60:
            return FORMATS["oathbreaker"] if len(deck.commanders) == 2 and n <= 58 else FORMATS["brawl"]
        return FORMATS["commander"]
    if n <= 45:
        return FORMATS["limited"]
    return FORMATS["constructed"]


def legality_problems(deck, db, fmt: Format) -> list[str]:
    """Deck-size, copy-count and Scryfall legality problems for the format."""
    out = []
    n = sum(deck.main.values()) + len(deck.commanders)
    want = fmt.deck_size + (len(deck.commanders) if fmt.commander else 0)
    if fmt.commander and n != want and fmt.key not in ("oathbreaker",):
        out.append(f"{n} cards (incl. commander); {fmt.name} decks have {want}")
    elif not fmt.commander and n < fmt.deck_size:
        out.append(f"{n} cards; {fmt.name} decks need at least {fmt.deck_size}")
    for name, q in deck.main.items():
        c = db.get(name)
        basic = c is not None and "basic" in c.type_line.lower()
        relentless = c is not None and "a deck can have any number of cards named" in c.oracle.lower()
        if basic or relentless:
            continue
        limit = 1 if fmt.singleton else 4
        if q > limit:
            out.append(f"{q} copies of {name} (max {limit})")
    if fmt.legality:
        for name in sorted(set(deck.main) | set(deck.commanders)):
            c = db.get(name)
            if c is None or not c.legalities:
                continue
            status = c.legalities.get(fmt.legality, "not_legal")
            if status not in ("legal", "restricted"):
                out.append(f"{name} is {status.replace('_', ' ')} in {fmt.name}")
            elif status == "restricted" and deck.main.get(name, 0) > 1:
                out.append(f"{name} is restricted in {fmt.name} (max 1)")
    return out
