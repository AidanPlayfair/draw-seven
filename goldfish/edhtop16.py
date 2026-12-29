"""EDH Top 16 (edhtop16.com): what cEDH tournament lists for your commander play.

EDH Top 16 has no public API; its site calls a GraphQL endpoint with "persisted" query ids that
are baked into its JavaScript. This module reads those ids from the site (so it keeps working when
they change), then asks for a commander's staples (the 100 most-played cards in its tournament lists
over the last year, with play rates) and its entry counts.

The site doesn't allow other websites to call it (CORS), so the web page uses a weekly snapshot
built by tools/build_edhtop16_snapshot.py; the command line calls it live.
"""

from __future__ import annotations

import json
import os
import re
import time

from .cards import CACHE_DIR
from .net import IN_BROWSER, FetchError, fetch, fetch_json

SITE = "https://edhtop16.com"
API = SITE + "/api/graphql"
# fallbacks, as of December 2026
IDS = {"staples_CommanderStaplesQuery": "3979f7397ed9d69dbf496964ee5d235b",
       "searchbar_CommanderNamesQuery": "4aa21fe7b4c328091aaeaadbc1a88c24",
       "page_CommanderStatsQuery": "365ea6c7d469ca7dc4420af2a9ac0e94"}
_ids_read = False
LOCAL_NAME = "data/edhtop16.json"
_LOCAL = None


def key(commanders) -> str:
    """EDH Top 16 names partner pairs 'A / B'; match either order."""
    if isinstance(commanders, str):
        commanders = commanders.split(" / ")
    return " / ".join(sorted(c.strip() for c in commanders)).lower()


def read_ids() -> dict:
    """Find the current persisted query ids in the site's JavaScript."""
    global _ids_read
    if _ids_read:
        return IDS
    _ids_read = True
    try:
        html = fetch(SITE + "/").decode(errors="ignore")
        for js in sorted(set(re.findall(r'/assets/[\w.-]+\.js', html)), key=lambda j: "entry" not in j):
            txt = fetch(SITE + js).decode(errors="ignore")
            found = re.findall(r'id:`([0-9a-f]{32})`,metadata:\{[^}]*\},name:`(\w+)`', txt)
            for qid, name in found:
                IDS[name] = qid
            if any(n == "staples_CommanderStaplesQuery" for _, n in found):
                break
    except (FetchError, OSError, UnicodeError):
        pass
    return IDS


def query(name: str, variables: dict) -> dict:
    ids = read_ids()
    d = fetch_json(API, payload={"query": None, "variables": variables, "extensions": {"pastoria-id": ids[name]}})
    if d.get("errors"):
        raise FetchError(f"EDH Top 16: {d['errors'][0].get('message', d['errors'])}")
    return d["data"]


def all_commanders() -> list[dict]:
    """Every commander with tournament entries: name, entries, top cuts, meta share (all time)."""
    rows = query("searchbar_CommanderNamesQuery", {"searchTypes": ["COMMANDER"]})["searchResults"]
    return [{"name": r["name"], "entries": r.get("entries") or 0, "top_cuts": r.get("topCuts") or 0,
             "meta_share": r.get("metaShare") or 0} for r in rows]


def staples(name: str) -> list[dict]:
    d = query("staples_CommanderStaplesQuery", {"commander": name, "staplesSortBy": "MOST_PLAYED"})
    c = d.get("commander") or {}
    return [{"name": s["name"], "type": s.get("type", ""), "play": round(s.get("playRateLastYear") or 0, 4)}
            for s in c.get("staples") or []]


def _local():
    global _LOCAL
    if _LOCAL is not None:
        return _LOCAL or None
    data = None
    try:
        if IN_BROWSER:
            data = json.loads(fetch(os.environ.get("GOLDFISH_SITE", "") + LOCAL_NAME))
        else:
            path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", LOCAL_NAME)
            if os.path.exists(path):
                with open(path) as f:
                    data = json.load(f)
    except (FetchError, OSError, ValueError):
        data = None
    _LOCAL = data or False
    return data or None


