# -*- coding: utf-8 -*-
r"""Pre-download the local embedding model into the project's HF cache directory.

Usage (after installing requirements):
    .\.venv\Scripts\python.exe scripts\download_model.py

Offline/intranet alternative: copy a prepared `data/models/hf` folder from another
machine and do not run this script. `run.cmd` starts the app with HF_HUB_OFFLINE=1.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Download BAAI/bge-small-zh-v1.5 into data/models/hf")
    parser.add_argument("--repo", default=os.environ.get("REUSE_EMBED_MODEL", "BAAI/bge-small-zh-v1.5"))
    parser.add_argument("--cache", default=os.environ.get("REUSE_EMBED_CACHE", str(ROOT / "data" / "models" / "hf")))
    parser.add_argument("--endpoint", default=os.environ.get("HF_ENDPOINT", ""), help="optional Hugging Face mirror, e.g. https://hf-mirror.com")
    args = parser.parse_args()

    cache = Path(args.cache).expanduser().resolve()
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HUB_OFFLINE"] = "0"
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    if args.endpoint:
        os.environ["HF_ENDPOINT"] = args.endpoint
    try:
        from huggingface_hub import snapshot_download
        print(f"Downloading {args.repo} -> {cache}")
        snapshot_download(repo_id=args.repo, cache_dir=str(cache))
        print("Model cache ready:", cache)
        print("Now start with: run.cmd")
        return 0
    except Exception as exc:
        print(f"[!] Model download failed: {exc}", file=sys.stderr)
        print("    For an offline/intranet machine: copy a prepared 'data/models/hf' folder into this project and rerun setup.cmd.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
