"""Fine-tune the draw-seven model, benchmark it against the stock model, and upload it.

Runs on a Kaggle notebook with a GPU (T4 x2 or P100), Internet on, and a Hugging Face token saved as the
Kaggle secret HF_TOKEN. In the notebook, one cell:

    !git clone --depth 1 https://github.com/AidanPlayfair/draw-seven && python draw-seven/tools/train_model.py

What it does:
  1. LoRA fine-tune of Qwen3-4B (Unsloth, 4-bit) on data/train/train.jsonl: card readings and deck analyses.
  2. Benchmark on data/train/test.jsonl, stock model vs fine-tuned (tools/eval_model.py).
  3. Upload to Hugging Face (HF_USER, default AidanPlayfair):
       draw-seven-qwen3-4b          merged weights + LoRA adapter + benchmark results
       draw-seven-qwen3-4b-MLC      q4f16_1 weights for the web page (WebLLM)
       draw-seven-qwen3-4b-GGUF     q4_k_m for Ollama / the command line
Outputs and results.json are also left in /kaggle/working.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.environ.get("WORK", "/kaggle/working")
BASE = os.environ.get("BASE_MODEL", "unsloth/Qwen3-4B")
WEB_BASE = os.environ.get("WEB_BASE", "mlc-ai/Qwen3-4B-q4f16_1-MLC")      # its config and tokenizer are reused
HF_USER = os.environ.get("HF_USER", "AidanPlayfair")
NAME = os.environ.get("MODEL_NAME", "draw-seven-qwen3-4b")
EPOCHS = float(os.environ.get("EPOCHS", "2"))
SMOKE = bool(os.environ.get("SMOKE"))             # a few steps, tiny benchmark, "-smoke" repos: checks the setup
STEPS = os.environ.get("STEPS") or ("6" if SMOKE else None)
if SMOKE:
    NAME += "-smoke"


def sh(cmd):
    print("+", cmd, flush=True)
    subprocess.run(cmd, shell=True, check=True)


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)
    with open(os.path.join(WORK, "progress.log"), "a") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")


def hf_token():
    try:
        from kaggle_secrets import UserSecretsClient
        cl = UserSecretsClient()
        for label in ("HF_TOKEN", "Mtg try 2", "mtg try 2", "mtg token", "HF token", "hf_token", "huggingface"):
            try:
                v = cl.get_secret(label)
                if v:
                    return v.strip()
            except Exception:
                continue
    except Exception:
        pass
    return os.environ.get("HF_TOKEN")


def train():
    from datasets import load_dataset
    from trl import SFTConfig, SFTTrainer
    from unsloth import FastLanguageModel
    from unsloth.chat_templates import train_on_responses_only

    model, tok = FastLanguageModel.from_pretrained(BASE, max_seq_length=2560, load_in_4bit=True)
    model = FastLanguageModel.get_peft_model(
        model, r=32, lora_alpha=32, lora_dropout=0, bias="none", use_gradient_checkpointing="unsloth",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"], random_state=7)
    ds = load_dataset("json", data_files=os.path.join(ROOT, "data", "train", "train.jsonl"), split="train")
    ds = ds.map(lambda r: {"text": tok.apply_chat_template(r["messages"], tokenize=False, enable_thinking=False)},
                remove_columns=ds.column_names)
    import inspect
    cfg = dict(output_dir=os.path.join(WORK, "ckpt"), per_device_train_batch_size=4, gradient_accumulation_steps=4,
               num_train_epochs=EPOCHS, max_steps=int(STEPS) if STEPS else -1, learning_rate=1.5e-4,
               lr_scheduler_type="cosine", warmup_steps=5 if SMOKE else 30, logging_steps=10, save_strategy="no",
               fp16=True, bf16=False, optim="adamw_8bit", weight_decay=0.01, max_seq_length=2560,
               dataset_text_field="text", report_to="none", seed=7)
    sig = inspect.signature(SFTConfig.__init__).parameters
    if "max_seq_length" not in sig and "max_length" in sig:       # renamed in newer TRL
        cfg["max_length"] = cfg.pop("max_seq_length")
    dropped = [k for k in cfg if k not in sig]
    if dropped:
        log(f"SFTConfig doesn't take {dropped}; leaving them out")
    args = SFTConfig(**{k: v for k, v in cfg.items() if k in sig})
    tsig = inspect.signature(SFTTrainer.__init__).parameters
    tok_kw = "processing_class" if "processing_class" in tsig else "tokenizer"
    tr = SFTTrainer(model=model, train_dataset=ds, args=args, **{tok_kw: tok})
    tr = train_on_responses_only(tr, instruction_part="<|im_start|>user\n", response_part="<|im_start|>assistant\n")
    log(f"training on {len(ds)} examples")
    stats = tr.train()
    log(f"trained: {stats.metrics}")
    model.save_pretrained(os.path.join(WORK, "lora"))
    tok.save_pretrained(os.path.join(WORK, "lora"))
    model.save_pretrained_merged(os.path.join(WORK, "merged"), tok, save_method="merged_16bit")
    if SMOKE:
        return stats.metrics
    try:
        model.save_pretrained_gguf(os.path.join(WORK, "gguf"), tok, quantization_method="q4_k_m")
    except Exception as e:
        log(f"GGUF export skipped: {e}")
    return stats.metrics


def to_mlc():
    """Weights for WebLLM: the stock Qwen3-4B q4f16_1 config and tokenizer, with our weights.
    MLC's wheels segfault on Kaggle's Python 3.13, so the conversion runs in its own Python 3.11 env."""
    from huggingface_hub import snapshot_download
    stock = snapshot_download(WEB_BASE, allow_patterns=["*.json", "*.txt", "tokenizer*", "merges*", "vocab*"])
    out = os.path.join(WORK, "mlc")
    env = "/tmp/mlcenv"
    sh("pip install -q uv")
    sh(f"uv venv -q -p 3.11 {env}")
    sh(f"uv pip install -q -p {env}/bin/python --prerelease allow -f https://mlc.ai/wheels "
       "mlc-llm-nightly-cpu mlc-ai-nightly-cpu safetensors 'numpy<2' ml_dtypes torch psutil requests tqdm transformers sentencepiece tiktoken fastapi uvicorn shortuuid prompt_toolkit --index-strategy unsafe-best-match "
       "--extra-index-url https://download.pytorch.org/whl/cpu")
    sh(f"{env}/bin/python {os.path.dirname(os.path.abspath(__file__))}/mlc_np_convert.py {WORK}/merged --quantization q4f16_1 --device cpu -o {out}")
    if not any(f.startswith("params_shard") for f in os.listdir(out)):
        raise RuntimeError("conversion wrote no weight shards")
    for f in os.listdir(stock):
        if not f.startswith("params_shard") and f not in ("ndarray-cache.json", "tensor-cache.json") and not os.path.exists(os.path.join(out, f)):
            sh(f"cp '{stock}/{f}' '{out}/'")
    sh(f"cp '{out}/tensor-cache.json' '{out}/ndarray-cache.json'")
    return out


def upload(results):
    from huggingface_hub import HfApi
    tok = hf_token()
    if not tok:
        log("no HF_TOKEN secret: skipping upload (files are in /kaggle/working)")
        return
    api = HfApi(token=tok)
    global HF_USER
    try:
        who = api.whoami()
        HF_USER = who["name"]
        log(f"Hugging Face account: {HF_USER} (token role: {who.get('auth', {}).get('accessToken', {}).get('role', '?')})")
    except Exception as e:
        log(f"could not look up the token's account: {e}")
    card = readme(results)
    for repo, folder in ((NAME, "merged"), (NAME + "-MLC", "mlc"), (NAME + "-GGUF", "gguf")):
        path = os.path.join(WORK, folder)
        if not os.path.isdir(path):
            continue
        rid = f"{HF_USER}/{repo}"
        try:
            api.create_repo(rid, exist_ok=True, repo_type="model")
        except Exception as e:
            log(f"Hugging Face refused to create {rid}: {e}\n"
                "The token needs WRITE access: make one at huggingface.co/settings/tokens and put it in the Kaggle secret. "
                "Files are still in /kaggle/working.")
            return
        with open(os.path.join(path, "README.md"), "w") as f:
            f.write(card)
        with open(os.path.join(path, "results.json"), "w") as f:
            json.dump(results, f, indent=1)
        api.upload_folder(folder_path=path, repo_id=rid, commit_message="draw-seven fine-tune")
        log(f"uploaded {rid}")
    if os.path.isdir(os.path.join(WORK, "lora")):
        api.upload_folder(folder_path=os.path.join(WORK, "lora"), repo_id=f"{HF_USER}/{NAME}", path_in_repo="lora")


def readme(r):
    rows = []
    for task, m in r.get("benchmark", {}).items():
        for k in sorted(set(m["stock"]) | set(m["tuned"])):
            rows.append(f"| {task} | {k} | {m.get('readers', {}).get(k, '–')} | {m['stock'].get(k, '–')} | {m['tuned'].get(k, '–')} |")
    return f"""---
