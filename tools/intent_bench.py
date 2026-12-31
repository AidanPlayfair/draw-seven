"""Score plain-English request parsing: rules alone, a model alone, and rules + model.

    python3 tools/intent_bench.py                       # rules only
    python3 tools/intent_bench.py --model Qwen/Qwen3-1.7B --out bench/intent_results.json
A request counts as right only if every setting matches and nothing extra was added.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from goldfish import intent  # noqa: E402

SETS = {"dev": "bench/requests.jsonl", "heldout": "bench/requests_heldout.jsonl"}


def norm(d):
    return {k: (sorted(v) if isinstance(v, list) else (float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v))
            for k, v in d.items()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model")
    ap.add_argument("--out")
    ap.add_argument("--sets", nargs="+", default=list(SETS))
    a = ap.parse_args()
    gen = None
    if a.model:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        tok = AutoTokenizer.from_pretrained(a.model)
        mod = AutoModelForCausalLM.from_pretrained(a.model, torch_dtype=torch.bfloat16)

        def gen(text):
            p = intent.model_prompt(text)
            ids = tok.apply_chat_template([{"role": "system", "content": p["system"]}, {"role": "user", "content": p["user"]}],
                                          add_generation_prompt=True, enable_thinking=False, return_tensors="pt",
                                          return_dict=True)["input_ids"]
            out = mod.generate(input_ids=ids, max_new_tokens=80, do_sample=False)
            return tok.decode(out[0, ids.shape[1]:], skip_special_tokens=True)
    res = {}
    for name, path in SETS.items():
        if name not in a.sets:
            continue
        rows = [json.loads(l) for l in open(path)]
        score = {"rules": 0, "model": 0, "rules+model": 0}
        misses = []
        t0 = time.time()
        for r in rows:
            want = norm(r["want"])
            ru = intent.parse(r["text"])
            score["rules"] += norm(ru) == want
            if gen:
                mo = intent.clean(gen(r["text"]))
                score["model"] += norm(mo) == want
                both = intent.merge(ru, mo) if intent.leftover(r["text"], ru) else ru
                score["rules+model"] += norm(both) == want
            if norm(ru) != want:
                misses.append({"text": r["text"], "want": r["want"], "rules": ru})
        n = len(rows)
        res[name] = {"n": n, **{k: round(v / n, 3) for k, v in score.items() if gen or k == "rules"},
                     "rules_misses": misses, "secs": round(time.time() - t0)}
        print(name, {k: v for k, v in res[name].items() if k != "rules_misses"}, flush=True)
    if a.out:
        res["model"] = a.model
        json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
