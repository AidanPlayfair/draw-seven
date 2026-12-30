"""Behaviour benchmarks on Kaggle: the models read the held-out cards (GPU), then the simulator measures
what those readings do (CPU). Results go to <account>/draw-seven-qwen3-4b as impact.json.

    !rm -rf draw-seven && git clone --depth 1 https://github.com/AidanPlayfair/draw-seven && python draw-seven/tools/run_bench.py
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import train_model as T  # noqa: E402


def main():
    os.makedirs(T.WORK, exist_ok=True)
    T.sh("pip install -q --upgrade unsloth huggingface_hub")
    from huggingface_hub import HfApi
    tok = T.hf_token()
    if not tok:
        sys.exit("no Hugging Face token secret attached")
    api = HfApi(token=tok)
    repo = f"{api.whoami()['name']}/{T.NAME}"
    import eval_model as E
    rows = [json.loads(line) for line in open(os.path.join(T.ROOT, "data", "train", "test.jsonl"))]
    cards = [r for r in rows if r["task"] == "card"]
    answers = {}
    for tag, path in (("stock", T.BASE), ("tuned", repo)):
        T.log(f"{tag}: reading {len(cards)} held-out cards")
        if tag == "stock":
            prompts = [[{"role": "system", "content": E.SCHEMA}, r["messages"][1]] for r in cards]
        else:
            prompts = [r["messages"][:2] for r in cards]
        outs = E.generate(path, prompts, 220)
        answers[tag] = {r["name"]: o for r, o in zip(cards, outs)}
    rp = os.path.join(T.WORK, "readings.json")
    json.dump(answers, open(rp, "w"), indent=1)
    api.upload_file(path_or_fileobj=rp, path_in_repo="bench/readings.json", repo_id=repo,
                    commit_message="behaviour benchmark: model readings")
    T.log("simulating")
    out = os.path.join(T.WORK, "impact.json")
    T.sh(f"cd {T.ROOT} && python tools/bench_impact.py {rp} --games 2000 --decks 200 --out {out}")
    for f in ("impact.json",):
        api.upload_file(path_or_fileobj=os.path.join(T.WORK, f), path_in_repo=f"bench/{f}", repo_id=repo,
                        commit_message=f"behaviour benchmark: {f}")
    T.log(f"uploaded to {repo}/bench")


if __name__ == "__main__":
    main()
