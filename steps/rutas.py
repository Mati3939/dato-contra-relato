"""Where things live on disk."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SOURCES_PATH = BASE_DIR / "sources.json"

# In the cloud the project folder is read-only and nothing survives between
# requests, so results are handed to the browser instead of being stored here.
MODO_NUBE = bool(os.environ.get("VERCEL") or os.environ.get("MODO_NUBE"))

OUTPUTS_DIR = Path(tempfile.gettempdir()) / "dato-contra-relato" if MODO_NUBE else BASE_DIR / "outputs"


def load_sources(path: str | Path = SOURCES_PATH) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
