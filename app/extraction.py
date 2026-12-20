# -*- coding: utf-8 -*-
"""LLM knowledge extraction driven by the active versioned `knowledge_extract` prompt."""
from __future__ import annotations

import json
import re
from typing import Any, Callable


ALLOWED_KINDS = {"concept", "rule", "process", "architecture", "troubleshooting", "faq", "glossary", "config", "code", "decision", "constraint", "term", "other"}
ALLOWED_ROLES = ["pm", "dev", "qa", "ba", "se", "ops", "all"]


def _string_list(value, allowed: list[str] | None = None) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [x.strip() for x in re.split(r"[,，、\s]+", value) if x.strip()]
    if not isinstance(value, list):
        value = [value]
    out = []
    for x in value:
        s = str(x).strip()
        if not s:
            continue
        if allowed is not None and s.lower() not in allowed:
            continue
        if s not in out:
            out.append(s)
    return out


def _evidence(raw) -> list[dict]:
    if isinstance(raw, str):
        raw = [{"quote": raw, "location": ""}]
    elif isinstance(raw, dict):
        raw = [raw]
    elif not isinstance(raw, list):
        raw = []
    out = []
    for e in raw:
        if isinstance(e, str):
            q, loc = e.strip(), ""
        elif isinstance(e, dict):
            q, loc = str(e.get("quote", "") or "").strip(), str(e.get("location", "") or "").strip()
        else:
            continue
        if q:
            out.append({"quote": q, "location": loc})
    return out


def _collapse(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def parse_json_loose(text: str):
    if not isinstance(text, str):
        raise ValueError("LLM 返回内容不是字符串")
    s = text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[A-Za-z0-9_-]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s).strip()
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        start, end = s.find("{"), s.rfind("}")
        if start >= 0 and end > start:
            return json.loads(s[start:end + 1])
        raise ValueError("未能从 LLM 输出中解析出 JSON 对象")


def validate_extract_result(raw: Any, source_text: str = "") -> tuple[list[dict], list[str]]:
    """Validate the LLM JSON into normalized knowledge cards; raise ValueError on hard errors."""
    warnings: list[str] = []
    if isinstance(raw, list):
        raw_items = raw
    elif isinstance(raw, dict):
        raw_items = raw.get("items")
        if raw_items is None:
            raw_items = raw.get("knowledge")
        if raw_items is None:
            raw_items = []
        warnings.extend(_string_list(raw.get("warnings")))
    else:
        raise ValueError("抽取结果必须是 JSON 对象或数组")
    if not isinstance(raw_items, list):
        raise ValueError("抽取结果的 items 必须是数组")
    errors: list[str] = []
    normalized: list[dict] = []
    src_norm = _collapse(source_text)
    unverified = 0
    for i, it in enumerate(raw_items):
        where = f"items[{i}]"
        if not isinstance(it, dict):
            errors.append(where + " 必须是对象")
            continue
        title = str(it.get("title", "") or "").strip()
        statement = str(it.get("statement", it.get("content", it.get("text", ""))) or "").strip()
        ev = _evidence(it.get("evidence"))
        if not title:
            errors.append(where + " 缺少 title")
        if not statement:
            errors.append(where + " 缺少 statement")
        if not ev:
            errors.append(where + " 缺少 evidence.quote")
        kind = str(it.get("kind", "other") or "other").strip().lower()
        if kind not in ALLOWED_KINDS:
            kind = "other"
        roles = _string_list(it.get("roles"), ALLOWED_ROLES) or ["all"]
        tags = _string_list(it.get("tags"))
        try:
            confidence = float(it.get("confidence", 0.7))
        except (TypeError, ValueError):
            confidence = 0.7
        if confidence != confidence:
            confidence = 0.7
        confidence = max(0.0, min(1.0, round(confidence, 4)))
        if ev and src_norm:
            for e in ev:
                if _collapse(e.get("quote", "")) not in src_norm:
                    unverified += 1
        if title and statement and ev:
            normalized.append({"title": title, "kind": kind, "statement": statement, "roles": roles, "tags": tags, "confidence": confidence, "evidence": ev})
    if errors:
        raise ValueError("知识抽取结果校验失败：" + "；".join(errors[:6]))
    if unverified:
        warnings.append(f"有 {unverified} 条 evidence.quote 未能在原文中逐字命中（已保留，建议人工抽查或改进 Prompt）。")
    return normalized, warnings


CallLLM = Callable[[str, dict], str]


class KnowledgeExtractor:
    def __init__(self, store, prompts):
        self.store = store
        self.prompts = prompts

    def _call_llm(self, prompt: str, pv: dict) -> tuple[str, str]:
        from . import config
        if not config.llm_configured():
            raise ValueError("未配置本地 LLM（REUSE_LLM_BASE_URL）。知识抽取需要先接一个内网 OpenAI 兼容端点；Prompt 配置仍可在控制台修改。")
        from langchain_core.messages import HumanMessage
        from langchain_openai import ChatOpenAI
        model = (pv.get("model") or config.LLM_MODEL or "").strip()
        llm = ChatOpenAI(
            model=model, base_url=config.LLM_BASE_URL,
            # The local DSH gateway does not require auth; ChatOpenAI still wants a non-empty value.
            api_key=config.LLM_API_KEY or "sk-local",
            temperature=float(pv.get("temperature", 0.1)), timeout=config.LLM_TIMEOUT, max_retries=0,
        )
        resp = llm.invoke([HumanMessage(content=prompt)])
        content = getattr(resp, "content", resp)
        if isinstance(content, list):
            content = "".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content)
        return str(content), model

    def extract(self, source_id: int, llm_call: CallLLM | None = None) -> dict:
        source = self.store.get_source(source_id)
        if source.get("status") != "active":
            raise ValueError(f"来源 #{source_id} 已被移除，不能抽取知识")
        pv = self.prompts.active_version("knowledge_extract")
        prompt = self.prompts._render(
            pv["template"],
            {
                "source_title": source["title"], "source_kind": source["kind"],
                "source_text": source["raw_text"], "output_schema": pv.get("output_schema", ""),
            },
        )
        if llm_call is None:
            content, model = self._call_llm(prompt, pv)
        else:
            content = llm_call(prompt, pv)
            model = (pv.get("model") or "injected-test-llm")
        raw = parse_json_loose(content)
        items, warnings = validate_extract_result(raw, source["raw_text"])
        out = self.store.publish_knowledge_items(source_id, items, prompt_version=pv["version"], model=model)
        out["warnings"] = warnings
        out["prompt_version"] = pv["version"]
        out["model"] = model
        out["items_extracted"] = len(items)
        if not out.get("message"):
            out["message"] = "知识抽取完成。"
        return out
