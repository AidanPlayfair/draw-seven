"""Build a compact, offline copy of Commander Spellbook for the web page.

Browsers can't call Commander Spellbook's API from another site (CORS), so the Pages deploy runs
this script: it streams Spellbook's bulk export (~800 MB) and keeps only what the simulator uses.
The web page then finds your combos locally, the same way find-my-combos does.

    python tools/build_spellbook_index.py OUT.json [--source variants.json]

Standard library only. Without --source it downloads the export.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request

EXPORT = "https://json.commanderspellbook.com/variants.json"
CHUNK = 1 << 20


def iter_variants(stream):
    """Yield each object of the top-level "variants" array without loading the whole file."""
    dec = json.JSONDecoder()
    buf = ""
    while '"variants"' not in buf:
        more = stream.read(CHUNK)
        if not more:
            return
        buf += more.decode("utf-8") if isinstance(more, bytes) else more
    pos = buf.index('"variants"')
    pos = buf.index("[", pos) + 1
    buf = buf[pos:]
    pos = 0
    eof = False
    while True:
        while pos < len(buf) and buf[pos] in " \t\r\n,":
            pos += 1
        if pos < len(buf) and buf[pos] == "]":
            return
        try:
            obj, end = dec.raw_decode(buf, pos)
        except json.JSONDecodeError:
            if eof:
                return
            more = stream.read(CHUNK)
            if not more:
                eof = True
            buf = buf[pos:] + (more.decode("utf-8") if isinstance(more, bytes) else (more or ""))
            pos = 0
            continue
        yield obj
        pos = end
        if pos > CHUNK:
            buf = buf[pos:]
            pos = 0


def compact(variants):
    """Rows: [id, uses, feature ids, mana value needed, prerequisites, popularity, bracket,
    templates, identity]. uses = [[name, zones, must_be_commander], ...]."""
    features: dict[str, int] = {}
    rows = []
    for v in variants:
        if v.get("status") not in ("OK", "E"):
            continue
        uses = [[u["card"]["name"], "".join(u.get("zoneLocations") or []), 1 if u.get("mustBeCommander") else 0]
                for u in v.get("uses", [])]
        feats = []
        for p in v.get("produces", []):
            n = p["feature"]["name"]
            feats.append(features.setdefault(n, len(features)))
        pre = " ".join(x for x in (v.get("easyPrerequisites"), v.get("notablePrerequisites")) if x).strip()
        tmpl = [[r["template"].get("name", ""), r["template"].get("scryfallQuery") or "", int(r.get("quantity", 1))]
                for r in v.get("requires", []) if r.get("template")]
        rows.append([v["id"], uses, feats, int(v.get("manaValueNeeded") or 0), pre,
                     int(v.get("popularity") or 0), v.get("bracketTag") or "", tmpl, v.get("identity") or ""])
    names = [None] * len(features)
    for n, i in features.items():
        names[i] = n
    return {"features": names, "variants": rows}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--source", help="local copy of variants.json (default: download)")
    a = ap.parse_args(argv)
    if a.source:
        stream = open(a.source, "rb")
    else:
        stream = urllib.request.urlopen(urllib.request.Request(EXPORT, headers={"User-Agent": "draw-seven"}))
    with stream:
        data = compact(iter_variants(stream))
    if len(data["variants"]) < 1000:
        sys.exit(f"Only {len(data['variants'])} combos read; refusing to write a broken index.")
    with open(a.out, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    print(f"{len(data['variants'])} combos, {len(data['features'])} features -> {a.out}")


if __name__ == "__main__":
    main()
