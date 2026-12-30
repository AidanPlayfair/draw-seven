"""Benchmark: the stock model vs the fine-tuned one (and the text readers) on held-out cards and decks.

    python tools/eval_model.py STOCK_MODEL TUNED_MODEL data/train/test.jsonl [results.json]

Cards: each reading is broken into facts (an anthem's size and scope, a token maker's trigger, count
and power, a burn spell's amount...). Scores are precision, recall and F1 of those facts against the
hand-checked reading, plus how often "does this card matter at all" is answered right.
Decks: bracket accuracy, recall of the winning lines, error in the turn-8 win rate, and how often the
"low / ok / high against the bracket" calls match the measured ones.
"""

from __future__ import annotations

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA = open(os.path.join(ROOT, "docs", "CARD_SCHEMA.md")).read()
DECK_FORMAT = ('\nReply in exactly this shape: {"bracket":3,"wins":[{"line":["Card A","Card B"],"share":0.12},'
               '{"route":"damage and drain","share":0.3}],"speed":{"t6":0.05,"t8":0.2,"t10":0.45},'
               '"counts":{"interaction":9,"removal":6,"ramp":10,"draw":9,"lands":36},'
               '"vs_bracket":{"interaction":"ok","lands":"low"},"advice":["..."]}')


def parse(text: str):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    i = text.find("{")
    if i < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[i:])[0]
    except ValueError:
        return None


def _num(x):
    try:
        return round(float(x), 1)
    except (TypeError, ValueError):
        return str(x)


def facts(e) -> set:
    out = set()
    if not isinstance(e, dict):
        return out
    for k, v in e.items():
        try:
            if k == "tokens":
                for t in v:
                    out.add(("tokens", str(t[0]), _num(t[1]), _num(t[2])))
            elif k == "anthem":
                for a in v:
                    out.add(("anthem", _num(a[0]), str(a[1])))
            elif k in ("burn", "death_drain", "token_drain", "extra_combat"):
                out.add((k,) + tuple(_num(x) for x in v))
            elif k in ("drain", "counters", "mill", "poison", "gain", "attack_drain", "hit_drain", "landfall_drain", "slug", "pump"):
                for d in v:
                    out.add((k, str(d.get("when", "")), _num(d.get("amount", d.get("n", ""))), str(d.get("on", d.get("each", "")))))
            elif k == "gear":
                out.add(("gear", _num(v.get("power", 0)), tuple(sorted(v.get("grants", [])))))
            else:
                out.add((k,))
        except Exception:                     # malformed answer: counts as a wrong fact
            out.add((k, "?"))
    return out


def card_scores(pairs):
    tp = fp = fn = 0
    right = parsed = 0
    for got, want in pairs:
        parsed += got is not None
        g, w = facts(got or {}), facts(want)
        tp += len(g & w)
        fp += len(g - w)
        fn += len(w - g)
        right += bool(g) == bool(w)
    p = tp / max(1, tp + fp)
    r = tp / max(1, tp + fn)
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / max(1e-9, p + r), 3),
            "matters_accuracy": round(right / max(1, len(pairs)), 3), "parsed": round(parsed / max(1, len(pairs)), 3)}


def deck_scores(pairs):
    n = len(pairs)
    br = lines_hit = lines_all = parsed = 0
    err, calls, calls_ok = [], 0, 0
    for got, want in pairs:
        if not isinstance(got, dict):
            continue
        parsed += 1
        br += got.get("bracket") == want["bracket"]
        want_lines = {frozenset(x["line"]) if "line" in x else x["route"] for x in want["wins"]}
        got_lines = set()
        for x in got.get("wins") or []:
            if isinstance(x, dict):
                got_lines.add(frozenset(x["line"]) if isinstance(x.get("line"), list) else x.get("route"))
        lines_all += len(want_lines)
        lines_hit += len(want_lines & got_lines)
        try:
            err.append(abs(float((got.get("speed") or {}).get("t8", 0)) - want["speed"].get("t8", 0)))
        except (TypeError, ValueError):
            err.append(1.0)
        for k, v in want["vs_bracket"].items():
            calls += 1
            calls_ok += (got.get("vs_bracket") or {}).get(k) == v
    return {"bracket_accuracy": round(br / max(1, n), 3), "win_line_recall": round(lines_hit / max(1, lines_all), 3),
            "turn8_error": round(sum(err) / max(1, len(err)), 3), "bracket_calls": round(calls_ok / max(1, calls), 3),
            "parsed": round(parsed / max(1, n), 3)}


def generate(model_path, prompts, max_new):
    from unsloth import FastLanguageModel
    model, tok = FastLanguageModel.from_pretrained(model_path, max_seq_length=3072, load_in_4bit=True)
    FastLanguageModel.for_inference(model)
    tok.padding_side = "left"
    outs = []
    for i in range(0, len(prompts), 8):
        batch = [tok.apply_chat_template(m, tokenize=False, add_generation_prompt=True, enable_thinking=False)
                 for m in prompts[i:i + 8]]
        enc = tok(batch, return_tensors="pt", padding=True).to(model.device)
        gen = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id or tok.eos_token_id)
        outs += tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
    del model
    import torch
    torch.cuda.empty_cache()
    return outs


def run(stock, tuned, test_path, limit=None):
    rows = [json.loads(l) for l in open(test_path)]
    cards = [r for r in rows if r["task"] == "card"][:limit]
    decks = [r for r in rows if r["task"] == "deck"][:limit or 100]
    want_c = [json.loads(r["messages"][-1]["content"]) for r in cards]
    want_d = [json.loads(r["messages"][-1]["content"]) for r in decks]
    res = {"card": {"n": len(cards), "readers": card_scores([(r.get("raw") or {}, w) for r, w in zip(cards, want_c)])},
           "deck": {"n": len(decks)}}
    for tag, path in (("stock", stock), ("tuned", tuned)):
        if tag == "stock":       # the stock model gets the full schema and an example shape
            cp = [[{"role": "system", "content": SCHEMA}, r["messages"][1]] for r in cards]
            dp = [[{"role": "system", "content": r["messages"][0]["content"] + DECK_FORMAT}, r["messages"][1]] for r in decks]
        else:
            cp = [r["messages"][:2] for r in cards]
            dp = [r["messages"][:2] for r in decks]
        oc = generate(path, cp, 220)
        od = generate(path, dp, 500)
        res["card"][tag] = card_scores([(parse(o), w) for o, w in zip(oc, want_c)])
        res["deck"][tag] = deck_scores([(parse(o), w) for o, w in zip(od, want_d)])
        res.setdefault("samples", {})[tag] = {"cards": [[c["name"], o[:400]] for c, o in list(zip(cards, oc))[:15]],
                                              "decks": [[d["name"], o[:600]] for d, o in list(zip(decks, od))[:3]]}
    return res


if __name__ == "__main__":
    out = run(sys.argv[1], sys.argv[2], sys.argv[3])
    print(json.dumps({k: v for k, v in out.items() if k != "samples"}, indent=1))
    if len(sys.argv) > 4:
        json.dump(out, open(sys.argv[4], "w"), indent=1)
