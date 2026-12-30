"""Benchmarks that measure what the model does in the tool, not how its JSON looks.

1. Simulation impact. For held-out decks holding a held-out hand-checked card, run the goldfish three
   ways with the same shuffles: rules only (the card's hand-checked reading removed), with the model's
   reading of the card (parsed the way the web page parses it), and with the hand-checked reading (the
   answer). Score: how far the turn-8 win rate and the mean winning turn land from the answer.

2. Card readings by behaviour. "Same play": the reading gives the card the same effect kinds as the
   hand-checked one, with numbers within one. "Invented win": the reading gives a win-relevant effect to
   a card that has none, or adds an effect kind the card doesn't have (makes decks look faster).

    python tools/bench_impact.py READINGS.json [--games 400] [--decks 60]
READINGS.json: {"tag": {"Card Name": "raw model answer", ...}, ...} (eval_model.py writes one).
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from goldfish import aireads, battle  # noqa: E402

TEST = os.path.join(ROOT, "data", "train", "test.jsonl")


def _test():
    rows = [json.loads(line) for line in open(TEST)]
    gold = {r["name"]: json.loads(r["messages"][-1]["content"]) for r in rows if r["task"] == "card"}
    decks = []
    for r in rows:
        if r["task"] != "deck":
            continue
        listing = r["messages"][1]["content"].split("\n\n", 1)[1]
        names = {line.split(" ", 1)[1] for line in listing.splitlines() if " " in line}
        held = sorted(n for n in names if gold.get(n))
        if held:
            decks.append({"name": r["name"], "commander": r["commander"], "listing": listing, "held": held})
    return gold, decks


# ------------------------------------------------------------------ 2. card readings by behaviour
def _shape(e) -> dict:
    """effect kind -> the numbers in it (order-free), for comparing what a reading does."""
    out = {}
    for k, v in (e or {}).items():
        nums = []

        def walk(x):
            if isinstance(x, bool):
                return
            if isinstance(x, (int, float)):
                nums.append(float(x))
            elif isinstance(x, dict):
                for y in x.values():
                    walk(y)
            elif isinstance(x, (list, tuple)):
                for y in x:
                    walk(y)
        walk(v)
        out[k] = sorted(nums)
    return out


def same_play(got, want) -> bool:
    g, w = _shape(got), _shape(want)
    if set(g) != set(w):
        return False
    for k in w:
        if len(g[k]) != len(w[k]) or any(abs(a - b) > 1 for a, b in zip(g[k], w[k])):
            return False
    return True


def card_behaviour(answers: dict, gold: dict) -> dict:
    n = same = invented = parsed = 0
    n_empty = inv_empty = 0
    for name, want in gold.items():
        n += 1
        got = aireads.parse_answer(answers.get(name, "")) if isinstance(answers.get(name), str) else answers.get(name)
        parsed += got is not None
        got = got or {}
        same += same_play(got, want)
        extra = set(_shape(got)) - set(_shape(want))
        invented += bool(extra)
        if not want:
            n_empty += 1
            inv_empty += bool(got)
    return {"n": n, "same_play": round(same / max(1, n), 3), "invented_any": round(invented / max(1, n), 3),
            "invented_on_blank_cards": round(inv_empty / max(1, n_empty), 3), "blank_cards": n_empty,
            "parsed": round(parsed / max(1, n), 3)}


# ------------------------------------------------------------------ 1. simulation impact
def _sim(deck: dict, games: int, seed: int = 7):
    from goldfish import cli
    path = os.path.join("/tmp", "bench_" + "".join(ch if ch.isalnum() else "_" for ch in deck["name"]) + ".txt")
    with open(path, "w") as f:
        f.write(f"Commander\n1 {deck['commander']}\n\nDeck\n{deck['listing']}\n")
    args = cli.build_parser().parse_args(["sim", path, "--json", "--turns", "10", "--games", str(games), "--seed", str(seed),
                                          "--workers", "1"])
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        try:
            args.fn(args)
        except SystemExit:
            return None
        except Exception as e:                 # a network hiccup (Spellbook, Scryfall): skip this deck
            print(f"  sim failed for {deck['name']}: {e}", file=sys.__stderr__, flush=True)
            return None
    try:
        res = json.loads(out.getvalue().strip().splitlines()[-1])["result"]
    except Exception:
        return None
    bt = res.get("by_turn") or []
    g = res.get("games") or games
    per = res.get("wins_by_turn") or []
    t8 = bt[7] if len(bt) >= 8 else (bt[-1] if bt else 0.0)
    if per and sum(per):
        mean = sum((i + 1) * w for i, w in enumerate(per)) / sum(per)
    else:                               # from the cumulative curve
        prev, acc, tot = 0.0, 0.0, 0.0
        for i, c in enumerate(bt):
            d = max(0.0, c - prev)
            acc += (i + 1) * d
            tot += d
            prev = c
        mean = acc / tot if tot else float(len(bt) + 1)
    return {"t8": t8, "mean_turn": mean, "games": g}


def _with(readings: dict, held: list):
    """Hand-checked list minus the held-out cards; `readings` go in as the AI's (battle.EXTRA)."""
    full = dict(battle.overrides())
    battle._OVERRIDES = {k: v for k, v in full.items() if k not in held}
    aireads.apply(readings)
    return full


