"""Decklist parsing: plain-text pastes (Moxfield/Archidekt/ManaBox/MTGGoldfish/Arena style) and MTGO .dek XML."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field

SECTION_ALIASES = {
    "commander": "commander", "commanders": "commander", "command zone": "commander",
    "deck": "main", "main": "main", "mainboard": "main", "main deck": "main", "maindeck": "main",
    "sideboard": "side", "side": "side", "maybeboard": "maybe", "maybe": "maybe",
    "considering": "maybe", "companion": "side", "tokens": "skip", "token": "skip",
}

LINE_RE = re.compile(
    r"^\s*(?:(?P<qty>\d+)\s*[xX]?\s+)?"         # quantity: "1 ", "1x ", optional
    r"(?P<name>.+?)"                             # card name
    r"(?:\s+\([A-Za-z0-9]{2,6}\)(?:\s+[\w\-★]+)?)?"  # (SET) 123
    r"(?:\s+\*[A-Za-z]+\*)*"                    # *F* / *E*
    r"(?:\s+\[[^\]]*\])?"                        # [Category]
    r"(?:\s+\^[^^]*\^)?"                         # Archidekt ^tag^
    r"\s*$"
)


@dataclass
class Deck:
    commanders: list[str] = field(default_factory=list)
    main: Counter = field(default_factory=Counter)
    side: Counter = field(default_factory=Counter)
    name: str = ""
    source: str = ""
    aliases: list = field(default_factory=list)   # [(as written, card's real name, kind)] from check_names

    @property
    def size(self) -> int:
        return sum(self.main.values()) + len(self.commanders)

    def cards(self) -> list[str]:
        """Main deck as a flat list (commanders excluded)."""
        out = []
        for n, q in self.main.items():
            out += [n] * q
        return out

    def all_names(self) -> set[str]:
        return set(self.main) | set(self.commanders) | set(self.side)

    def to_text(self) -> str:
        lines = [f"{q} {n}" for n, q in sorted(self.main.items())]
        if self.commanders:
            lines += ["", "Commander"] + [f"1 {c}" for c in self.commanders]
        return "\n".join(lines) + "\n"


def _header(line: str) -> str | None:
    s = line.strip().strip("/").strip().rstrip(":").strip().lower()
    s = re.sub(r"\s*\(\d+\)$", "", s)   # "Commander (1)"
    return SECTION_ALIASES.get(s)


def parse_text(text: str, commander: list[str] | None = None) -> Deck:
    deck = Deck()
    section = "main"
    blocks: list[list[tuple[str, int, str]]] = [[]]   # (name, qty, section) split on blank lines
    explicit_cmdr = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if blocks[-1]:
                blocks.append([])
            continue
        if line.startswith("#"):
            continue
        h = _header(line)
        if h:
            section = h
            explicit_cmdr |= h == "commander"
            if blocks[-1]:
                blocks.append([])
            continue
        if line.startswith("//"):
            continue
        m = LINE_RE.match(line)
        if not m:
            continue
        qty = int(m.group("qty") or 1)
        name = m.group("name").strip()
        tag = (m.group(0) or "")
        if "*CMDR*" in tag.upper() or "[commander" in tag.lower():
            blocks[-1].append((name, qty, "commander"))
            explicit_cmdr = True
        else:
            blocks[-1].append((name, qty, section))
    blocks = [b for b in blocks if b]

    # No explicit commander: a trailing block of 1-2 cards after a ~98-99 card list is the commander
    # (this is how Moxfield, MTGGoldfish and most "copy as text" exports end).
    if not explicit_cmdr and not commander and len(blocks) >= 2:
        last = blocks[-1]
        rest = sum(q for b in blocks[:-1] for (_, q, s) in b if s == "main")
        if 1 <= len(last) <= 2 and all(q == 1 for _, q, _ in last) and 95 <= rest + len(last) <= 101:
            blocks[-1] = [(n, q, "commander") for n, q, _ in last]

    for b in blocks:
        for name, qty, sec in b:
            if sec == "commander":
                deck.commanders.append(name)
            elif sec == "main":
                deck.main[name] += qty
            elif sec in ("side", "maybe"):
                deck.side[name] += qty
    if commander:
        for c in commander:
            if c in deck.main:
                deck.main[c] -= 1
                if deck.main[c] <= 0:
                    del deck.main[c]
        deck.commanders = list(commander)
    return deck


def parse_dek(xml_text: str, commander: list[str] | None = None) -> Deck:
    """MTGO .dek file. MTGO keeps the commander in the sideboard for Commander decks."""
    root = ET.fromstring(xml_text)
    deck = Deck()
    for c in root.iter("Cards"):
        name = c.get("Name", "").strip()
        qty = int(c.get("Quantity", "1"))
        if c.get("Sideboard", "false").lower() == "true":
            deck.side[name] += qty
        else:
            deck.main[name] += qty
    if commander:
        deck.commanders = list(commander)
        for x in commander:
            deck.side.pop(x, None)
    elif 1 <= sum(deck.side.values()) <= 2 and 97 <= sum(deck.main.values()) <= 99:
        deck.commanders = list(deck.side)
        deck.side = Counter()
    return deck


# Alternate (Secret Lair / Universes Beyond) names Scryfall doesn't know yet: written name -> Oracle name
KNOWN_ALIASES = {
    "the transporter": "Conjurer's Closet",
}


def check_names(deck: Deck, db, singleton: bool | None = None) -> list[tuple[str, str, str]]:
    """Put every card under its real (Oracle) name and say what changed.

    kinds: "alternate name" (a Universes Beyond/Within or flavour name, e.g. Starfleet HQ, Under Assault
    is Phyrexian Tower), "spelling" (a close misspelling or a front-face-only name), "duplicate" (the
    same card listed twice under different names in a singleton deck), "unknown" (Scryfall has no card
    by that name). The deck is changed in place; the list is also kept on deck.aliases."""
    import difflib
    from .cards import norm
    notes = []
    for zone in ("main", "side"):
        old = getattr(deck, zone)
        if any(n.lower() in KNOWN_ALIASES for n in old):
            new = Counter()
            for n, q in old.items():
                r = KNOWN_ALIASES.get(n.lower(), n)
                if r != n:
                    notes.append((n, r, "alternate name"))
                new[r] += q
            setattr(deck, zone, new)
    deck.commanders = [KNOWN_ALIASES.get(n.lower(), n) for n in deck.commanders]
    names = set(deck.main) | set(deck.side) | set(deck.commanders)
    unknown = set(db.ensure(names))

    def real(n):
        c = db.get(n)
        if c is None:
            return n
        if norm(c.name) == norm(n) or norm(c.name.split(" // ")[0]) == norm(n):
            return c.name if norm(c.name) == norm(n) else n      # keep the front face as written
        ratio = difflib.SequenceMatcher(None, norm(n), norm(c.name)).ratio()
        notes.append((n, c.name, "spelling" if ratio >= 0.8 else "alternate name"))
        return c.name
    for zone in ("main", "side"):
        old = getattr(deck, zone)
        new = Counter()
        for n, q in old.items():
            r = real(n)
            if r in new and singleton is not False and zone == "main" and (singleton or deck.commanders):
                notes.append((n, r, "duplicate"))
            new[r] += q
        setattr(deck, zone, new)
    deck.commanders = [real(n) for n in deck.commanders]
    for n in sorted(unknown):
        notes.append((n, n, "unknown"))
    seen, out = set(), []
    for x in notes:
        if x not in seen:
            seen.add(x)
            out.append(x)
    deck.aliases = out
    return out


def describe_names(notes) -> list[str]:
    out = []
    for written, real, kind in notes:
        if kind == "unknown":
            out.append(f"\"{written}\" isn't a card Scryfall knows: it's counted as a blank")
        elif kind == "duplicate":
            out.append(f"\"{written}\" is {real}, which is already in the list (two copies in a singleton deck)")
        elif kind == "alternate name":
            out.append(f"\"{written}\" is an alternate name for {real}: counted as {real}")
        else:
            out.append(f"\"{written}\" read as {real}")
    return out
