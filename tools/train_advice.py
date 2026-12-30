"""Teach the draw-seven model deck advice, judge it on the advice benchmarks, and upload it.

Kaggle notebook (GPU T4 x2, Internet on, Hugging Face token as a Kaggle secret), one cell:

    !rm -rf draw-seven && git clone --depth 1 https://github.com/AidanPlayfair/draw-seven && MODEL=4b python draw-seven/tools/train_advice.py

MODEL=4b  continues from the first fine-tune (draw-seven-qwen3-4b) -> draw-seven-qwen3-4b-v2 (phones and computers)
MODEL=8b  starts from Qwen3-8B with all the data         -> draw-seven-qwen3-8b    (computers with ~6 GB of GPU memory)

Steps:
  1. Supervised fine-tune on data/advice/advice_train.jsonl (gap ranking, gap order, fills from real later edits,
     cuts, counts per bracket, simulator-labelled mulligans, explanations) plus a replay of the card/deck data so
     the model keeps what it learned before.
  2. Preference tuning (DPO) on data/advice/advice_prefs.jsonl: refills the simulator found faster.
  3. Answer the held-out benchmark prompts (bench/advice/prompts.jsonl) with this model and the baselines,
     upload the answers; tools/advice.py score turns them into the report (it needs the simulator and card data).
  4. Upload merged weights and the WebLLM (q4f16_1) build.
"""

from __future__ import annotations

import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import train_model as T  # noqa: E402  (sh, log, hf_token, to_mlc helpers)

ROOT = T.ROOT
WORK = T.WORK
SIZE = os.environ.get("MODEL", "4b").lower()
HF_USER = "Skelletunes"
if SIZE == "8b":
    BASE, NAME, WEB_BASE, STOCK = "unsloth/Qwen3-8B", "draw-seven-qwen3-8b", "mlc-ai/Qwen3-8B-q4f16_1-MLC", "unsloth/Qwen3-8B"
    REPLAY_CARDS, REPLAY_DECKS = 2000, 500
else:
    BASE, NAME, WEB_BASE, STOCK = f"{HF_USER}/draw-seven-qwen3-4b", "draw-seven-qwen3-4b-v2", "mlc-ai/Qwen3-4B-q4f16_1-MLC", "unsloth/Qwen3-4B"
    REPLAY_CARDS, REPLAY_DECKS = 1200, 300
MAX_ADVICE = int(os.environ.get("MAX_ADVICE", "3000" if SIZE == "8b" else "5000"))
import time as _time
START = _time.time()
BUDGET_H = float(os.environ.get("TIME_BUDGET_H", "11"))     # Kaggle stops a session at 12 hours
BENCH_LIMIT = int(os.environ.get("BENCH_LIMIT", "1400"))
SEQ = 4096
SMOKE = bool(os.environ.get("SMOKE"))
if SMOKE:
    NAME += "-smoke"
    MAX_ADVICE, REPLAY_CARDS, REPLAY_DECKS, BENCH_LIMIT = 40, 20, 10, 30
T.NAME, T.WEB_BASE = NAME, WEB_BASE


def rows(path):
    import gzip
    if not os.path.exists(path) and os.path.exists(path + ".gz"):
        path += ".gz"
    if not os.path.exists(path):
        return []
    op = gzip.open if path.endswith(".gz") else open
    with op(path, "rt") as f:
        return [json.loads(l) for l in f]


def mixture():
    rng = random.Random(5)
    adv = rows(os.path.join(ROOT, "data", "advice", "advice_train.jsonl"))
    by = {}
    for r in adv:
        by.setdefault(r["task"], []).append(r)
    # balance the tasks: no task more than 40% of the advice examples
    cap = int(MAX_ADVICE * 0.4)
    pick = []
    for t, xs in by.items():
        rng.shuffle(xs)
        pick += xs[:cap]
    rng.shuffle(pick)
    pick = pick[:MAX_ADVICE]
    old = rows(os.path.join(ROOT, "data", "train", "train.jsonl"))
    cards = [r for r in old if r["task"] == "card"]
    decks = [r for r in old if r["task"] == "deck"]
    rng.shuffle(cards)
    rng.shuffle(decks)
    mix = pick + cards[:REPLAY_CARDS] + decks[:REPLAY_DECKS]
    rng.shuffle(mix)
    T.log(f"training mix: {len(pick)} advice ({ {t: min(cap, len(x)) for t, x in by.items()} }), "
          f"{min(REPLAY_CARDS, len(cards))} card + {min(REPLAY_DECKS, len(decks))} deck replay")
    path = os.path.join(WORK, "mix.jsonl")
    with open(path, "w") as f:
        for r in mix:
            f.write(json.dumps({"messages": r["messages"]}) + "\n")
    return path, len(mix)


