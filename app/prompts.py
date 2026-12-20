# -*- coding: utf-8 -*-
"""Versioned prompts stored locally in data/prompts.sqlite3."""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timezone

from . import config
from .prompt_defaults import DEFAULT_PROMPTS


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class PromptStore:
    def __init__(self):
        config.ensure_dirs()
        self._lock = threading.RLock()
        self._init_db()

    def _conn(self):
        conn = sqlite3.connect(str(config.PROMPTS_DB), timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._lock:
            conn = self._conn()
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS prompts (slug TEXT PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', active_version INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)"
                )
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS prompt_versions (
                        slug TEXT NOT NULL, version INTEGER NOT NULL, template TEXT NOT NULL,
                        output_schema TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
                        temperature REAL NOT NULL DEFAULT 0.1, note TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL, PRIMARY KEY (slug, version)
                    )"""
                )
                now = _now()
                for d in DEFAULT_PROMPTS:
                    exists = conn.execute("SELECT 1 FROM prompts WHERE slug = ?", (d["slug"],)).fetchone()
                    if exists:
                        continue
                    conn.execute(
                        "INSERT INTO prompts(slug, title, description, active_version, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?)",
                        (d["slug"], d["title"], d["description"], now, now),
                    )
                    conn.execute(
                        "INSERT INTO prompt_versions(slug, version, template, output_schema, model, temperature, note, created_at) VALUES (?, 1, ?, ?, ?, ?, ?, ?)",
                        (d["slug"], d["template"], d["output_schema"], d["model"], d["temperature"], d["note"], now),
                    )
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _version_public(row: sqlite3.Row, active: int) -> dict:
        return {
            "version": row["version"], "template": row["template"], "output_schema": row["output_schema"],
            "model": row["model"], "temperature": row["temperature"], "note": row["note"],
            "created_at": row["created_at"], "active": row["version"] == active,
        }

    def list_prompts(self) -> list[dict]:
        conn = self._conn()
        try:
            rows = conn.execute("SELECT * FROM prompts ORDER BY rowid").fetchall()
            out = []
            for p in rows:
                cnt = conn.execute("SELECT COUNT(*) FROM prompt_versions WHERE slug = ?", (p["slug"],)).fetchone()[0]
                out.append({"slug": p["slug"], "title": p["title"], "description": p["description"], "active_version": p["active_version"], "version_count": cnt, "updated_at": p["updated_at"]})
            return out
        finally:
            conn.close()

    def get_prompt(self, slug: str) -> dict:
        conn = self._conn()
        try:
            p = conn.execute("SELECT * FROM prompts WHERE slug = ?", (slug,)).fetchone()
            if p is None:
                raise ValueError(f"Prompt 不存在：{slug}")
            rows = conn.execute("SELECT * FROM prompt_versions WHERE slug = ? ORDER BY version DESC", (slug,)).fetchall()
            versions = [self._version_public(r, p["active_version"]) for r in rows]
            active = next((v for v in versions if v["active"]), versions[0] if versions else None)
            return {"slug": slug, "title": p["title"], "description": p["description"], "active_version": active, "versions": versions}
        finally:
            conn.close()

    def active_version(self, slug: str) -> dict:
        p = self.get_prompt(slug)
        if p["active_version"] is None:
            raise ValueError(f"Prompt 没有可用版本：{slug}")
        return p["active_version"]

    def save_version(self, slug: str, template: str, output_schema: str | None = None, model: str = "", temperature: float = 0.1, note: str = "") -> dict:
        template = (template or "").strip()
        if not template:
            raise ValueError("Prompt 模板不能为空")
        try:
            temperature = float(temperature)
        except (TypeError, ValueError):
            temperature = 0.1
        temperature = max(0.0, min(2.0, temperature))
        with self._lock:
            conn = self._conn()
            try:
                p = conn.execute("SELECT * FROM prompts WHERE slug = ?", (slug,)).fetchone()
                if p is None:
                    raise ValueError(f"Prompt 不存在：{slug}")
                version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM prompt_versions WHERE slug = ?", (slug,)).fetchone()[0]
                conn.execute(
                    "INSERT INTO prompt_versions(slug, version, template, output_schema, model, temperature, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (slug, version, template, output_schema or "", (model or "").strip(), temperature, (note or "控制台编辑").strip(), _now()),
                )
                conn.execute("UPDATE prompts SET active_version = ?, updated_at = ? WHERE slug = ?", (version, _now(), slug))
                conn.commit()
            finally:
                conn.close()
        return self.get_prompt(slug)

    def activate_version(self, slug: str, version: int) -> dict:
        with self._lock:
            conn = self._conn()
            try:
                row = conn.execute("SELECT 1 FROM prompt_versions WHERE slug = ? AND version = ?", (slug, int(version))).fetchone()
                if row is None:
                    raise ValueError(f"Prompt 版本不存在：{slug} v{version}")
                conn.execute("UPDATE prompts SET active_version = ?, updated_at = ? WHERE slug = ?", (int(version), _now(), slug))
                conn.commit()
            finally:
                conn.close()
        return self.get_prompt(slug)

    @staticmethod
    def _render(template: str, values: dict[str, str]) -> str:
        text = template or ""
        for k, v in values.items():
            text = text.replace("{{" + k + "}}", v or "")
        return text

    def render(self, slug: str, values: dict[str, str]) -> tuple[str, dict]:
        pv = self.active_version(slug)
        return self._render(pv["template"], values), pv
