# -*- coding: utf-8 -*-
"""Local knowledge store: LlamaIndex + Qdrant local + local BGE model + versioned corpus.

No remote service is used:
- embeddings: BAAI/bge-small-zh-v1.5 loaded by sentence-transformers from data/models/hf;
- vector store: qdrant-client embedded local mode under data/qdrant;
- metadata & version manifests: SQLite under data/catalog.sqlite3.

Versioning model (v0.2):
- every successful ingest / source removal / source restore / knowledge extraction / rollback
  creates a new immutable version row holding a full logical manifest of the corpus;
- the active version is recorded in `meta.current_version_id`;
- rollback restores the manifest and rebuilds the local Qdrant collection from raw texts and
  knowledge cards (raw text files under data/uploads are never deleted on source removal);
- rollback itself creates a new version, so history is append-only and every recovery is auditable.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import threading
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_name(name: str) -> str:
    name = (name or "document.md").replace("\\", "/").split("/")[-1].strip() or "document.md"
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)[:140]


def _json_load(value, fallback):
    if value in (None, ""):
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _norm_title(title: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", title or "").strip().lower())


class LocalKnowledgeStore:
    def __init__(self):
        config.ensure_dirs()
        self._lock = threading.RLock()
        self._embed = None
        self._client = None
        self._index = None
        self._init_catalog()
        self._ensure_baseline_version()

    # ------------------------------------------------------------------ catalog
    def _catalog_conn(self):
        conn = sqlite3.connect(str(config.CATALOG_DB), timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_catalog(self):
        conn = self._catalog_conn()
        try:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sha256 TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    filename TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL DEFAULT 'markdown',
                    text_chars INTEGER NOT NULL DEFAULT 0,
                    chunks INTEGER NOT NULL DEFAULT 0,
                    storage_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    updated_at TEXT NOT NULL DEFAULT ''
                )"""
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(sources)").fetchall()}
            if "status" not in cols:
                conn.execute("ALTER TABLE sources ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
            if "updated_at" not in cols:
                conn.execute("ALTER TABLE sources ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
            conn.execute("UPDATE sources SET updated_at = created_at WHERE updated_at = ''")

            conn.execute(
                """CREATE TABLE IF NOT EXISTS knowledge_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER NOT NULL,
                    logical_key TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'concept',
                    statement TEXT NOT NULL,
                    roles TEXT NOT NULL DEFAULT '[]',
                    tags TEXT NOT NULL DEFAULT '[]',
                    confidence REAL NOT NULL DEFAULT 0.7,
                    evidence TEXT NOT NULL DEFAULT '[]',
                    version INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'active',
                    extraction_prompt_version INTEGER NOT NULL DEFAULT 0,
                    model TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    summary TEXT NOT NULL DEFAULT '',
                    manifest_json TEXT NOT NULL,
                    stats_json TEXT NOT NULL DEFAULT '{}',
                    rollback_to INTEGER,
                    created_at TEXT NOT NULL
                )"""
            )
            conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _source_row(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "title": row["title"], "filename": row["filename"], "kind": row["kind"],
            "text_chars": row["text_chars"], "chunks": row["chunks"], "sha256": row["sha256"],
            "created_at": row["created_at"], "updated_at": row["updated_at"] if "updated_at" in row.keys() else row["created_at"],
            "status": row["status"] if "status" in row.keys() else "active",
        }

    @staticmethod
    def _knowledge_row(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"], "source_id": row["source_id"], "logical_key": row["logical_key"],
            "title": row["title"], "kind": row["kind"], "statement": row["statement"],
            "roles": _json_load(row["roles"], []), "tags": _json_load(row["tags"], []),
            "confidence": row["confidence"], "evidence": _json_load(row["evidence"], []),
            "version": row["version"], "status": row["status"],
            "extraction_prompt_version": row["extraction_prompt_version"], "model": row["model"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    # ---------------------------------------------------------- version helpers
    def _snapshot_state(self, conn) -> dict:
        return {
            "sources": [dict(r) for r in conn.execute("SELECT * FROM sources ORDER BY id").fetchall()],
            "knowledge_items": [dict(r) for r in conn.execute("SELECT * FROM knowledge_items ORDER BY id").fetchall()],
            "config": {"embedding_model": config.EMBED_MODEL, "chunk_size": config.CHUNK_SIZE, "chunk_overlap": config.CHUNK_OVERLAP},
        }

    def _snapshot_stats(self, conn) -> dict:
        active_sources = conn.execute("SELECT COUNT(*) FROM sources WHERE status = 'active'").fetchone()[0]
        removed_sources = conn.execute("SELECT COUNT(*) FROM sources WHERE status = 'removed'").fetchone()[0]
        chunks = conn.execute("SELECT COALESCE(SUM(chunks), 0) FROM sources WHERE status = 'active'").fetchone()[0]
        items = conn.execute(
            "SELECT COUNT(*) FROM knowledge_items k JOIN sources s ON s.id = k.source_id WHERE k.status = 'active' AND s.status = 'active'"
        ).fetchone()[0]
        return {"sources": active_sources, "removed_sources": removed_sources, "chunks": chunks, "knowledge_items": items}

    def _current_version_id(self, conn=None) -> int | None:
        own = conn is None
        if own:
            conn = self._catalog_conn()
        try:
            row = conn.execute("SELECT value FROM meta WHERE key = 'current_version_id'").fetchone()
            return int(row["value"]) if row else None
        except (sqlite3.Error, TypeError, ValueError):
            return None
        finally:
            if own:
                conn.close()

    @staticmethod
    def _version_public(row: sqlite3.Row, current_id: int | None) -> dict:
        return {
            "id": row["id"], "kind": row["kind"], "title": row["title"], "summary": row["summary"],
            "rollback_to": row["rollback_to"], "created_at": row["created_at"],
            "current": row["id"] == current_id, "stats": _json_load(row["stats_json"], {}),
        }

    def _create_version(self, kind: str, title: str, summary: str = "", rollback_to: int | None = None) -> dict:
        conn = self._catalog_conn()
        try:
            manifest = self._snapshot_state(conn)
            stats = self._snapshot_stats(conn)
            cur = conn.execute(
                "INSERT INTO versions(kind, title, summary, manifest_json, stats_json, rollback_to, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (kind, title[:300], summary[:1000], json.dumps(manifest, ensure_ascii=False), json.dumps(stats, ensure_ascii=False), rollback_to, _now()),
            )
            vid = cur.lastrowid
            conn.execute("INSERT INTO meta(key, value) VALUES ('current_version_id', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (str(vid),))
            conn.commit()
            row = conn.execute("SELECT * FROM versions WHERE id = ?", (vid,)).fetchone()
            return self._version_public(row, vid)
        finally:
            conn.close()

    def _ensure_baseline_version(self):
        with self._lock:
            try:
                conn = self._catalog_conn()
                try:
                    n = conn.execute("SELECT COUNT(*) FROM versions").fetchone()[0]
                finally:
                    conn.close()
                if n == 0:
                    self._create_version("baseline", "初始基线", "为已有数据创建初始版本；可随时回滚到此状态。")
            except Exception:
                # Never make startup fail because an audit table could not be written.
                pass

    def list_versions(self) -> list[dict]:
        conn = self._catalog_conn()
        try:
            current = self._current_version_id(conn)
            rows = conn.execute("SELECT * FROM versions ORDER BY id DESC").fetchall()
            return [self._version_public(r, current) for r in rows]
        finally:
            conn.close()

    def _restore_tables(self, conn, manifest: dict):
        conn.execute("DELETE FROM knowledge_items")
        conn.execute("DELETE FROM sources")
        for table, key in (("sources", "sources"), ("knowledge_items", "knowledge_items")):
            rows = manifest.get(key) or []
            if not rows:
                continue
            cols = list(rows[0].keys())
            placeholders = ",".join("?" for _ in cols)
            for row in rows:
                conn.execute(f"INSERT INTO {table}({','.join(cols)}) VALUES ({placeholders})", [row.get(c) for c in cols])

    def _validate_manifest_files(self, manifest: dict):
        missing = []
        for s in manifest.get("sources") or []:
            if s.get("status") == "active":
                p = s.get("storage_path") or ""
                if not p or not Path(p).exists():
                    missing.append(f"#{s.get('id')} {s.get('title')}")
        if missing:
            raise ValueError("回滚失败：以下来源的原文快照文件不存在：" + "、".join(missing[:5]))

    def rollback_to_version(self, version_id: int) -> dict:
        with self._lock:
            conn = self._catalog_conn()
            try:
                target = conn.execute("SELECT * FROM versions WHERE id = ?", (version_id,)).fetchone()
                if target is None:
                    raise ValueError(f"版本不存在：#{version_id}")
                manifest = _json_load(target["manifest_json"], {})
                self._validate_manifest_files(manifest)
                before = self._snapshot_state(conn)
                self._restore_tables(conn, manifest)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            try:
                self._rebuild_index()
            except Exception as exc:
                # Safety net: restore the pre-rollback corpus and index.
                conn = self._catalog_conn()
                try:
                    self._restore_tables(conn, before)
                    conn.commit()
                finally:
                    conn.close()
                try:
                    self._rebuild_index()
                except Exception:
                    pass
                raise RuntimeError(f"回滚重建向量索引失败，已恢复回滚前状态：{exc}") from exc
            new_version = self._create_version(
                "rollback", f"回滚到 v{version_id}", f"恢复版本 v{version_id}（{target['title']}）的完整逻辑快照。", rollback_to=version_id
            )
            return {"ok": True, "version": new_version, "rolled_back_to": version_id, "message": f"已回滚到 v{version_id}，并记录为新的回滚版本 v{new_version['id']}。"}

    # --------------------------------------------------------------- models/index
    def _get_embed(self):
        if self._embed is None:
            from llama_index.embeddings.huggingface import HuggingFaceEmbedding
            self._embed = HuggingFaceEmbedding(
                model_name=config.EMBED_MODEL,
                cache_folder=str(config.EMBED_CACHE),
                device=config.EMBED_DEVICE,
                embed_batch_size=config.EMBED_BATCH,
            )
        return self._embed

    def _get_client(self):
        if self._client is None:
            from qdrant_client import QdrantClient
            self._client = QdrantClient(path=str(config.QDRANT_PATH))
        return self._client

    def _get_index(self):
        if self._index is None:
            from llama_index.core import VectorStoreIndex
            from llama_index.vector_stores.qdrant import QdrantVectorStore
            vs = QdrantVectorStore(client=self._get_client(), collection_name=config.COLLECTION)
            self._index = VectorStoreIndex.from_vector_store(vs, embed_model=self._get_embed())
        return self._index

    def embedding_loaded(self) -> bool:
        return self._embed is not None

    # ------------------------------------------------------------------- ingest
    def ingest_text(self, title: str, text: str, kind: str = "markdown", filename: str = "") -> dict:
        title = (title or "").strip()[:300]
        text = (text or "").strip()
        if not title:
            raise ValueError("title 不能为空")
        if not text:
            raise ValueError("text 不能为空")
        kind = (kind or "markdown").strip()[:40] or "markdown"
        filename = (filename or "").strip()
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()

        with self._lock:
            conn = self._catalog_conn()
            try:
                existing = conn.execute("SELECT * FROM sources WHERE sha256 = ?", (sha,)).fetchone()
                if existing is not None:
                    status = existing["status"] if "status" in existing.keys() else "active"
                    msg = "相同内容已存在，未重复入库。" if status == "active" else "相同内容已存在，但当前已被移除；可在来源列表中恢复。"
                    return {"duplicate": True, "source": self._source_row(existing), "message": msg}

                from llama_index.core import Document, StorageContext, VectorStoreIndex
                from llama_index.core.node_parser import SentenceSplitter
                from llama_index.vector_stores.qdrant import QdrantVectorStore

                now = _now()
                cur = conn.execute(
                    "INSERT INTO sources(sha256, title, filename, kind, text_chars, chunks, storage_path, created_at, status, updated_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?, 'active', ?)",
                    (sha, title, filename, kind, len(text), "", now, now),
                )
                source_id = cur.lastrowid
                conn.commit()
                indexed = False
                try:
                    ext = Path(filename).suffix if filename else ".md"
                    raw_path = config.UPLOADS_DIR / f"{sha[:12]}_{_safe_name((Path(filename).stem if filename else title[:50]) + ext)}"
                    raw_path.write_text(text, encoding="utf-8")

                    doc = Document(
                        text=text,
                        metadata={"entry_type": "chunk", "source_id": source_id, "title": title, "filename": filename, "kind": kind, "sha256": sha},
                    )
                    splitter = SentenceSplitter(chunk_size=config.CHUNK_SIZE, chunk_overlap=config.CHUNK_OVERLAP)
                    chunks = len(splitter.get_nodes_from_documents([doc]))
                    vs = QdrantVectorStore(client=self._get_client(), collection_name=config.COLLECTION)
                    storage_context = StorageContext.from_defaults(vector_store=vs)
                    self._index = VectorStoreIndex.from_documents(
                        [doc], storage_context=storage_context, embed_model=self._get_embed(),
                        transformations=[splitter], show_progress=False,
                    )
                    indexed = True
                    conn.execute("UPDATE sources SET chunks = ?, storage_path = ?, updated_at = ? WHERE id = ?", (chunks, str(raw_path), _now(), source_id))
                    conn.commit()
                    version = self._create_version("ingest", f"入库：{title}", f"新增来源 #{source_id}，{chunks} 个 chunk。")
                    row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
                    return {"duplicate": False, "source": self._source_row(row), "version": version, "message": f"已入库（{chunks} 个 chunk），并创建版本 v{version['id']}。"}
                except Exception:
                    conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
                    conn.commit()
                    if indexed:
                        try:
                            self._rebuild_index()
                        except Exception:
                            pass
                    raise
            finally:
                conn.close()

    def get_source(self, source_id: int) -> dict:
        conn = self._catalog_conn()
        try:
            row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
            if row is None:
                raise ValueError(f"来源不存在：#{source_id}")
            d = self._source_row(row)
            p = Path(row["storage_path"] or "")
            d["raw_text"] = p.read_text(encoding="utf-8") if p.exists() else ""
            return d
        finally:
            conn.close()

    def list_sources(self) -> list[dict]:
        conn = self._catalog_conn()
        try:
            rows = conn.execute("SELECT * FROM sources ORDER BY id DESC").fetchall()
            counts = {r["source_id"]: r["n"] for r in conn.execute("SELECT source_id, COUNT(*) AS n FROM knowledge_items WHERE status = 'active' GROUP BY source_id").fetchall()}
            out = []
            for r in rows:
                d = self._source_row(r)
                d["knowledge_items"] = counts.get(r["id"], 0)
                out.append(d)
            return out
        finally:
            conn.close()

    def remove_source(self, source_id: int) -> dict:
        with self._lock:
            conn = self._catalog_conn()
            try:
                row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
                if row is None:
                    raise ValueError(f"来源不存在：#{source_id}")
                if row["status"] == "removed":
                    raise ValueError(f"来源 #{source_id} 已经被移除")
                conn.execute("UPDATE sources SET status = 'removed', updated_at = ? WHERE id = ?", (_now(), source_id))
                conn.commit()
            finally:
                conn.close()
            self._rebuild_index()
            version = self._create_version("remove", f"移除来源：{row['title']}", f"来源 #{source_id} 已从检索中移除；原文与知识条目保留，可恢复或回滚。")
            return {"ok": True, "version": version, "message": f"已移除来源 #{source_id}，并创建版本 v{version['id']}。可恢复或回滚。"}

    def restore_source(self, source_id: int) -> dict:
        with self._lock:
            conn = self._catalog_conn()
            try:
                row = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
                if row is None:
                    raise ValueError(f"来源不存在：#{source_id}")
                if row["status"] == "active":
                    raise ValueError(f"来源 #{source_id} 当前已经是 active")
                if not row["storage_path"] or not Path(row["storage_path"]).exists():
                    raise ValueError("原文快照文件不存在，无法恢复")
                conn.execute("UPDATE sources SET status = 'active', updated_at = ? WHERE id = ?", (_now(), source_id))
                conn.commit()
            finally:
                conn.close()
            self._rebuild_index()
            version = self._create_version("restore", f"恢复来源：{row['title']}", f"来源 #{source_id} 已恢复到检索索引。")
            return {"ok": True, "version": version, "message": f"已恢复来源 #{source_id}，并创建版本 v{version['id']}。"}

    # ------------------------------------------------------------ knowledge cards
    def list_knowledge(self) -> list[dict]:
        conn = self._catalog_conn()
        try:
            rows = conn.execute(
                """SELECT k.*, s.title AS source_title, s.filename AS source_filename
                   FROM knowledge_items k JOIN sources s ON s.id = k.source_id
                   WHERE k.status = 'active' AND s.status = 'active' ORDER BY k.id DESC"""
            ).fetchall()
            out = []
            for r in rows:
                d = self._knowledge_row(r)
                d["source_title"] = r["source_title"]
                d["source_filename"] = r["source_filename"]
                out.append(d)
            return out
        finally:
            conn.close()

    def publish_knowledge_items(self, source_id: int, items: list[dict], prompt_version: int = 0, model: str = "") -> dict:
        """Upsert validated knowledge cards for one source, then rebuild and create a version."""
        with self._lock:
            conn = self._catalog_conn()
            try:
                source = conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
                if source is None:
                    raise ValueError(f"来源不存在：#{source_id}")
                if source["status"] != "active":
                    raise ValueError(f"来源 #{source_id} 已被移除，不能抽取知识")
                now = _now()
                stats = {"created": 0, "updated": 0, "unchanged": 0}
                for it in items:
                    title = str(it.get("title", "")).strip()
                    if not title:
                        continue
                    logical = "knowledge:" + hashlib.sha1(_norm_title(title).encode("utf-8")).hexdigest()[:16]
                    fields = {
                        "source_id": source_id, "title": title, "kind": it.get("kind", "concept"),
                        "statement": it.get("statement", ""), "roles": json.dumps(sorted(it.get("roles") or []), ensure_ascii=False),
                        "tags": json.dumps(sorted(it.get("tags") or []), ensure_ascii=False),
                        "confidence": float(it.get("confidence", 0.7)),
                        "evidence": json.dumps(it.get("evidence") or [], ensure_ascii=False),
                    }
                    existing = conn.execute("SELECT * FROM knowledge_items WHERE logical_key = ?", (logical,)).fetchone()
                    if existing is None:
                        conn.execute(
                            """INSERT INTO knowledge_items(source_id, logical_key, title, kind, statement, roles, tags, confidence, evidence, version, status, extraction_prompt_version, model, created_at, updated_at)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'active', ?, ?, ?, ?)""",
                            (source_id, logical, title, fields["kind"], fields["statement"], fields["roles"], fields["tags"], fields["confidence"], fields["evidence"], prompt_version, model, now, now),
                        )
                        stats["created"] += 1
                    else:
                        # Compare content fields only; provenance/prompt metadata alone should not bump a card.
                        content_keys = ["source_id", "title", "kind", "statement", "roles", "tags", "confidence", "evidence"]
                        changed = any(str(existing[k]) != str(fields[k]) for k in content_keys)
                        if not changed:
                            stats["unchanged"] += 1
                        else:
                            conn.execute(
                                """UPDATE knowledge_items SET source_id=?, title=?, kind=?, statement=?, roles=?, tags=?, confidence=?, evidence=?,
                                   version = version + 1, status='active', extraction_prompt_version=?, model=?, updated_at=? WHERE id=?""",
                                (source_id, title, fields["kind"], fields["statement"], fields["roles"], fields["tags"], fields["confidence"], fields["evidence"], prompt_version, model, now, existing["id"]),
                            )
                            stats["updated"] += 1
                conn.commit()
            finally:
                conn.close()
            if stats["created"] + stats["updated"] > 0:
                self._rebuild_index()
                version = self._create_version(
                    "extract", f"知识抽取：{source['title']}",
                    f"来源 #{source_id}：新增 {stats['created']}、更新 {stats['updated']}、未变 {stats['unchanged']} 条知识卡片。",
                )
                return {"ok": True, "stats": stats, "version": version, "message": f"知识抽取完成：新增 {stats['created']}、更新 {stats['updated']}、未变 {stats['unchanged']}，已创建版本 v{version['id']}。"}
            return {"ok": True, "stats": stats, "version": None, "message": "知识抽取完成，没有新增或变化的卡片；未创建新版本。"}

    # ------------------------------------------------------------------- queries
    def _collection_exists(self) -> bool:
        try:
            cols = self._get_client().get_collections().collections
            return any(c.name == config.COLLECTION for c in cols)
        except Exception:
            return False

    def _rebuild_index(self):
        """Rebuild Qdrant from active sources + active knowledge cards (safe, deterministic)."""
        with self._lock:
            from llama_index.core import Document, StorageContext, VectorStoreIndex
            from llama_index.core.node_parser import SentenceSplitter
            from llama_index.vector_stores.qdrant import QdrantVectorStore

            conn = self._catalog_conn()
            try:
                sources = conn.execute("SELECT * FROM sources WHERE status = 'active' ORDER BY id").fetchall()
                items = conn.execute(
                    """SELECT k.*, s.filename AS source_filename FROM knowledge_items k
                       JOIN sources s ON s.id = k.source_id
                       WHERE k.status = 'active' AND s.status = 'active' ORDER BY k.id"""
                ).fetchall()
                splitter = SentenceSplitter(chunk_size=config.CHUNK_SIZE, chunk_overlap=config.CHUNK_OVERLAP)
                docs = []
                counts = {}
                for s in sources:
                    p = Path(s["storage_path"] or "")
                    if not p.exists():
                        raise FileNotFoundError(f"来源 #{s['id']} 的原文快照文件不存在：{p}")
                    text = p.read_text(encoding="utf-8")
                    doc = Document(text=text, metadata={"entry_type": "chunk", "source_id": s["id"], "title": s["title"], "filename": s["filename"], "kind": s["kind"], "sha256": s["sha256"]})
                    counts[s["id"]] = len(splitter.get_nodes_from_documents([doc]))
                    docs.append(doc)
                for it in items:
                    text = f"{it['title']}\n{it['statement']}"
                    docs.append(Document(text=text, metadata={"entry_type": "knowledge", "knowledge_id": it["id"], "source_id": it["source_id"], "title": it["title"], "filename": it["source_filename"], "kind": it["kind"]}))
                # Qdrant local-mode does not reliably support delete_collection in all
                # versions; close the embedded client and recreate the whole local
                # vector directory so no stale points can survive a rollback/removal.
                self._reset_qdrant_storage()
                client = self._get_client()
                if docs:
                    vs = QdrantVectorStore(client=client, collection_name=config.COLLECTION)
                    storage_context = StorageContext.from_defaults(vector_store=vs)
                    self._index = VectorStoreIndex.from_documents(
                        docs, storage_context=storage_context, embed_model=self._get_embed(),
                        transformations=[splitter], show_progress=False,
                    )
                for sid, n in counts.items():
                    conn.execute("UPDATE sources SET chunks = ? WHERE id = ?", (n, sid))
                conn.commit()
            finally:
                conn.close()

    def _reset_qdrant_storage(self):
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
        self._index = None
        if config.QDRANT_PATH.exists():
            shutil.rmtree(config.QDRANT_PATH)
        config.QDRANT_PATH.mkdir(parents=True, exist_ok=True)

    def retrieve(self, query: str, top_k: int | None = None) -> list[dict]:
        query = (query or "").strip()
        if not query:
            return []
        top_k = max(1, min(int(top_k or config.TOP_K), 20))
        with self._lock:
            if not self._collection_exists():
                return []
            index = self._get_index()
            nodes = index.as_retriever(similarity_top_k=top_k).retrieve(query)
            out = []
            for i, n in enumerate(nodes, start=1):
                meta = dict(n.node.metadata or {})
                try:
                    score = round(float(n.score), 4) if n.score is not None else None
                except Exception:
                    score = None
                out.append({
                    "ref": i, "text": n.node.get_content(), "score": score,
                    "title": meta.get("title", ""), "filename": meta.get("filename", ""),
                    "kind": meta.get("kind", ""), "source_id": meta.get("source_id"),
                    "entry_type": meta.get("entry_type", "chunk"),
                    "knowledge_id": meta.get("knowledge_id"),
                    "node_id": getattr(n.node, "node_id", ""),
                })
            return out

    def stats(self) -> dict:
        with self._lock:
            points = 0
            if self._collection_exists():
                try:
                    points = int(self._get_client().count(collection_name=config.COLLECTION).count)
                except Exception:
                    points = 0
            conn = self._catalog_conn()
            try:
                s = self._snapshot_stats(conn)
                current = self._current_version_id(conn)
                versions_count = conn.execute("SELECT COUNT(*) FROM versions").fetchone()[0]
            finally:
                conn.close()
            return {
                "sources": s["sources"], "sources_total": s["sources"] + s["removed_sources"], "removed_sources": s["removed_sources"],
                "chunks": s["chunks"], "knowledge_items": s["knowledge_items"], "qdrant_points": points,
                "current_version_id": current, "versions_count": versions_count,
                "embedding_model": config.EMBED_MODEL, "embedding_loaded": self.embedding_loaded(),
                "qdrant_mode": "embedded-local", "qdrant_path": str(config.QDRANT_PATH),
                "collection": config.COLLECTION, "data_dir": str(config.DATA_DIR),
                "llm_configured": config.llm_configured(),
            }

    def close(self):
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
            self._index = None
