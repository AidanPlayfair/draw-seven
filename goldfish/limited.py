"""Limited deck builder: give it a sealed pool (or your draft picks) and get 2-3 deck options.

Each card gets a rating: from 17lands (games-in-hand win rate for the set) when available, from a
ratings file you supply, or from a built-in estimate based on Scryfall data (rarity, removal,
evasion, stats for the cost). For every colour pair (and mono colour, and pairs with a small
splash) it picks the best 23 playables while keeping a sensible curve and creature count, adds
16-17 lands, and ranks the decks. Each option is then goldfished to show how fast it kills.
"""

from __future__ import annotations

import csv
import itertools
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field

from .cards import CACHE_DIR, Card, CardDB
from .decklist import Deck
from .net import FetchError, fetch_json

COLORS = "WUBRG"
BASIC = {"W": "Plains", "U": "Island", "B": "Swamp", "R": "Mountain", "G": "Forest"}
EVASION = {"Flying": 0.45, "Menace": 0.2, "Trample": 0.1, "Deathtouch": 0.3, "Lifelink": 0.15,
           "First strike": 0.15, "Double strike": 0.4, "Vigilance": 0.05, "Haste": 0.1, "Ward": 0.15,
           "Hexproof": 0.15, "Indestructible": 0.3, "Flash": 0.1, "Reach": 0.05}


# ---------------------------------------------------------------------------- ratings
def estimate(c: Card) -> float:
    """Rough limited rating on a 0-5 scale (2.5 = filler playable, 3.5 = strong, 4.5 = bomb)."""
    o = re.sub(r"\([^)]*\)", "", c.oracle.lower())
    r = {"common": 2.2, "uncommon": 2.5, "rare": 2.9, "mythic": 3.1}.get(c.rarity, 2.4)
    mv = max(c.mv, 1)
    if c.is_type("planeswalker"):
        return min(5, r + 1.6)
    removal = re.search(r"(destroy|exile) target (creature|nonland permanent|permanent)|deals? \d+ damage to "
                        r"(target|any target|another target)[^.]*creature|target creature gets [-+]?\d+/-[1-9]|fights? |"
                        r"deals damage equal to its power to (target|another)", o)
    if removal:
        r += 1.1 if c.mv <= 4 else 0.8
        if re.search(r"destroy all|exile all|each creature", o):
            r += 0.2
    if c.is_type("creature") and c.power is not None:
        stats = (c.power + (c.toughness or 0)) / (2.2 * mv)
        r += max(-0.6, min(0.7, (stats - 1.0) * 0.8))
        r += sum(v for k, v in EVASION.items() if k in c.keywords)
        if re.search(r"when (this creature|.*) enters", o):
            r += 0.25
        if c.power >= 4 and c.rarity in ("rare", "mythic"):
            r += 0.3
    if re.search(r"draw (two|three|a) cards?", o) and not c.is_land:
        r += 0.25
    if "counter target spell" in o:
        r += 0.1
    if re.search(r"create [^.]*token", o):
        r += 0.2
    if re.search(r"target creature gets \+\d+/\+\d+ until end of turn", o) and not removal:
        r -= 0.2                      # combat trick
    if c.mv >= 7:
        r -= 0.4
    if c.is_land:
        r = 2.0
    return round(max(0.5, min(5.0, r)), 2)


def load_ratings_file(path: str) -> dict[str, float]:
    """CSV with columns name,rating (0-5), or a 17lands export with 'Name' and 'GIH WR'."""
    out = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        name = r.get("name") or r.get("Name")
        if not name:
            continue
        if r.get("rating") not in (None, ""):
            out[name] = float(r["rating"])
        elif r.get("GIH WR"):
            out[name] = _wr_to_rating(float(r["GIH WR"].strip("%")) / 100)
    return out


def _wr_to_rating(wr: float) -> float:
    """Games-in-hand win rate -> 0-5 scale (about 55% = 3, every point of WR = ~0.2)."""
    return round(max(0.5, min(5.0, 3.0 + (wr - 0.55) * 20)), 2)