def sim_impact(tags: dict, gold: dict, decks: list, games: int) -> dict:
    """tags: {"rules": {}, "stock": {card: effects}, ...}; returns per-tag errors against the answer."""
    rows = []
    for i, d in enumerate(decks):
        res = {}
        conds = {"answer": {n: gold[n] for n in d["held"]}, **{t: {n: r[n] for n in d["held"] if r.get(n)} for t, r in tags.items()}}
        for tag, readings in conds.items():
            full = _with(readings, d["held"])
            try:
                res[tag] = _sim(d, games)
            finally:
                battle._OVERRIDES = full
                battle.EXTRA.clear()
        if not res.get("answer") or any(res.get(t) is None for t in conds):
            continue                                   # every condition must have run for a fair comparison
        rows.append({"deck": d["name"], "held": d["held"], **res})
        print(f"[{i + 1}/{len(decks)}] {d['name']}: " + ", ".join(
            f"{t} {r['t8']:.2f}" for t, r in res.items() if r), file=sys.stderr, flush=True)
    out = {"decks": len(rows)}
    for subset, keep in (("all", lambda r: True),
                         ("card_matters", lambda r: r.get("rules") and abs(r["rules"]["t8"] - r["answer"]["t8"]) >= 0.02)):
        sel = [r for r in rows if keep(r)]
        block = {"decks": len(sel)}
        for t in ["rules", *[k for k in tags if k != "rules"]]:
            e8 = [abs(r[t]["t8"] - r["answer"]["t8"]) for r in sel if r.get(t)]
            em = [abs(r[t]["mean_turn"] - r["answer"]["mean_turn"]) for r in sel if r.get(t)]
            block[t] = {"turn8_points_off": round(100 * sum(e8) / max(1, len(e8)), 2),
                        "mean_turn_off": round(sum(em) / max(1, len(em)), 3)}
        out[subset] = block
    out["rows"] = rows
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("readings", help='{"tag": {card: raw answer}}')
    ap.add_argument("--games", type=int, default=400)
    ap.add_argument("--decks", type=int, default=60)
    ap.add_argument("--out", default="impact.json")
    a = ap.parse_args()
    gold, decks = _test()
    raw = json.load(open(a.readings))
    res = {"cards": {t: card_behaviour(ans, gold) for t, ans in raw.items()}}
    res["cards"]["rules"] = card_behaviour(json.load(open(a.readings + ".rules")) if os.path.exists(a.readings + ".rules")
                                           else _rules_readings(gold), gold)
    parsed = {t: {n: aireads.parse_answer(x) if isinstance(x, str) else x for n, x in ans.items()} for t, ans in raw.items()}
    rules = _rules_readings(gold)
    combos = {f"rules+{t}": _combined(rules, {n: v or {} for n, v in p.items()}) for t, p in parsed.items()}
    for t, c in combos.items():
        res["cards"][t] = card_behaviour(c, gold)
    # in the race the rules already apply, so a combined condition only adds the model's vetted gap readings
    gapfill = {t: {n: v for n, v in c.items() if v and not rules.get(n)} for t, c in combos.items()}
    res["sim"] = sim_impact({"rules": {}, **parsed, **gapfill}, gold, decks[: a.decks], a.games)
    json.dump(res, open(a.out, "w"), indent=1)
    print(json.dumps({"cards": res["cards"], "sim": {k: v for k, v in res["sim"].items() if k != "rows"}}, indent=1))


def _card_texts():
    """name -> (type line, cost, oracle) from the test prompts."""
    out = {}
    for r in (json.loads(line) for line in open(TEST)):
        if r["task"] != "card":
            continue
        u = r["messages"][1]["content"]

        def g(k):
            m = re.search(r"^" + k + r": (.*)$", u, re.M)
            return m.group(1) if m else ""
        out[r["name"]] = (g("Type"), g("Cost"), u.split("Text: ", 1)[1] if "Text: " in u else "")
    return out


def _rules_readings(gold):
    """What today's text readers make of each held-out card (not the stored readings from training time)."""
    texts = _card_texts()
    return {n: json.loads(json.dumps(battle._read(n, t, o, None, None, (), cost, 0), default=list))
            for n, (t, cost, o) in texts.items()}


def _combined(rules: dict, model: dict) -> dict:
    """What the page does: the rules first; the model only for cards they leave blank, its answer vetted."""
    texts = _card_texts()
    out = {}
    for n, r in rules.items():
        if r:
            out[n] = r
        elif model.get(n):
            out[n] = aireads.vet(model[n], texts.get(n, ("", "", ""))[2])[0]
        else:
            out[n] = {}
    return out


if __name__ == "__main__":
    main()