license: apache-2.0
base_model: Qwen/Qwen3-4B
tags: [magic-the-gathering, mtg, commander, draw-seven]
---
# {NAME}

Qwen3-4B fine-tuned for [draw-seven](https://github.com/AidanPlayfair/draw-seven), a Magic: The Gathering
goldfish simulator. It reads cards into the simulator's effect format (docs/CARD_SCHEMA.md) and analyses
Commander decks: bracket, win lines, speed, role counts against the bracket, advice. Training targets
were checked by hand or by the simulator. Unofficial Fan Content permitted under the Wizards of the
Coast Fan Content Policy; not approved or endorsed by Wizards.

## Benchmark (held-out cards and decks)

| Task | Metric | Text readers | Stock Qwen3-4B | Fine-tuned |
|---|---|---|---|---|
{chr(10).join(rows)}

Training: {json.dumps(r.get('train', {}))}
"""


def main():
    os.makedirs(WORK, exist_ok=True)
    sh("pip install -q --upgrade unsloth trl datasets huggingface_hub")
    results = {"base": BASE}
    results["train"] = train()
    log("benchmarking")
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import eval_model
    try:
        results["benchmark"] = eval_model.run(BASE, os.path.join(WORK, "merged"), os.path.join(ROOT, "data", "train", "test.jsonl"),
                                              limit=6 if SMOKE else None)
    except Exception as e:
        import traceback
        log(f"benchmark failed: {e}\n{traceback.format_exc()}")
        results["benchmark_error"] = str(e)
    json.dump(results, open(os.path.join(WORK, "results.json"), "w"), indent=1)
    log(json.dumps(results.get("benchmark", results.get("benchmark_error"))))
    try:
        to_mlc()
    except Exception as e:
        log(f"MLC conversion failed: {e}")
        sh(f"rm -rf {WORK}/mlc")
    upload(results)
    log("done")


if __name__ == "__main__":
    main()
