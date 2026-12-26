"""Optional local MiniLM encoder. Its only output is a read intent and similarity."""

import logging
import os
import re
from pathlib import Path

_index = None
log = logging.getLogger(__name__)


class Index:
    def __init__(self, path: Path, training: dict):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.tokens = Tokenizer.from_file(str(path / "tokenizer.json"))
        self.tokens.enable_truncation(max_length=64)
        self.tokens.enable_padding()
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 2
        self.encoder = ort.InferenceSession(
            str(path / "model.onnx"),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        examples = [(label, q) for label, lines in training.items() for q in lines]
        self.labels, texts = zip(*examples)
        self.matrix = np.concatenate(
            [self.embed(texts[i : i + 16]) for i in range(0, len(texts), 16)]
        )

    def embed(self, texts):
        np = self.np
        batch = self.tokens.encode_batch(list(texts))
        mask = np.asarray([b.attention_mask for b in batch], dtype=np.int64)
        inputs = {
            "input_ids": np.asarray([b.ids for b in batch], dtype=np.int64),
            "attention_mask": mask,
            "token_type_ids": np.zeros_like(mask),
        }
        features = self.encoder.run(None, inputs)[0]
        pooled = (features * mask[..., None]).sum(axis=1) / mask.sum(
            axis=1, keepdims=True
        )
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-8)

    def query(self, text):
        query = re.sub(r"\b(atlas|beacon|cedar)\b", "this deal", text.lower())
        scores = self.matrix @ self.embed([query])[0]
        best = int(scores.argmax())
        label = self.labels[best]
        other = max(s for s, k in zip(scores, self.labels) if k != label)
        return label, float(scores[best]), float(scores[best] - other)


def load():
    global _index
    folder = os.getenv("MODEL_DIR")
    if folder and _index is None:
        from .intents import TRAINING

        try:
            _index = Index(Path(folder), TRAINING)
        except Exception as exc:  # noqa: BLE001 - optional native runtimes vary by platform
            log.warning(
                "MiniLM unavailable (%s), using lexical classifier", type(exc).__name__
            )


def model_name():
    return "MiniLM + TF-IDF" if _index else "TF-IDF"


def resolve(text: str, lexical: tuple[str, float]) -> tuple[str, float]:
    if _index is None or lexical[1] >= 0.90:
        return lexical
    label, score, margin = _index.query(text)
    if (score >= 0.59 and margin >= 0.035 and score >= lexical[1] - 0.03) or (
        lexical[0] == "unknown" and score >= 0.52 and margin >= 0.06
    ):
        return label, round(score, 4)
    return lexical
