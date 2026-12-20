# -*- coding: utf-8 -*-
"""Environment-driven settings. Everything stays on this machine / intranet."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env", override=False)
except Exception:
    pass

# Local, embedded libraries: no Docker, no remote vector DB, no cloud APIs required.
DATA_DIR = Path(os.environ.get("REUSE_DATA_DIR", str(ROOT / "data"))).expanduser().resolve()
QDRANT_PATH = DATA_DIR / "qdrant"
CATALOG_DB = DATA_DIR / "catalog.sqlite3"
CHECKPOINT_DB = DATA_DIR / "checkpoints.sqlite3"
PROMPTS_DB = DATA_DIR / "prompts.sqlite3"
UPLOADS_DIR = DATA_DIR / "uploads"

EMBED_MODEL = os.environ.get("REUSE_EMBED_MODEL", "BAAI/bge-small-zh-v1.5").strip()
EMBED_CACHE = Path(os.environ.get("REUSE_EMBED_CACHE", str(ROOT / "data" / "models" / "hf"))).expanduser().resolve()
EMBED_DEVICE = os.environ.get("REUSE_EMBED_DEVICE", "cpu").strip() or "cpu"
EMBED_BATCH = int(os.environ.get("REUSE_EMBED_BATCH", "8"))
COLLECTION = os.environ.get("REUSE_QDRANT_COLLECTION", "project_docs").strip() or "project_docs"
CHUNK_SIZE = int(os.environ.get("REUSE_CHUNK_SIZE", "420"))
CHUNK_OVERLAP = int(os.environ.get("REUSE_CHUNK_OVERLAP", "48"))
TOP_K = int(os.environ.get("REUSE_TOP_K", "5"))

# Local OpenAI-compatible LLM (self-hosted vLLM / SGLang / DSH gateway etc.).
LLM_BASE_URL = os.environ.get("REUSE_LLM_BASE_URL", "").strip().rstrip("/")
LLM_API_KEY = os.environ.get("REUSE_LLM_API_KEY", "").strip()
LLM_MODEL = os.environ.get("REUSE_LLM_MODEL", "deepseek-chat").strip() or "deepseek-chat"
LLM_TIMEOUT = int(os.environ.get("REUSE_LLM_TIMEOUT", "180"))

# Keep HF/Transformers offline at runtime: the embedding model is cached under data/models/hf.
# (For a fresh intranet install, copy that folder once from an internet-connected machine.)
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
os.environ.setdefault("TORCHINDUCTOR_CACHE_DIR", str(DATA_DIR / "cache" / "torchinductor"))


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    QDRANT_PATH.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    (DATA_DIR / "cache" / "torchinductor").mkdir(parents=True, exist_ok=True)


def llm_configured() -> bool:
    return bool(LLM_BASE_URL)