def seventeen_lands(set_code: str, fmt: str = "PremierDraft", cache_hours: int = 24) -> dict[str, float]:
    """Ratings from 17lands' public card data for a set (empty if unavailable)."""
    path = os.path.join(CACHE_DIR, "17lands", f"{set_code.upper()}_{fmt}.json")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < cache_hours * 3600:
        with open(path) as f:
            data = json.load(f)
    else:
        try:
            data = fetch_json(f"https://www.17lands.com/card_ratings/data?expansion={set_code.upper()}&format={fmt}")
        except FetchError:
            return {}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f)
    out = {}
    for c in data if isinstance(data, list) else []:
        wr = c.get("ever_drawn_win_rate") or c.get("win_rate")
        if wr and (c.get("ever_drawn_game_count") or 0) >= 200:
            out[c["name"]] = _wr_to_rating(wr)
    return out


# ---------------------------------------------------------------------------- building
@dataclass
class Build:
    colors: str
    splash: str
    spells: list[str]
    lands: Counter
    score: float
    notes: list[str] = field(default_factory=list)
    curve: Counter = field(default_factory=Counter)
    creatures: int = 0
    removal: int = 0
    clock: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        names = {"W": "White", "U": "Blue", "B": "Black", "R": "Red", "G": "Green"}
        base = "-".join(names[c] for c in self.colors) or "Colorless"
        return base + (f" splashing {names[self.splash]}" if self.splash else "")

    def cards(self) -> list[str]:
        out = list(self.spells)
        for n, q in self.lands.items():
            out += [n] * q
        return out

    def to_text(self) -> str:
        cnt = Counter(self.spells)
        lines = [f"{q} {n}" for n, q in sorted(cnt.items())]
        lines += [f"{q} {n}" for n, q in sorted(self.lands.items())]
        return "\n".join(lines) + "\n"


def _colors_of(c: Card) -> set[str]:
    return set(c.pips) | (set(c.colors) if not c.pips else set())


def _is_removal(c: Card) -> bool:
    return estimate_is_removal(c)


def estimate_is_removal(c: Card) -> bool:
    o = c.oracle.lower()
    return bool(re.search(r"(destroy|exile) target (creature|nonland permanent|permanent)|deals? \d+ damage to "
                          r"(target|any target|another target)[^.]*creature|target creature gets [-+]?\d+/-[1-9]|fights? |"
                          r"deals damage equal to its power to (target|another)", o))


def build_options(pool: Counter, db: CardDB, ratings: dict[str, float], n_options: int = 3,
                  allow_splash: bool = True) -> list[Build]:
    cards = {n: db.get(n) for n in pool if db.get(n)}
    rating = {n: ratings.get(n, ratings.get(c.name, estimate(c))) for n, c in cards.items()}
    spells_pool = {n: c for n, c in cards.items() if not c.is_land}
    lands_pool = {n: c for n, c in cards.items() if c.is_land and "basic" not in c.type_line.lower()}
    fixing = [n for n, c in cards.items()
              if (c.is_land and len(set(c.produced) & set(COLORS)) >= 2)
              or re.search(r"search your library for a basic land|add one mana of any color|treasure token",
                           c.oracle.lower())]
    builds = []
    combos = [c for c in COLORS] + ["".join(p) for p in itertools.combinations(COLORS, 2)]
    for cols in combos:
        base = _build(cols, "", pool, spells_pool, lands_pool, rating, cards)
        if base:
            builds.append(base)
        if allow_splash and len(cols) == 2:
            for sp in COLORS:
                if sp in cols:
                    continue
                b = _build(cols, sp, pool, spells_pool, lands_pool, rating, cards, fixing=fixing)
                if b and base and b.score > base.score + 0.05:
                    builds.append(b)
    builds.sort(key=lambda b: -b.score)
    chosen, seen_pairs = [], set()
    for b in builds:                     # distinct colour pairs first
        if b.colors in seen_pairs:
            continue
        seen_pairs.add(b.colors)
        chosen.append(b)
        if len(chosen) >= n_options:
            break
    return chosen


