"""Fetch MTGO Challenge (and optionally League) decklists from mtgo.com into the MTGODecklistCache layout,
so tools/cutnet_train.py reads them like the rest: OUT/mtgo.com/YYYY/MM/DD/<event>.json with
{"Tournament": {...}, "Decks": [{"Player", "Mainboard": [{"Count", "CardName"}], "Sideboard": [...]}]}.

    python3 tools/fetch_mtgo.py OUT --from 2025-01 --to 2026-12 [--leagues]
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import re
import sys
import time
import urllib.request

SITE = "https://www.mtgo.com"
UA = {"User-Agent": "draw-seven/1.0 (github.com/AidanPlayfair/draw-seven)"}


def get(url: str, tries: int = 4) -> str:
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
                return r.read().decode("utf-8", "replace")
        except Exception:                                        # noqa: BLE001
            if i == tries - 1:
                raise
            time.sleep(2 + 3 * i)
    return ""


def months(a: str, b: str):
    y, m = map(int, a.split("-"))
    y2, m2 = map(int, b.split("-"))
    while (y, m) <= (y2, m2):
        yield y, m
        m += 1
        if m > 12:
            y, m = y + 1, 1


def parse(html: str) -> dict | None:
    m = re.search(r"window\.MTGO\.decklists\.data = (\{.*?\});\s*\n", html, re.S)
    if not m:
        return None
    d = json.loads(m.group(1))
    decks = []
    for dl in d.get("decklists") or []:
        def side(key):
            out = {}
            for c in dl.get(key) or []:
                n = (c.get("card_attributes") or {}).get("card_name")
                if n:
                    out[n] = out.get(n, 0) + int(c.get("qty") or 1)
            return [{"Count": q, "CardName": n} for n, q in out.items()]
        decks.append({"Player": dl.get("player"), "Mainboard": side("main_deck"), "Sideboard": side("sideboard_deck")})
    return {"Tournament": {"Name": d.get("description"), "Date": d.get("starttime"), "Format": d.get("format")}, "Decks": decks}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--from", dest="start", default="2025-01")
    ap.add_argument("--to", dest="end", default="2026-12")
    ap.add_argument("--leagues", action="store_true")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--urls", default="", help="file of /decklist/... paths to fetch instead of reading the month pages")
    a = ap.parse_args()
    urls = [l.strip() for l in open(a.urls)] if a.urls else []
    for y, m in ([] if a.urls else months(a.start, a.end)):
        try:
            idx = get(f"{SITE}/decklists/{y}/{m:02d}")
        except Exception as e:                                   # noqa: BLE001
            print(f"index {y}-{m:02d}: {e}", file=sys.stderr)
            continue
        got = sorted(set(re.findall(r"/decklist/[a-z0-9-]+", idx)))
        urls += got
        print(f"{y}-{m:02d}: {len(got)} events", file=sys.stderr, flush=True)

    urls = [u for u in urls if "challenge" in u or (a.leagues and "league" in u) or "qualifier" in u or "showcase" in u]

    def one(u):
        name = u.rsplit("/", 1)[1]
        dm = re.search(r"(20\d\d)-(\d\d)-(\d\d)", name)
        if not dm:
            return None
        path = os.path.join(a.out, "mtgo.com", dm.group(1), dm.group(2), dm.group(3), name + ".json")
        if os.path.exists(path):
            return None
        try:
            d = parse(get(SITE + u))
        except Exception as e:                                   # noqa: BLE001
            return f"{u}: {e}"
        if d and d["Decks"]:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                json.dump(d, f)
        time.sleep(0.3)
        return None

    with cf.ThreadPoolExecutor(a.threads) as ex:
        for n, err in enumerate(ex.map(one, urls)):
            if err:
                print(err, file=sys.stderr)
            if n % 200 == 0:
                print(f"{n}/{len(urls)}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