def _from_snapshot(data: dict, commanders) -> dict | None:
    k = key(commanders)
    cards = data["cards"]
    for c in data["commanders"]:
        if key(c["name"]) == k:
            out = dict(c)
            out["staples"] = [{"name": cards[i][0], "type": cards[i][1], "play": p} for i, p in c.get("staples", [])]
            out["source"] = f"snapshot of {data.get('built', 'recently')}"
            return out
    return {"name": " / ".join(commanders), "entries": 0, "top_cuts": 0, "meta_share": 0, "staples": [],
            "source": f"snapshot of {data.get('built', 'recently')}"}


def commander_data(commanders: list[str], cache_hours: int = 72) -> dict:
    """Entries, top cuts and staples for a commander (or partner pair)."""
    if IN_BROWSER:
        data = _local()
        if data is None:
            raise FetchError("the page's copy of EDH Top 16 data (data/edhtop16.json) isn't available")
        return _from_snapshot(data, commanders)
    cache = os.path.join(CACHE_DIR, "edhtop16", re.sub(r"[^\w]+", "_", key(commanders)) + ".json")
    if os.path.exists(cache) and time.time() - os.path.getmtime(cache) < cache_hours * 3600:
        with open(cache) as f:
            return json.load(f)
    try:
        allc = {key(c["name"]): c for c in all_commanders()}
        info = allc.get(key(commanders))
        if info is None:
            out = {"name": " / ".join(commanders), "entries": 0, "top_cuts": 0, "meta_share": 0, "staples": []}
        else:
            out = dict(info)
            out["staples"] = staples(info["name"]) if info["entries"] else []
        out["source"] = "edhtop16.com (live)"
    except (FetchError, KeyError, ValueError, TypeError) as e:
        data = _local()
        if data is None:
            raise FetchError(f"EDH Top 16 unavailable ({e})")
        return _from_snapshot(data, commanders)
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(cache, "w") as f:
        json.dump(out, f)
    return out


def report(deck, db, rules: dict | None = None, min_play: float = 0.15, count: int = 30) -> dict:
    """What tournament lists play that you don't (and the reverse), within the bracket's limits."""
    from .suggest import FAST_MANA_GC
    d = commander_data(list(deck.commanders))
    st = d.get("staples") or []
    names = set(deck.main)
    db.ensure({s["name"] for s in st} | names, prices=True)
    play = {s["name"]: s["play"] for s in st}
    missing = []
    for s in st:
        if s["name"] in names or s["play"] < min_play:
            continue
        c = db.get(s["name"])
        if c is None or c.is_land and s["play"] < 0.5:
            continue
        gc, fast = bool(c.game_changer), s["name"] in FAST_MANA_GC
        if rules and ((gc and rules.get("gc") == 0) or (fast and rules.get("fast") == 0)):
            continue
        missing.append({"name": s["name"], "play": s["play"], "type": c.main_type, "mv": c.mv, "price": c.price,
                        "game_changer": gc, "fast": fast})
    yours = []
    for n in sorted(names):
        c = db.get(n)
        if c is None or c.is_land:
            continue
        p = play.get(n)
        if p is None or p < 0.1:
            yours.append({"name": n, "play": p})
    shared = [n for n in names if n in play]
    return {"kind": "edhtop16", "commander": d["name"], "entries": d.get("entries", 0), "top_cuts": d.get("top_cuts", 0),
            "conversion": (d["top_cuts"] / d["entries"]) if d.get("entries") else None,
            "meta_share": d.get("meta_share", 0), "source": d.get("source", ""),
            "staples_known": len(st), "shared": len(shared),
            "missing": missing[:count], "rare": yours[:count],
            "url": f"{SITE}/commander/" + "%20%2F%20".join(x.replace(" ", "%20").replace(",", "%2C") for x in d["name"].split(" / "))}
