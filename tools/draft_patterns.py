"""Draft new rules-engine patterns for a new set with an open model, then check every draft against card text.

The model never decides anything on its own. Each draft is a regex plus the effect it sets
(docs/CARD_SCHEMA.md keys). A draft is only proposed if, run over every Commander-legal card:
  * the regex compiles and matches between 1 and --max-hits cards (not a vague catch-all),
  * it fixes at least one hand-labelled card the engine got wrong,
  * it breaks no labelled card (adds a key the label doesn't have, or a different value).
Proposals land in --out for a person to read (with sample cards each one matches); merging into
data/patterns.json is a separate, deliberate step:  python3 tools/draft_patterns.py merge --ids ...

Steps:
  gaps     list labelled cards the engine reads wrong                    (runs anywhere)
  draft    ask a model for patterns (transformers; a GPU, e.g. Kaggle)   --model Qwen/Qwen3-14B
  check    validate drafts (from draft, or a hand-written JSON file)    (runs anywhere)
  merge    copy chosen proposals into data/patterns.json

    python3 tools/draft_patterns.py gaps  --bulk oracle.jsonl.gz --labels bench/new_cards.json --out /tmp/gaps.json
    python3 tools/draft_patterns.py draft --gaps /tmp/gaps.json --model Qwen/Qwen3-14B --out /tmp/drafts.json
    python3 tools/draft_patterns.py check --bulk oracle.jsonl.gz --labels bench/new_cards.json --drafts /tmp/drafts.json --out bench/pattern_drafts.json
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

ROOT = os.path.join(os.path.dirname(__file__), "..")


def load_labels(paths):
    out = {}
    for p in paths:
        d = json.load(open(p))
        out.update(d.get("cards", d) if isinstance(d, dict) else {})
    return out


def engine_read(c, use_patterns=True):
    from goldfish import battle
    e = battle._read(c.name, c.type_line or "", c.oracle or "", c.power, c.toughness, tuple(c.keywords or ()),
                     c.mana_cost or "", c.mv)
    if use_patterns:
        e = battle.apply_patterns(dict(e), battle.text(c))
    return e


def _same(a, b):
    return json.dumps(a, sort_keys=True, default=list) == json.dumps(b, sort_keys=True, default=list)


def diff(label: dict, got: dict) -> dict:
    """Keys the engine is missing or has wrong, relative to the label (keywords the engine reads anyway are ignored)."""
    from goldfish import battle
    lab = battle.normalise(label)
    missing = {k: v for k, v in lab.items() if k not in got or not _same(got[k], v)}
    extra = [k for k in got if k not in lab and k not in ("haste", "double strike", "lifelink", "infect", "toxic")]
    return {"missing": missing, "extra": extra}


def cmd_gaps(a):
    from advice import BulkDB
    from goldfish import battle
    db = BulkDB(a.bulk)
    labels = load_labels(a.labels)
    rows = []
    for name, lab in labels.items():
        c = db.get(name)
        if not c or not lab:
            continue
        d = diff(lab, engine_read(c))
        if d["missing"]:
            rows.append({"name": c.name, "text": battle.text(c), "type": c.type_line, "label": lab, "missing": list(d["missing"])})
    json.dump(rows, open(a.out, "w"), indent=1)
    print(len(rows), "labelled cards the engine reads wrong")


PROMPT = """You extend a rules engine that reads Magic: The Gathering cards with regular expressions.
The engine lower-cases the rules text, drops reminder text, and writes the card's own name as ~.
Effects use these keys:
{schema}

Card text (as the engine sees it):
{text}

Correct effects for this card:
{label}