def _build(cols, splash, pool, spells_pool, lands_pool, rating, cards, fixing=()) -> Build | None:
    allowed = set(cols)
    cand = []
    for n, c in spells_pool.items():
        need = _colors_of(c)
        if need <= allowed:
            cand.append(n)
        elif splash and need <= allowed | {splash} and c.pips.count(splash) == 1 and rating[n] >= 3.4:
            cand.append(n)
    playables = []
    for n in cand:
        playables += [n] * pool[n]
    if len(playables) < 18:
        return None
    playables.sort(key=lambda n: -rating[n])
    deck, mv_count = [], Counter()
    creatures = 0
    splash_cards = 0
    for n in playables:
        c = cards[n]
        mvb = min(int(c.mv), 6)
        if len(deck) >= 23:
            break
        if mvb >= 6 and mv_count[6] >= 2:
            continue
        if mvb >= 5 and mv_count[5] + mv_count[6] >= 5:
            continue
        if splash and splash in _colors_of(c):
            if splash_cards >= 3:
                continue
            splash_cards += 1
        deck.append(n)
        mv_count[mvb] += 1
        creatures += c.is_type("creature")
    # fix creature count and the two-drop slot by swapping in the best remaining cards
    rest = [n for n in playables if n not in deck or deck.count(n) < playables.count(n)]

    def swap(pred, minimum, current):
        nonlocal deck
        while current() < minimum:
            add = next((n for n in rest if pred(n) and n not in deck), None)
            drop = next((n for n in reversed(deck) if not pred(n)), None)
            if not add or not drop:
                break
            deck.remove(drop)
            deck.append(add)
            rest.remove(add)
    swap(lambda n: cards[n].is_type("creature"), 14, lambda: sum(cards[n].is_type("creature") for n in deck))
    swap(lambda n: cards[n].mv <= 2 and not cards[n].is_land, 5, lambda: sum(cards[n].mv <= 2 for n in deck))
    if len(deck) < 22:
        return None
    curve = Counter(min(int(cards[n].mv), 6) for n in deck)
    creatures = sum(cards[n].is_type("creature") for n in deck)
    removal = sum(estimate_is_removal(cards[n]) for n in deck)
    avg_mv = sum(cards[n].mv for n in deck) / len(deck)
    n_lands = 16 if avg_mv <= 2.6 and curve[5] + curve[6] <= 2 else 17
    if n_lands == 16:                              # low curve: a 24th playable instead of the 17th land
        extra = next((n for n in rest if n not in deck and cards[n].mv <= 3), None)
        if extra:
            deck.append(extra)
            rest.remove(extra)
        else:
            n_lands = 17
    n_lands = 40 - len(deck)                       # short on playables: more lands
    # lands: on-colour nonbasics from the pool, then basics split by coloured pips
    lands = Counter()
    for n, c in lands_pool.items():
        prod = set(c.produced) & set(COLORS)
        if prod and prod <= allowed | ({splash} if splash else set()) and len(prod) >= 2 and sum(lands.values()) < 4:
            lands[n] = min(pool[n], 4 - sum(lands.values()))
    pips = Counter()
    for n in deck:
        for p in cards[n].pips:
            pips[p] += 1 if p != splash else 0.5
    basics_needed = n_lands - sum(lands.values())
    total = sum(pips[c] for c in allowed | ({splash} if splash else set())) or 1
    alloc = {c: pips[c] / total * basics_needed for c in sorted(allowed | ({splash} if splash else set()))}
    if splash:
        alloc[splash] = max(alloc.get(splash, 0), 2 if not any(n in deck for n in fixing) else 1)
    rounded = {c: int(v) for c, v in alloc.items()}
    while sum(rounded.values()) < basics_needed:
        c = max(alloc, key=lambda x: alloc[x] - rounded[x])
        rounded[c] += 1
    while sum(rounded.values()) > basics_needed:
        c = max(rounded, key=lambda x: rounded[x])
        rounded[c] -= 1
    for c, q in rounded.items():
        if q > 0:
            lands[BASIC[c]] += q
    # score: average rating of the 23, plus shape adjustments
    score = sum(rating[n] for n in deck) / len(deck)
    notes = []
    if creatures < 13:
        score -= 0.15
        notes.append(f"only {creatures} creatures")
    if curve[1] + curve[2] < 4:
        score -= 0.1
        notes.append("few plays before turn 3")
    if removal:
        score += min(0.15, 0.03 * removal)
    if splash:
        score -= 0.08                                # consistency cost
        sp = [n for n in deck if splash in _colors_of(cards[n])]
        notes.append(f"splash: {', '.join(sp)}")
    return Build(cols, splash, deck, lands, round(score, 3), notes, curve, creatures, removal)


