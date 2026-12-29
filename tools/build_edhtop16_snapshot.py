"""Snapshot EDH Top 16 commander staples for the web page (the site blocks calls from other websites).

    python tools/build_edhtop16_snapshot.py OUT.json [--min-entries 5] [--delay 0.4]

One request lists every commander; then one request per commander with at least --min-entries
tournament entries fetches its staples. Requests go one at a time with a pause between them, once a
week, to keep the load on EDH Top 16 small.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from goldfish import edhtop16 as E  # noqa: E402
from goldfish.net import FetchError  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--min-entries", type=int, default=5)
    ap.add_argument("--delay", type=float, default=0.4)
    a = ap.parse_args(argv)
    cmds = E.all_commanders()
    cards: dict[tuple, int] = {}
    rows, errors = [], 0
    for c in cmds:
        row = {"name": c["name"], "entries": c["entries"], "top_cuts": c["top_cuts"], "meta_share": round(c["meta_share"], 6)}
        if c["entries"] >= a.min_entries:
            try:
                st = E.staples(c["name"])
                row["staples"] = [[cards.setdefault((s["name"], s["type"]), len(cards)), s["play"]] for s in st]
            except FetchError as e:
                errors += 1
                print(f"  {c['name']}: {e}", file=sys.stderr)
                if errors > 25:
                    sys.exit("Too many errors; not writing a partial snapshot.")
            time.sleep(a.delay)
        rows.append(row)
    table = [None] * len(cards)
    for (n, t), i in cards.items():
        table[i] = [n, t]
    with open(a.out, "w") as f:
        json.dump({"built": datetime.date.today().isoformat(), "min_entries": a.min_entries,
                   "cards": table, "commanders": rows}, f, separators=(",", ":"))
    print(f"{len(rows)} commanders, {sum(1 for r in rows if 'staples' in r)} with staples, {len(table)} cards -> {a.out}")


if __name__ == "__main__":
    main()