Write ONE Python regular expression that matches this wording, written so it also matches other cards
that use the same template (use \\d+|x|a|one|two|three for numbers, [^.]* for gaps, no card names).
Use "$1", "$2" in the effect values for numbers captured by groups. Reply with JSON only:
{{"re": "...", "set": {{...}}}}"""


def cmd_draft(a):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    gaps = json.load(open(a.gaps))
    schema = open(os.path.join(ROOT, "docs", "CARD_SCHEMA.md")).read()[:3500]
    tok = AutoTokenizer.from_pretrained(a.model)
    kw = {}
    if a.four_bit:
        from transformers import BitsAndBytesConfig
        kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.float16)
    mod = AutoModelForCausalLM.from_pretrained(a.model, dtype=torch.float16, device_map="auto", **kw)
    out = []
    for g in gaps:
        lab = {k: g["label"][k] for k in g["missing"]}
        msg = PROMPT.format(schema=schema, text=g["text"], label=json.dumps(lab))
        ids = tok.apply_chat_template([{"role": "user", "content": msg}], add_generation_prompt=True, enable_thinking=False,
                                      return_tensors="pt", return_dict=True)["input_ids"].to(mod.device)
        for s in range(a.samples):
            gen = mod.generate(input_ids=ids, max_new_tokens=200, do_sample=s > 0, temperature=0.7)
            txt = tok.decode(gen[0, ids.shape[1]:], skip_special_tokens=True)
            m = re.search(r"\{.*\}", txt, re.S)
            try:
                d = json.loads(m.group(0)) if m else None
            except ValueError:
                d = None
            if isinstance(d, dict) and isinstance(d.get("re"), str) and isinstance(d.get("set"), dict):
                out.append({"for": g["name"], "re": d["re"], "set": d["set"]})
        print(g["name"], sum(1 for x in out if x["for"] == g["name"]), "drafts", flush=True)
    json.dump(out, open(a.out, "w"), indent=1)
    if a.upload_to:                                     # Kaggle: hand the drafts back through Hugging Face
        from huggingface_hub import HfApi
        from train_model import hf_token
        HfApi(token=hf_token()).upload_file(path_or_fileobj=a.out, path_in_repo="bench/pattern_drafts_raw.json",
                                            repo_id=a.upload_to)
        print("uploaded to", a.upload_to)


def cmd_check(a):
    from advice import BulkDB
    from goldfish import battle
    db = BulkDB(a.bulk)
    labels = load_labels(a.labels)
    cards = [c for c in db.pool()]
    live = {c.name: battle.text(c) for c in cards}
    base = {}
    lab_cards = {n: db.get(n) for n in labels if db.get(n)}
    for n, c in lab_cards.items():
        base[n] = engine_read(c)
    drafts = json.load(open(a.drafts))
    results, seen = [], set()
    for i, d in enumerate(drafts):
        key = (d["re"], json.dumps(d["set"], sort_keys=True))
        if key in seen:
            continue
        seen.add(key)
        r = {"id": f"p{i}", "for": d.get("for"), "re": d["re"], "set": d["set"], "ok": False}
        try:
            rx = re.compile(d["re"])
        except re.error as err:
            r["why"] = f"bad regex: {err}"
            results.append(r)
            continue
        if "$" in json.dumps(d["set"]) and rx.groups == 0:
            r["why"] = "uses $N but captures nothing"
            results.append(r)
            continue
        hits = [n for n, t in live.items() if rx.search(t)]
        r["hits"], r["sample"] = len(hits), hits[:12]
        fixes, breaks = [], []
        for n, c in lab_cards.items():
            if not rx.search(live.get(c.name, battle.text(c))):
                continue
            before = diff(labels[n], base[n])
            try:
                after_e = battle.apply_patterns(dict(base[n]), battle.text(c), [(rx, d["set"])])
            except Exception as err:
                r["why"] = f"value error: {err}"
                break
            after = diff(labels[n], after_e)
            if len(after["missing"]) < len(before["missing"]):
                fixes.append(n)
            if len(after["extra"]) > len(before["extra"]) or (len(after["missing"]) > len(before["missing"])):
                breaks.append(n)
        r["fixes"], r["breaks"] = fixes, breaks
        r["generalises"] = len(hits) > len(fixes)
        if "why" not in r:
            if not hits:
                r["why"] = "matches no card"
            elif len(hits) > a.max_hits:
                r["why"] = f"too broad ({len(hits)} cards)"
            elif breaks:
                r["why"] = "breaks labelled cards"
            elif not fixes:
                r["why"] = "fixes no labelled card"
            else:
                r["ok"] = True
        results.append(r)
    ok = [r for r in results if r["ok"]]
    json.dump({"drafts": len(drafts), "unique": len(results), "proposed": len(ok), "results": results},
              open(a.out, "w"), indent=1)
    print(f"{len(results)} unique drafts, {len(ok)} pass every check")
    for r in ok:
        print(" ", r["id"], r["re"], json.dumps(r["set"]), "fixes", r["fixes"], "matches", r["hits"])


def cmd_merge(a):
    rep = json.load(open(a.report))
    path = os.path.join(ROOT, "data", "patterns.json")
    cur = json.load(open(path)) if os.path.exists(path) else []
    have = {r["re"] for r in cur}
    for r in rep["results"]:
        if r["id"] in a.ids and r["ok"] and r["re"] not in have:
            cur.append({"re": r["re"], "set": r["set"], "note": f"drafted for {r['for']}; matches {r['hits']} cards"})
    json.dump(cur, open(path, "w"), indent=1)
    print(len(cur), "patterns in data/patterns.json")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gaps")
    g.add_argument("--bulk", required=True)
    g.add_argument("--labels", nargs="+", required=True)
    g.add_argument("--out", required=True)
    d = sub.add_parser("draft")
    d.add_argument("--gaps", required=True)
    d.add_argument("--model", default="Qwen/Qwen3-14B")
    d.add_argument("--samples", type=int, default=3)
    d.add_argument("--four-bit", action="store_true")
    d.add_argument("--upload-to", help="Hugging Face repo to put the drafts in (uses the Kaggle secret)")
    d.add_argument("--out", required=True)
    c = sub.add_parser("check")
    c.add_argument("--bulk", required=True)
    c.add_argument("--labels", nargs="+", required=True)
    c.add_argument("--drafts", required=True)
    c.add_argument("--max-hits", type=int, default=300)
    c.add_argument("--out", required=True)
    m = sub.add_parser("merge")
    m.add_argument("--report", required=True)
    m.add_argument("--ids", nargs="+", required=True)
    a = ap.parse_args()
    {"gaps": cmd_gaps, "draft": cmd_draft, "check": cmd_check, "merge": cmd_merge}[a.cmd](a)


if __name__ == "__main__":
    main()
