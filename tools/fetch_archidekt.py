"""Fetch real Commander decks from Archidekt's public API for the advice benchmarks and training data.

Each deck keeps its bracket (when the owner set one), when it was created, and for every card when
it was added; that lets the benchmarks rebuild what a deck looked like before its owner's later edits.

    python tools/fetch_archidekt.py OUT_DIR --per-bracket 600
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import sys
import time
import urllib.request

API = "https://archidekt.com/api"
UA = {"User-Agent": "draw-seven/1.0 (github.com/AidanPlayfair/draw-seven)"}


def get(url: str, tries: int = 4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.load(r)
        except Exception as e:                                   # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 + 3 * i)
            err = e
    raise err                                                    # pragma: no cover


def deck_ids(bracket, order: str, want: int) -> list[int]:
    ids, url = [], f"{API}/decks/v3/?formats=3&orderBy={order}&pageSize=50" + (f"&edhBracket={bracket}" if bracket else "")
    while url and len(ids) < want:
        d = get(url)
        ids += [r["id"] for r in d["results"] if (r.get("size") or 0) >= 95 and not r.get("private")]
        url = d.get("next")
        time.sleep(0.4)
    return ids[:want]


def slim(d: dict) -> dict | None:
    inc = {c["name"]: c["includedInDeck"] for c in d.get("categories") or []}
    cards, commanders = [], []
    for c in d.get("cards") or []:
        cats = c.get("categories") or []
        if cats and not inc.get(cats[0], True):
            continue                                             # maybeboard, sideboard, considering
        oc = (c.get("card") or {}).get("oracleCard") or {}
        name = oc.get("name")
        if not name:
            continue
        if "Commander" in cats:
            commanders.append(name)
        cards.append({"name": name, "q": c.get("quantity") or 1, "cats": cats,
                      "added": (c.get("createdAt") or "")[:19], "deleted": (c.get("deletedAt") or "")[:19] or None})
    if not commanders or sum(x["q"] for x in cards) < 95:
        return None
    return {"id": d["id"], "name": d.get("name"), "bracket": d.get("edhBracket"), "created": (d.get("createdAt") or "")[:19],
            "updated": (d.get("updatedAt") or "")[:19], "commanders": commanders, "cards": cards}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--per-bracket", type=int, default=600)
    ap.add_argument("--threads", type=int, default=3)
    ap.add_argument("--orders", default="-updatedAt,-viewCount", help="Archidekt sort orders to page through, e.g. -createdAt")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    ids = []
    for b in (1, 2, 3, 4, 5, None):
        for order in a.orders.split(","):
            got = deck_ids(b, order, a.per_bracket // 2)
            ids += got
            print(f"bracket {b} {order}: {len(got)}", file=sys.stderr, flush=True)
    ids = [i for i in dict.fromkeys(ids) if not os.path.exists(os.path.join(a.out, f"{i}.json"))]

    def one(i):
        try:
            s = slim(get(f"{API}/decks/{i}/"))
        except Exception as e:                                   # noqa: BLE001
            return f"{i}: {e}"
        if s:
            with open(os.path.join(a.out, f"{i}.json"), "w") as f:
                json.dump(s, f)
        time.sleep(0.3)
        return None

    with cf.ThreadPoolExecutor(a.threads) as ex:
        for n, err in enumerate(ex.map(one, ids)):
            if err:
                print(err, file=sys.stderr)
            if n % 200 == 0:
                print(f"{n}/{len(ids)}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
