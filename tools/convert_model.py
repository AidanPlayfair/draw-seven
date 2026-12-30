"""Convert the uploaded fine-tune for the browser (WebLLM / MLC) without retraining.

Run on Kaggle (internet on, the HF write token attached as a secret):
    !rm -rf draw-seven && git clone --depth 1 https://github.com/AidanPlayfair/draw-seven && python draw-seven/tools/convert_model.py

It downloads <account>/draw-seven-qwen3-4b, converts it to q4f16_1 MLC weights in a Python 3.11
environment (MLC's wheels crash on Kaggle's Python 3.13), reuses the stock Qwen3-4B MLC config and
tokenizer, and uploads <account>/draw-seven-qwen3-4b-MLC.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import train_model as T  # noqa: E402  (helpers only; importing it trains nothing)


def main():
    from huggingface_hub import HfApi, snapshot_download
    tok = T.hf_token()
    if not tok:
        sys.exit("no Hugging Face token secret attached")
    api = HfApi(token=tok)
    user = api.whoami()["name"]
    src = f"{user}/{T.NAME}"
    T.log(f"downloading {src}")
    merged = os.path.join(T.WORK, "merged")
    snapshot_download(src, local_dir=merged, token=tok, ignore_patterns=["lora/*", "*.md", "results.json"])

    stock = snapshot_download(T.WEB_BASE, allow_patterns=["*.json", "*.txt", "tokenizer*", "merges*", "vocab*"])
    out = os.path.join(T.WORK, "mlc")
    env = "/tmp/mlcenv"
    T.sh("pip install -q uv")
    T.sh(f"uv venv -q -p 3.11 {env}")
    T.sh(f"uv pip install -q -p {env}/bin/python --prerelease allow -f https://mlc.ai/wheels "
         "mlc-llm-nightly-cpu mlc-ai-nightly-cpu safetensors 'numpy<2' ml_dtypes torch psutil requests tqdm "
         "transformers sentencepiece tiktoken fastapi uvicorn shortuuid prompt_toolkit "
         "--index-strategy unsafe-best-match --extra-index-url https://download.pytorch.org/whl/cpu")
    T.sh(f"{env}/bin/python {os.path.dirname(os.path.abspath(__file__))}/mlc_np_convert.py {merged} --quantization q4f16_1 --device cpu -o {out}")
    if not any(f.startswith("params_shard") for f in os.listdir(out)):
        sys.exit("conversion wrote no weight shards")
    import json
    import shutil
    mine = json.load(open(os.path.join(out, "tensor-cache.json")))
    ref = json.load(open(os.path.join(stock, "tensor-cache.json" if os.path.exists(
        os.path.join(stock, "tensor-cache.json")) else "ndarray-cache.json")))
    lay = lambda d: sorted((r["name"], tuple(r["shape"]), r["dtype"]) for s in d["records"] for r in s["records"])
    if lay(mine) != lay(ref):
        sys.exit("converted tensor names/shapes differ from the stock Qwen3-4B MLC build; "
                 "the prebuilt WebLLM library would not load them")
    T.log(f"tensor layout matches stock ({len(lay(mine))} tensors)")
    shutil.copy(os.path.join(out, "tensor-cache.json"), os.path.join(out, "ndarray-cache.json"))
    for f in os.listdir(stock):
        if not f.startswith("params_shard") and f not in ("ndarray-cache.json", "tensor-cache.json") and not os.path.exists(os.path.join(out, f)):
            T.sh(f"cp '{stock}/{f}' '{out}/'")

    rid = f"{user}/{T.NAME}-MLC"
    api.create_repo(rid, exist_ok=True, repo_type="model")
    with open(os.path.join(out, "README.md"), "w") as f:
        f.write(f"---\nlicense: apache-2.0\nbase_model: {src}\ntags: [mlc-llm, web-llm, magic-the-gathering]\n---\n"
                f"# {T.NAME}-MLC\n\nq4f16_1 MLC weights of [{src}](https://huggingface.co/{src}) for WebLLM. "
                "Uses the model library of mlc-ai/Qwen3-4B-q4f16_1-MLC.\n")
    api.upload_folder(folder_path=out, repo_id=rid, commit_message="MLC q4f16_1 weights")
    T.log(f"uploaded {rid}")


if __name__ == "__main__":
    main()
