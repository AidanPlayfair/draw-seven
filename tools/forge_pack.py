"""Pack Forge's card and token scripts into data/forge/ for the rules engine.

    git clone --depth 1 --filter=blob:none --sparse https://github.com/Card-Forge/forge
    cd forge && git sparse-checkout set forge-gui/res/cardsfolder forge-gui/res/tokenscripts
    python3 tools/forge_pack.py --forge /path/to/forge/forge-gui/res

Writes 1024 shards keyed by card name (the browser fetches only the shards a deck needs) and tokens.json.
The scripts are Forge's (GPL-3); lines the engine never reads (AI and deck hints) are dropped.
"""

import argparse
import glob
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish.cards import norm  # noqa: E402
from goldfish.rules.carddata import SHARDS, shard_of, strip  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--forge", required=True, help="forge-gui/res folder (with cardsfolder and tokenscripts)")
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "forge"))
    a = ap.parse_args()
    shards = [dict() for _ in range(SHARDS)]
    n = 0
    for p in sorted(glob.glob(os.path.join(a.forge, "cardsfolder", "**", "*.txt"), recursive=True)):
        t = open(p, encoding="utf-8").read()
        names = [x.strip() for x in re.findall(r"^Name:(.*)$", t, re.M)]
        if not names:
            continue
        body = strip(t)
        keys = {norm(names[0])}
        if len(names) > 1:
            keys.add(norm(" // ".join(names)))
        for k in keys:
            shards[zlib_shard(k)].setdefault(k, body)
        n += 1
    os.makedirs(a.out, exist_ok=True)
    for i, sh in enumerate(shards):
        with open(os.path.join(a.out, f"{i:04d}.json"), "w") as f:
            json.dump(sh, f, separators=(",", ":"), sort_keys=True)
    toks = {}
    for p in sorted(glob.glob(os.path.join(a.forge, "tokenscripts", "*.txt"))):
        toks[os.path.basename(p)[:-4]] = strip(open(p, encoding="utf-8").read())
    with open(os.path.join(a.out, "tokens.json"), "w") as f:
        json.dump(toks, f, separators=(",", ":"), sort_keys=True)
    print(f"{n} cards in {SHARDS} shards, {len(toks)} tokens -> {a.out}")


def zlib_shard(key):
    import zlib
    return zlib.crc32(key.encode()) % SHARDS


if __name__ == "__main__":
    main()