def pool_set_code(pool: Counter, db: CardDB) -> str | None:
    sets = Counter()
    for n, q in pool.items():
        c = db.get(n)
        if c and c.set and not c.is_land:
            sets[c.set] += q
    return sets.most_common(1)[0][0] if sets else None


def goldfish_clock(build: Build, db: CardDB, games: int = 1000, seed: int = 1) -> dict:
    """How fast the deck deals 20 with no opposition (greedy creature curve, no blockers)."""
    from .formats import FORMATS
    from .profile import Profile, Threshold, auto_fill
    from .sim import Simulator, run_parallel
    prof = Profile(max_turn=10, thresholds=[Threshold("20 damage", "damage", 20)], min_lands=2, max_lands=5,
                   keep_score=1, mulligans=2, life=20, opponents=1)
    cards = build.cards()
    db.ensure(set(cards), prices=True)          # basics added by the builder may not be cached yet
    auto_fill(prof, set(cards), db, build.colors + build.splash)
    sim = Simulator(cards, None, db, prof, mulligans=2, fmt=FORMATS["limited"])
    res, _ = run_parallel(sim, games, seed, 1)
    cum = res.cumulative()
    median = next((t for t, p in enumerate(cum, 1) if p >= 0.5), None)
    return {"by_turn": cum, "median_kill_turn": median}


def format_builds(builds: list[Build], db: CardDB, ratings_source: str) -> str:
    L = [f"# Limited deck options  (ratings: {ratings_source})", ""]
    for i, b in enumerate(builds, 1):
        L.append(f"## Option {i}: {b.label}  — score {b.score:.2f}")
        L.append(f"{b.creatures} creatures, {b.removal} removal, curve " +
                 " ".join(f"{k}:{b.curve.get(k, 0)}" for k in range(0, 7)) +
                 f", {sum(b.lands.values())} lands")
        if b.clock:
            cum = b.clock["by_turn"]
            L.append(f"Goldfish clock (20 damage, on the play): {cum[5]:.0%} by turn 6, {cum[6]:.0%} by turn 7, "
                     f"{cum[7]:.0%} by turn 8" + (f"; median turn {b.clock['median_kill_turn']}"
                                                   if b.clock.get("median_kill_turn") else ""))
        if b.notes:
            L.append("Notes: " + "; ".join(b.notes))
        by_type = {}
        for n in b.spells:
            c = db.get(n)
            by_type.setdefault("Creatures" if c.is_type("creature") else "Spells", []).append(n)
        for t in ("Creatures", "Spells"):
            if t in by_type:
                cnt = Counter(by_type[t])
                items = sorted(cnt.items(), key=lambda kv: (db.get(kv[0]).mv, kv[0]))
                L.append(f"{t} ({sum(cnt.values())}): " + ", ".join(f"{q}x {n}" if q > 1 else n for n, q in items))
        L.append("Lands: " + ", ".join(f"{q} {n}" for n, q in sorted(b.lands.items())))
        L.append("")
    return "\n".join(L)
