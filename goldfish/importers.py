"""Load a deck from a pasted list, a file, or a URL (Moxfield, Archidekt, MTGGoldfish, ManaBox, MTGO)."""

from __future__ import annotations

import html
import json
import os
import re
import sys
from collections import Counter

from .decklist import Deck, parse_dek, parse_text
from .net import FetchError, fetch_json, fetch_text


class ImportFailed(RuntimeError):
    pass


def load_deck(source: str, commander: list[str] | None = None) -> Deck:
    """source: '-' for stdin, a file path (.txt/.dek), a URL, or the decklist text itself."""
    if source == "-":
        return parse_text(sys.stdin.read(), commander)
    if re.match(r"https?://", source.strip()):
        deck = load_url(source.strip(), commander)
        deck.source = source.strip()
        return deck
    if "\n" not in source and os.path.exists(source):
        with open(source, encoding="utf-8", errors="replace") as f:
            text = f.read()
        if source.lower().endswith(".dek") or text.lstrip().startswith("<?xml"):
            return parse_dek(text, commander)
        return parse_text(text, commander)
    return parse_text(source, commander)


def load_url(url: str, commander=None) -> Deck:
    host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0].lower()
    if "moxfield.com" in host:
        return _moxfield(url, commander)
    if "archidekt.com" in host:
        return _archidekt(url, commander)
    if "mtggoldfish.com" in host:
        return _goldfish(url, commander)
    if "manabox.app" in host:
        return _manabox(url, commander)
    if "mtgo.com" in host:
        return _mtgo(url, commander)
    # Unknown site: if it serves plain text, try to parse it.
    return parse_text(fetch_text(url), commander)


def _id(url: str, pattern: str) -> str:
    m = re.search(pattern, url)
    if not m:
        raise ImportFailed(f"Couldn't find a deck id in {url}")
    return m.group(1)


# --- Moxfield -------------------------------------------------------------
def _moxfield(url, commander):
    deck_id = _id(url, r"moxfield\.com/decks/([A-Za-z0-9_\-]+)")
    try:
        d = fetch_json(f"https://api2.moxfield.com/v3/decks/all/{deck_id}", browser=True)
    except FetchError as e:
        raise ImportFailed(
            f"Moxfield refused the request ({e}). Moxfield blocks most scripts: open the deck, "
            "choose More -> Export -> Copy for MTGO/Arena, and paste the text instead."
        ) from e
    deck = Deck(name=d.get("name", ""))
    boards = d.get("boards") or {
        "mainboard": {"cards": d.get("mainboard", {})},
        "commanders": {"cards": d.get("commanders", {})},
        "sideboard": {"cards": d.get("sideboard", {})},
    }
    for board, target in (("mainboard", "main"), ("commanders", "commander"), ("companions", "side"),
                          ("sideboard", "side"), ("maybeboard", "side")):
        for entry in (boards.get(board) or {}).get("cards", {}).values():
            name = entry["card"]["name"]
            q = int(entry.get("quantity", 1))
            if target == "commander":
                deck.commanders.append(name)
            elif target == "main":
                deck.main[name] += q
            else:
                deck.side[name] += q
    if commander:
        deck.commanders = list(commander)
    return deck


# --- Archidekt ------------------------------------------------------------
def _archidekt(url, commander):
    deck_id = _id(url, r"archidekt\.com/(?:api/)?decks/(\d+)")
    d = fetch_json(f"https://archidekt.com/api/decks/{deck_id}/")
    excluded = {c["name"] for c in d.get("categories", []) if not c.get("includedInDeck", True)}
    deck = Deck(name=d.get("name", ""))
    for c in d.get("cards", []):
        name = c["card"]["oracleCard"]["name"]
        q = int(c.get("quantity", 1))
        cats = set(c.get("categories") or [])
        if "Commander" in cats:
            deck.commanders.append(name)
        elif cats & excluded or cats & {"Maybeboard", "Sideboard"}:
            deck.side[name] += q
        else:
            deck.main[name] += q
    if commander:
        deck.commanders = list(commander)
    return deck


# --- MTGGoldfish ----------------------------------------------------------
def _goldfish(url, commander):
    deck_id = _id(url, r"mtggoldfish\.com/deck/(?:download/)?(\d+)")
    try:
        text = fetch_text(f"https://www.mtggoldfish.com/deck/download/{deck_id}", browser=True)
    except FetchError as e:
        raise ImportFailed(
            f"MTGGoldfish refused the request ({e}). On the deck page choose Download -> Text "
            "and pass the file, or paste the list."
        ) from e
    # Goldfish's download is "qty name" lines with the sideboard after a blank line.
    # For Commander decks the commander usually sits in that trailing block.
    return parse_text(text, commander)


# --- ManaBox --------------------------------------------------------------
def _manabox(url, commander):
    page = fetch_text(url, browser=True)
    deck = Deck()
    # ManaBox share pages are rendered server-side; look for embedded JSON with card names/quantities.
    for m in re.finditer(r'\{[^{}]*"name"\s*:\s*"([^"]+)"[^{}]*"quantity"\s*:\s*(\d+)[^{}]*\}', page):
        blob = m.group(0)
        name, q = html.unescape(m.group(1)), int(m.group(2))
        if re.search(r'"(board|section|category)"\s*:\s*"(commander|commanders)"', blob, re.I):
            deck.commanders.append(name)
        elif re.search(r'"(board|section|category)"\s*:\s*"(sideboard|maybeboard|considering)"', blob, re.I):
            deck.side[name] += q
        else:
            deck.main[name] += q
    if not deck.main:
        # Fall back to visible "1 Card Name" lines in the page text.
        text = html.unescape(re.sub(r"<[^>]+>", "\n", page))
        guess = parse_text("\n".join(l for l in text.splitlines() if re.match(r"\s*\d+x?\s+\S", l)), commander)
        if sum(guess.main.values()) >= 40:
            return guess
        raise ImportFailed(
            "Couldn't read that ManaBox page. In ManaBox open the deck, tap Share -> Copy as text, "
            "and paste the list instead."
        )
    if commander:
        deck.commanders = list(commander)
    return deck


# --- MTGO -----------------------------------------------------------------
def _mtgo(url, commander):
    """mtgo.com/decklist/... event pages embed the lists as JSON. Uses the first deck unless the
    URL has #<player> on the end."""
    page = fetch_text(url, browser=True)
    m = re.search(r"window\.MTGO\.decklists\.data\s*=\s*(\{.*?\});\s*\n", page, re.S)
    if not m:
        raise ImportFailed("Couldn't find decklist data on that MTGO page. Export a .dek file from "
                           "the MTGO client and pass the file instead.")
    data = json.loads(m.group(1))
    decks = data.get("decklists") or []
    want = url.split("#", 1)[1].lower() if "#" in url else None
    chosen = next((d for d in decks if want and d.get("player", "").lower() == want), decks[0] if decks else None)
    if not chosen:
        raise ImportFailed("That MTGO page has no decklists.")
    deck = Deck(name=chosen.get("player", ""))
    for c in chosen.get("main_deck", []):
        deck.main[c["card_attributes"]["card_name"]] += int(c.get("qty", 1))
    side = Counter()
    for c in chosen.get("sideboard_deck", []):
        side[c["card_attributes"]["card_name"]] += int(c.get("qty", 1))
    if commander:
        deck.commanders = list(commander)
    elif 1 <= sum(side.values()) <= 2:
        deck.commanders = list(side)
    else:
        deck.side = side
    return deck
