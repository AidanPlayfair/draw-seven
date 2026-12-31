"""Card data from Scryfall, cached on disk."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.parse
from dataclasses import dataclass, field

from .net import fetch_json, FetchError

CACHE_DIR = os.path.expanduser(os.environ.get("EDH_GOLDFISH_CACHE", "~/.cache/edh-goldfish"))
SCRYFALL = "https://api.scryfall.com"
WUBRG = "WUBRG"
SCHEMA = 3          # bump when Card gains fields, so stale cached entries get refetched


def norm(name: str) -> str:
    """Normalise a card name for lookups (case, curly quotes, split-card spacing)."""
    n = name.strip().replace("\u2019", "'").replace("\u2018", "'")
    n = re.sub(r"\s*/{1,2}\s*", " // ", n)
    return n.lower()


@dataclass
class Card:
    name: str
    mv: float = 0
    type_line: str = ""
    mana_cost: str = ""
    colors: str = ""
    color_identity: str = ""
    produced: str = ""          # colours this card can produce, e.g. "BGU" or "C"
    oracle: str = ""
    game_changer: bool = False
    edhrec_rank: int | None = None
    keywords: list = field(default_factory=list)
    power: float | None = None        # creature power (None for non-creatures, 0 for */*)
    toughness: float | None = None
    rarity: str = ""
    set: str = ""
    legalities: dict = field(default_factory=dict)   # Scryfall format -> legal / not_legal / banned / restricted
    price: float | None = None        # cheapest USD price on Scryfall (None = unknown)
    priced: bool = False              # True once Scryfall price data has been read
    schema: int = 0                   # cache format version (see SCHEMA)

    # --- type helpers ---------------------------------------------------
    @property
    def front_type(self) -> str:
        return self.type_line.split(" // ")[0]

    def is_type(self, t: str) -> bool:
        ft = self.__dict__.get("_ft")
        if ft is None or ft[0] is not self.type_line:     # cached lower-case front type (type_line can change)
            ft = (self.type_line, self.type_line.split(" // ")[0].lower())
            self.__dict__["_ft"] = ft
        return t.lower() in ft[1]

    @property
    def is_land(self) -> bool:
        return self.is_type("land")

    @property
    def main_type(self) -> str:
        for t in ("Land", "Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment"):
            if self.is_type(t):
                return t
        return "Other"

    @property
    def pips(self) -> str:
        """Coloured pips in the (front face) mana cost, e.g. '{B}{G}{U}' -> 'BGU'."""
        cost = self.mana_cost.split(" // ")[0]
        out = ""
        for sym in re.findall(r"\{([^}]+)\}", cost):
            if sym in WUBRG:
                out += sym
            elif sym.endswith("/P"):
                continue                      # Phyrexian: payable with life
            elif "/" in sym and sym[0] in WUBRG:
                out += sym[0]                 # hybrid: count the first colour
        return out

    @property
    def generic(self) -> int:
        cost = self.mana_cost.split(" // ")[0]
        n = 0
        for sym in re.findall(r"\{([^}]+)\}", cost):
            if sym.isdigit():
                n += int(sym)
        return n

    @property
    def is_fetch(self) -> bool:
        o = self.oracle.lower()
        return self.is_land and "search your library for" in o and "land card" in o

    @classmethod
    def from_scryfall(cls, d: dict) -> "Card":
        faces = d.get("card_faces") or []
        mana_cost = d.get("mana_cost") or (faces[0].get("mana_cost", "") if faces else "")
        oracle = d.get("oracle_text") or " // ".join(f.get("oracle_text", "") for f in faces)
        colors = d.get("colors") or (faces[0].get("colors", []) if faces else [])
        prices = [float(v) for k, v in (d.get("prices") or {}).items() if k.startswith("usd") and v]
        pw = d.get("power") if "power" in d else (faces[0].get("power") if faces else None)
        try:
            power = float(pw) if pw is not None else None
        except ValueError:
            power = 0.0          # "*" and similar
        tg = d.get("toughness") if "toughness" in d else (faces[0].get("toughness") if faces else None)
        try:
            toughness = float(tg) if tg is not None else None
        except ValueError:
            toughness = 0.0
        return cls(
            name=d["name"],
            mv=float(d.get("cmc", 0) or 0),
            type_line=d.get("type_line", ""),
            mana_cost=mana_cost,
            colors="".join(colors),
            color_identity="".join(d.get("color_identity", [])),
            produced="".join(d.get("produced_mana", []) or []),
            oracle=oracle,
            game_changer=bool(d.get("game_changer", False)),
            edhrec_rank=d.get("edhrec_rank"),
            keywords=list(d.get("keywords", [])),
            power=power,
            toughness=toughness,
            rarity=d.get("rarity", ""),
            set=d.get("set", ""),
            legalities=dict(d.get("legalities") or {}),
            price=min(prices) if prices else None,
            priced=True,
            schema=SCHEMA,
        )

    def to_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}


class CardDB:
    """Looks cards up on Scryfall (batched) and caches them in ~/.cache/edh-goldfish."""

    def __init__(self, cache_dir: str = CACHE_DIR, offline: bool = False):
        self.cache_dir = cache_dir
        self.offline = offline
        self.path = os.path.join(cache_dir, "scryfall_cards.json")
        self._cards: dict[str, Card] = {}
        if os.path.exists(self.path):
            try:
                with open(self.path) as f:
                    data = json.load(f)
            except (ValueError, OSError):
                data = {}                      # a damaged cache is refetched, not fatal
            for k, v in data.items():
                try:
                    self._cards[k] = Card(**v)
                except TypeError:
                    pass

    def save(self):
        """Write the cache atomically, merged with what other runs saved meanwhile."""
        os.makedirs(self.cache_dir, exist_ok=True)
        merged = {}
        try:
            with open(self.path) as f:
                merged = json.load(f)
        except (ValueError, OSError):
            pass
        merged.update({k: v.to_dict() for k, v in self._cards.items()})
        tmp = f"{self.path}.{os.getpid()}.tmp"
        with open(tmp, "w") as f:
            json.dump(merged, f)
        os.replace(tmp, self.path)

    def add(self, card: Card):
        self._cards[norm(card.name)] = card
        if " // " in card.name:
            self._cards[norm(card.name.split(" // ")[0])] = card

    def get(self, name: str) -> Card | None:
        return self._cards.get(norm(name))

    def __getitem__(self, name: str) -> Card:
        c = self.get(name)
        if c is None:
            raise KeyError(name)
        return c

    def ensure(self, names, prices: bool = False) -> list[str]:
        """Fetch any names not cached yet (or cached without prices, if prices=True).
        Returns names Scryfall couldn't find."""
        missing = sorted({n for n in names if self.get(n) is None or self.get(n).schema < SCHEMA
                          or (prices and not self.get(n).priced)})
        if not missing or self.offline:
            return missing
        not_found = []
        for i in range(0, len(missing), 75):
            batch = missing[i:i + 75]
            ids = [{"name": n.split(" // ")[0]} for n in batch]
            try:
                res = fetch_json(f"{SCRYFALL}/cards/collection", {"identifiers": ids})
            except FetchError:
                not_found += batch
                continue
            for d in res.get("data", []):
                self.add(Card.from_scryfall(d))
            for nf in res.get("not_found", []):
                not_found.append(nf.get("name", "?"))
            time.sleep(0.1)  # Scryfall asks for 50-100 ms between requests
        # Fuzzy fallback: catches typos and alternate/flavour names (e.g. Universes Beyond renames).
        still = []
        for n in not_found:
            try:
                d = fetch_json(f"{SCRYFALL}/cards/named?" + urllib.parse.urlencode({"fuzzy": n}))
                c = Card.from_scryfall(d)
                self.add(c)
                self._cards[norm(n)] = c       # remember the name as written in the list
            except FetchError:
                still.append(n)
            time.sleep(0.1)
        self.save()
        return still

    def search(self, query: str, limit: int = 40, order: str = "edhrec", store: bool = True) -> list[Card]:
        """Scryfall full-text search. Results are cached into the DB too (unless store=False)."""
        if self.offline:
            return []
        url = f"{SCRYFALL}/cards/search?" + urllib.parse.urlencode({"q": query, "order": order})
        out: list[Card] = []
        while url and len(out) < limit:
            try:
                res = fetch_json(url)
            except FetchError:
                break
            for d in res.get("data", []):
                c = Card.from_scryfall(d)
                if store:
                    self.add(c)
                out.append(c)
            url = res.get("next_page") if res.get("has_more") else None
            time.sleep(0.1)
        if store:
            self.save()
        return out[:limit]
