"""Card vectors: cards that do similar jobs sit close together.

Two ways to build them, compared in bench/similarity.json:
  lsa     TF-IDF of the rules text, squeezed to 64 numbers (no model at all)
  neural  a small open sentence-embedding model (all-MiniLM-L6-v2), squeezed to 64 numbers

Either way the page gets one file, data/cardvec.json: card names plus 64 int8 numbers each (base64).
Nothing runs a model on the page; the vectors are worked out here once.

    python3 tools/cardvec.py --bulk oracle.jsonl.gz --kind lsa --out data/cardvec.json
"""
import argparse
import base64
import json
import os
import re
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
from advice import BulkDB  # noqa: E402
from goldfish import deckai  # noqa: E402

DIM = 64


def card_text(c) -> str:
    t = deckai.text_of(c)
    t = re.sub(r"\{[^}]+\}", lambda m: " sym" + re.sub(r"\W", "", m.group(0)).lower() + " ", t)
    return (c.type_line or "").lower().replace("—", " ") + " . " + t


def build(db, kind: str, min_rank: int = 40000):
    cards = [c for c in db.pool() if c.edhrec_rank and c.edhrec_rank <= min_rank
             and not ("Basic" in c.type_line and "Land" in c.type_line)]
    texts = [card_text(c) for c in cards]
    if kind == "lsa":
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer
        X = TfidfVectorizer(ngram_range=(1, 3), min_df=3, max_df=0.5, sublinear_tf=True).fit_transform(texts)
        M = TruncatedSVD(DIM, random_state=0).fit_transform(X)
    else:
        from sentence_transformers import SentenceTransformer
        m = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")
        E = m.encode(texts, batch_size=256, show_progress_bar=True, normalize_embeddings=True)
        E = E - E.mean(0)
        U, S, Vt = np.linalg.svd(E, full_matrices=False)
        M = E @ Vt[:DIM].T
    M = M / (np.linalg.norm(M, axis=1, keepdims=True) + 1e-9)
    return [c.name for c in cards], M.astype(np.float32)


def save(names, M, path):
    q = np.clip(np.round(M * 127), -127, 127).astype(np.int8)
    json.dump({"dim": DIM, "names": names, "vec": base64.b64encode(q.tobytes()).decode()}, open(path, "w"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bulk", required=True)
    ap.add_argument("--kind", choices=("lsa", "neural"), default="lsa")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    names, M = build(BulkDB(a.bulk), a.kind)
    save(names, M, a.out)
    print(len(names), "cards", os.path.getsize(a.out) // 1024, "KB")


if __name__ == "__main__":
    main()