def sft(path):
    import inspect
    from datasets import load_dataset
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastLanguageModel
    from unsloth.chat_templates import train_on_responses_only
    model, tok = FastLanguageModel.from_pretrained(BASE, max_seq_length=SEQ, load_in_4bit=True)
    model = FastLanguageModel.get_peft_model(
        model, r=32, lora_alpha=32, lora_dropout=0, bias="none", use_gradient_checkpointing="unsloth",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"], random_state=7)
    ds = load_dataset("json", data_files=path, split="train")
    ds = ds.map(lambda r: {"text": tok.apply_chat_template(r["messages"], tokenize=False, enable_thinking=False)},
                remove_columns=ds.column_names)
    ds = ds.filter(lambda r: len(tok(r["text"]).input_ids) <= SEQ)
    cfg = dict(output_dir=os.path.join(WORK, "ckpt"), per_device_train_batch_size=2, gradient_accumulation_steps=8,
               num_train_epochs=1, max_steps=6 if SMOKE else -1, learning_rate=1e-4 if SIZE == "4b" else 1.5e-4,
               lr_scheduler_type="cosine", warmup_steps=20, logging_steps=10, save_strategy="no", fp16=True, bf16=False,
               optim="adamw_8bit", weight_decay=0.01, max_seq_length=SEQ, dataset_text_field="text", report_to="none", seed=7)
    sig = inspect.signature(SFTConfig.__init__).parameters
    if "max_seq_length" not in sig and "max_length" in sig:
        cfg["max_length"] = cfg.pop("max_seq_length")
    args = SFTConfig(**{k: v for k, v in cfg.items() if k in sig})
    tsig = inspect.signature(SFTTrainer.__init__).parameters
    kw = "processing_class" if "processing_class" in tsig else "tokenizer"
    tr = SFTTrainer(model=model, train_dataset=ds, args=args, **{kw: tok})
    tr = train_on_responses_only(tr, instruction_part="<|im_start|>user\n", response_part="<|im_start|>assistant\n")
    T.log(f"SFT on {len(ds)} examples")
    stats = tr.train()
    T.log(f"SFT done: {stats.metrics}")
    return model, tok, stats.metrics


def dpo(model, tok):
    prefs = rows(os.path.join(ROOT, "data", "advice", "advice_prefs.jsonl"))
    if SMOKE:
        prefs = prefs[:8]
    if len(prefs) < 8:
        T.log(f"only {len(prefs)} preference pairs: skipping DPO")
        return {}
    import inspect
    from datasets import Dataset
    from trl import DPOConfig, DPOTrainer
    from unsloth import PatchDPOTrainer
    PatchDPOTrainer()
    data = [{"prompt": tok.apply_chat_template(p["prompt"], tokenize=False, add_generation_prompt=True, enable_thinking=False),
             "chosen": p["chosen"] + tok.eos_token, "rejected": p["rejected"] + tok.eos_token} for p in prefs]
    ds = Dataset.from_list(data)
    cfg = dict(output_dir=os.path.join(WORK, "dpo"), per_device_train_batch_size=1, gradient_accumulation_steps=8, num_train_epochs=1,
               max_steps=3 if SMOKE else -1, learning_rate=5e-6, beta=0.1, logging_steps=5, save_strategy="no", fp16=True, bf16=False,
               optim="adamw_8bit", max_length=SEQ, max_prompt_length=SEQ - 600, report_to="none", seed=7)
    sig = inspect.signature(DPOConfig.__init__).parameters
    args = DPOConfig(**{k: v for k, v in cfg.items() if k in sig})
    tsig = inspect.signature(DPOTrainer.__init__).parameters
    kw = "processing_class" if "processing_class" in tsig else "tokenizer"
    tr = DPOTrainer(model=model, ref_model=None, args=args, train_dataset=ds, **{kw: tok})
    T.log(f"DPO on {len(ds)} pairs")
    stats = tr.train()
    T.log(f"DPO done: {stats.metrics}")
    return stats.metrics


def generate(path, prompts, max_new=500, batch=8):
    from unsloth import FastLanguageModel
    import torch
    model, tok = FastLanguageModel.from_pretrained(path, max_seq_length=SEQ, load_in_4bit=True)
    FastLanguageModel.for_inference(model)
    tok.padding_side = "left"
    order = sorted(range(len(prompts)), key=lambda i: len(prompts[i]["user"]))     # similar lengths batch together
    outs = [None] * len(prompts)
    for s in range(0, len(order), batch):
        idx = order[s:s + batch]
        texts = [tok.apply_chat_template([{"role": "system", "content": prompts[i]["system"]}, {"role": "user", "content": prompts[i]["user"]}],
                                         tokenize=False, add_generation_prompt=True, enable_thinking=False) for i in idx]
        enc = tok(texts, return_tensors="pt", padding=True, truncation=True, max_length=SEQ - max_new).to(model.device)
        with torch.no_grad():
            gen = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id or tok.eos_token_id)
        for i, t in zip(idx, tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)):
            outs[i] = t
        if s % (batch * 20) == 0:
            T.log(f"  {s}/{len(order)} answered")
    del model
    torch.cuda.empty_cache()
    return outs


