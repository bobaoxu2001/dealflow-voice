"""ASGI deployment entry point for platforms with a writable /tmp."""

import os
from pathlib import Path

if os.getenv("VERCEL"):
    os.environ.setdefault("DB_PATH", "/tmp/dealflow.db")
    os.environ.setdefault(
        "MODEL_DIR", str(Path(__file__).resolve().parent / "model_assets")
    )

from voice.server import app as app  # noqa: E402
