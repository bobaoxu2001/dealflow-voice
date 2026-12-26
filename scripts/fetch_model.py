"""Fetch only the pinned tokenizer and quantized ONNX weights for local inference."""

import hashlib
import os
import urllib.request
from pathlib import Path

ROOT = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/"
FILES = {
    "tokenizer.json": (
        "tokenizer.json",
        "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
    ),
    "model.onnx": (
        "onnx/model_quint8_avx2.onnx",
        "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
    ),
}


def fetch():
    dest = Path(os.getenv("MODEL_DIR", ".models"))
    dest.mkdir(parents=True, exist_ok=True)
    for name, (suffix, digest) in FILES.items():
        path = dest / name
        if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        with urllib.request.urlopen(ROOT + suffix, timeout=100) as r:
            data = r.read(24_000_000)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Invalid model asset: {name}")
        path.write_bytes(data)


if __name__ == "__main__":
    fetch()