def bench_prompts():
    ps = rows(os.path.join(ROOT, "bench", "advice", "prompts.jsonl"))
    rng = random.Random(1)
    by = {}
    for p in ps:
        by.setdefault(p["id"].split("/")[0].rstrip("0123456789"), []).append(p)
    share = {"masked": 0.3, "history": 0.2, "versions": 0.15, "counts": 0.12, "mulligan": 0.15, "explain": 0.08}
    out = []
    for t, xs in by.items():
        # keep whole cases together (a masked case has a gaps and a rank prompt)
        cases = {}
        for p in xs:
            cases.setdefault(p["id"].split("/")[0], []).append(p)
        keys = sorted(cases)
        rng.shuffle(keys)
        n = 0
        for k in keys:
            if n >= share.get(t, 0.1) * BENCH_LIMIT:
                break
            out += cases[k]
            n += len(cases[k])
    out += rows(os.path.join(ROOT, "bench", "advice", "newcards.jsonl"))      # the fresh-card reading set
    return out


def main():
    os.makedirs(WORK, exist_ok=True)
    T.sh("pip install -q --upgrade unsloth trl datasets huggingface_hub")
    results = {"model": NAME, "base": BASE}
    path, n = mixture()
    model, tok, m = sft(path)
    results["sft"] = m
    results["dpo"] = dpo(model, tok)
    model.save_pretrained_merged(os.path.join(WORK, "merged"), tok, save_method="merged_16bit")
    del model
    import torch
    torch.cuda.empty_cache()
    prompts = bench_prompts()
    T.log(f"benchmark: {len(prompts)} prompts")
    answers = {}
    models = [(NAME.replace("-smoke", ""), os.path.join(WORK, "merged")), ("stock-" + SIZE, STOCK)]
    if SIZE == "4b" and not SMOKE:
        models.append(("draw-seven-qwen3-4b-v1", f"{HF_USER}/draw-seven-qwen3-4b"))
    for i, (tag, p) in enumerate(models):
        if i > 0 and (_time.time() - START) / 3600 > BUDGET_H - 2.5:
            T.log(f"skipping {tag}: not enough of the session left to answer and still upload")
            continue
        T.log(f"answering with {tag}")
        try:
            outs = generate(p, prompts)
        except Exception as e:                                   # noqa: BLE001
            T.log(f"  {tag} failed: {e}")
            continue
        answers[tag] = {q["id"]: o for q, o in zip(prompts, outs)}
        json.dump(answers, open(os.path.join(WORK, "advice_answers.json"), "w"))
    if SMOKE:
        T.log(f"smoke run OK: {len(prompts)} prompts answered by {list(answers)}; sample: {next(iter(answers.values()), {}).get(prompts[0]['id'], '')[:300]!r}")
        return
    tokn = T.hf_token()
    from huggingface_hub import HfApi
    api = HfApi(token=tokn)
    rid = f"{HF_USER}/{NAME}"
    api.create_repo(rid, exist_ok=True)
    api.upload_file(path_or_fileobj=os.path.join(WORK, "advice_answers.json"), path_in_repo="bench/advice_answers.json", repo_id=rid)
    json.dump(results, open(os.path.join(WORK, "merged", "train_results.json"), "w"), indent=1)
    T.log("converting for the web page")
    try:
        T.to_mlc()
    except Exception as e:                                       # noqa: BLE001
        T.log(f"MLC conversion failed: {e}")
    for repo, folder in ((NAME, "merged"), (NAME + "-MLC", "mlc")):
        fp = os.path.join(WORK, folder)
        if os.path.isdir(fp):
            api.create_repo(f"{HF_USER}/{repo}", exist_ok=True)
            with open(os.path.join(fp, "README.md"), "w") as f:
                f.write(readme())
            api.upload_folder(folder_path=fp, repo_id=f"{HF_USER}/{repo}", commit_message="draw-seven advice fine-tune")
            T.log(f"uploaded {HF_USER}/{repo}")
    T.log("done")


def readme():
    return f"""---
license: apache-2.0
base_model: {"Qwen/Qwen3-8B" if SIZE == "8b" else "Qwen/Qwen3-4B"}
tags: [magic-the-gathering, mtg, commander, draw-seven]
---
# {NAME}

Fine-tuned for [draw-seven](https://github.com/AidanPlayfair/draw-seven), a Magic: The Gathering goldfish simulator:
card readings, deck analysis, and deck-specific advice (which gaps matter, which shortlisted cards fill them in
this list, what to cut, role counts per bracket, keep-or-mulligan, and how a deck wins). Trained on real decks'
later edits, masked real decks, EDHREC bracket averages and simulator verdicts. Benchmarks: bench/ in the repo.
Unofficial Fan Content permitted under the Wizards of the Coast Fan Content Policy; not approved or endorsed by Wizards.
"""


if __name__ == "__main__":
    main()
