# -*- coding: utf-8 -*-
"""Agentic RAG for Loreforge.

A LangGraph tool-calling loop over the local knowledge base:

    START -> agent -> (search_docs | get_kb_state) -> tools -> agent
                  -> propose_knowledge -> approval (interrupt) -> agent
                  -> no tool calls -> END

The approval node demonstrates human-in-the-loop knowledge writes: an LLM may
*propose* a knowledge card with a verbatim evidence quote, but the node pauses
via ``interrupt()`` and only calls ``store.publish_knowledge_items()`` after a
human resumes with ``Command(resume={"approved": True, ...})``.  Like the
reference demo, any side effect happens only after the interrupt so that node
replay on resume cannot write twice.

The manager is separate from the deterministic ``AssistantGraph`` used by the
standard RAG path, so existing behavior and tests remain unchanged.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt

from . import config
from .prompts import PromptStore
from .store import LocalKnowledgeStore

ALLOWED_KINDS = ["concept", "rule", "process", "architecture", "troubleshooting", "faq", "glossary", "config", "code", "decision", "constraint", "term", "other"]
ALLOWED_ROLES = ["pm", "dev", "qa", "ba", "se", "ops", "all"]
SAFE_TOOLS = {"search_docs", "get_kb_state"}

AGENT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "search_docs",
            "description": "在本地项目知识库中检索证据。可以多次调用，用不同关键词检索。返回结果带 ref 编号；回答时用 [ref] 引用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "检索问题或关键词"},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 10, "description": "返回证据数量，默认 5"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_kb_state",
            "description": "查看当前本地知识库状态：来源数、chunks、知识卡片数、当前版本。适合回答“知识库里有什么 / 当前版本”等元问题。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_knowledge",
            "description": (
                "提议向本地知识库写入一条新的知识卡片。该操作不会立即生效：图会暂停等待人工批准，"
                "只有人工批准后才写入并创建新版本。调用前必须先 search_docs 找到 source_id 和原文证据；"
                "evidence_quote 必须是来源原文中的逐字片段。一次只提议一条。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "具体、稳定、可读的知识卡片标题"},
                    "statement": {"type": "string", "description": "完整自洽的知识说明"},
                    "kind": {"type": "string", "enum": ALLOWED_KINDS},
                    "source_id": {"type": "integer", "description": "search_docs 返回证据里的 source_id"},
                    "evidence_quote": {"type": "string", "description": "来自该来源原文的逐字短引用"},
                    "roles": {"type": "array", "items": {"type": "string", "enum": ALLOWED_ROLES}},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                },
                "required": ["title", "statement", "kind", "source_id", "evidence_quote"],
            },
        },
    },
]


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    evidence: list[dict]
    trace: list[dict]


def _collapse(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _plain_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text", "")))
        return "\n".join(parts)
    return str(content or "")


def _last_ai_text(messages: list[AnyMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            text = _plain_content(message.content).strip()
            if text:
                return text
    return ""


def _role_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [x.strip() for x in re.split(r"[,，、\s]+", value) if x.strip()]
    if not isinstance(value, list):
        value = []
    out: list[str] = []
    for item in value:
        s = str(item).strip().lower()
        if s in ALLOWED_ROLES and s not in out:
            out.append(s)
    return out or ["all"]


def _tag_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [x.strip() for x in re.split(r"[,，、]+", value) if x.strip()]
    if not isinstance(value, list):
        value = []
    out: list[str] = []
    for item in value:
        s = str(item).strip()[:40]
        if s and s not in out:
            out.append(s)
    return out[:10]


class AgenticRAG:
    def __init__(self, store: LocalKnowledgeStore, prompts: PromptStore):
        self.store = store
        self.prompts = prompts
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ model
    def _build_model(self, model: Any | None = None) -> Any:
        if model is not None:
            return model
        if not config.llm_configured():
            raise ValueError("Agentic 模式需要配置本地 LLM（REUSE_LLM_BASE_URL）。请先在 .env 配置并重启。")
        from langchain_openai import ChatOpenAI
        pv = self.prompts.active_version("agent_system")
        llm = ChatOpenAI(
            model=(pv.get("model") or config.LLM_MODEL),
            base_url=config.LLM_BASE_URL,
            api_key=config.LLM_API_KEY or "sk-local",
            temperature=float(pv.get("temperature", 0.0)),
            timeout=config.LLM_TIMEOUT,
            max_retries=0,
        )
        return llm.bind_tools(AGENT_TOOLS)

    def _kb_summary(self) -> str:
        s = self.store.stats()
        return f"本地来源 {s['sources']} 条、chunks {s['chunks']} 个、知识卡片 {s['knowledge_items']} 张、当前知识库版本 v{s['current_version_id']}（已移除来源 {s['removed_sources']} 条）。"

    def _model_name(self) -> str:
        pv = self.prompts.active_version("agent_system")
        return (pv.get("model") or config.LLM_MODEL or "").strip()

    # ------------------------------------------------------------------ nodes
    def _agent_node(self, state: AgentState, model: Any) -> dict[str, Any]:
        try:
            pv = self.prompts.active_version("agent_system")
            system = self.prompts._render(pv["template"], {"kb_summary": self._kb_summary()})
            response = model.invoke([SystemMessage(content=system), *list(state.get("messages") or [])])
        except Exception as exc:
            # Let the graph finish? No: bubble up so the API can report the failure.
            raise RuntimeError(f"Agentic 模型调用失败：{exc}") from exc
        return {"messages": [response]}

    def _safe_tool_result(self, call: dict[str, Any], payload: dict[str, Any]) -> ToolMessage:
        return ToolMessage(
            content=json.dumps(payload, ensure_ascii=False),
            name=str(call.get("name") or "tool"),
            tool_call_id=str(call.get("id") or ""),
        )

    def _run_search(self, call: dict[str, Any], args: dict[str, Any], evidence: list[dict], trace: list[dict]) -> dict[str, Any]:
        query = str(args.get("query") or "").strip()
        if not query:
            return {"ok": False, "error": "query 不能为空"}
        try:
            top_k = int(args.get("top_k") or config.TOP_K)
        except (TypeError, ValueError):
            top_k = config.TOP_K
        top_k = max(1, min(top_k, 10))
        try:
            hits = self.store.retrieve(query, top_k=top_k)
        except Exception as exc:
            return {"ok": False, "error": f"检索失败：{exc}"}
        results: list[dict[str, Any]] = []
        for hit in hits:
            key = str(hit.get("node_id") or hit.get("text") or "")
            existing = next((e for e in evidence if e.get("_key") == key), None)
            if existing is None:
                ref = len(evidence) + 1
                item = {"ref": ref, "_key": key, **{k: v for k, v in hit.items() if k != "ref"}}
                evidence.append(item)
            else:
                ref = existing["ref"]
            results.append({
                "ref": ref, "title": hit.get("title", ""), "filename": hit.get("filename", ""),
                "kind": hit.get("kind", ""), "entry_type": hit.get("entry_type", "chunk"),
                "score": hit.get("score"), "source_id": hit.get("source_id"),
                "text": hit.get("text", ""),
            })
        trace.append({"type": "tool", "name": "search_docs", "summary": f"检索「{query[:60]}」→ {len(results)} 条证据"})
        return {"ok": True, "query": query, "count": len(results), "results": results}

    def _tools_node(self, state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        calls = list(getattr(last, "tool_calls", None) or [])
        evidence = list(state.get("evidence") or [])
        trace = list(state.get("trace") or [])
        out: list[ToolMessage] = []
        for call in calls:
            name = str(call.get("name") or "")
            args = call.get("args") or {}
            if name == "search_docs":
                payload = self._run_search(call, args, evidence, trace)
            elif name == "get_kb_state":
                s = self.store.stats()
                payload = {
                    "ok": True, "sources": s["sources"], "removed_sources": s["removed_sources"],
                    "chunks": s["chunks"], "knowledge_items": s["knowledge_items"],
                    "current_version_id": s["current_version_id"], "versions_count": s["versions_count"],
                    "embedding_model": s["embedding_model"], "collection": s["collection"],
                }
                trace.append({"type": "tool", "name": "get_kb_state", "summary": "查看当前知识库状态"})
            else:
                payload = {"ok": False, "error": f"未知工具：{name}"}
            out.append(self._safe_tool_result(call, payload))
        return {"messages": out, "evidence": evidence, "trace": trace}

    def _validate_proposal(self, args: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
        """Read-only validation; called before interrupt() and again after resume."""
        title = str(args.get("title") or "").strip()[:200]
        statement = str(args.get("statement") or "").strip()[:5000]
        kind = str(args.get("kind") or "concept").strip().lower()
        if not title:
            return None, "title 不能为空"
        if not statement:
            return None, "statement 不能为空"
        try:
            source_id = int(args.get("source_id"))
        except (TypeError, ValueError):
            return None, "source_id 必须是整数"
        quote = str(args.get("evidence_quote") or "").strip()[:800]
        if not quote:
            return None, "evidence_quote 不能为空；请先 search_docs 并引用原文"
        try:
            source = self.store.get_source(source_id)
        except ValueError as exc:
            return None, str(exc)
        if source.get("status") != "active":
            return None, f"来源 #{source_id} 已被移除，不能写入知识卡片"
        if _collapse(quote) not in _collapse(source.get("raw_text", "")):
            return None, "evidence_quote 未在来源原文中逐字命中，请从 search_docs 返回的 text 中复制一段原文"
        try:
            confidence = float(args.get("confidence", 0.75))
        except (TypeError, ValueError):
            confidence = 0.75
        confidence = max(0.0, min(1.0, round(confidence, 4)))
        proposal = {
            "source_id": source_id, "source_title": source.get("title", ""), "source_filename": source.get("filename", ""),
            "title": title, "kind": kind if kind in ALLOWED_KINDS else "other", "statement": statement,
            "roles": _role_list(args.get("roles")), "tags": _tag_list(args.get("tags")),
            "confidence": confidence,
            "evidence": [{"quote": quote, "location": "Agent 对话审批"}],
        }
        return proposal, None

    def _approval_node(self, state: AgentState) -> dict[str, Any]:
        last = state["messages"][-1]
        calls = list(getattr(last, "tool_calls", None) or [])
        propose_calls = [c for c in calls if c.get("name") == "propose_knowledge"]
        trace = list(state.get("trace") or [])
        if not propose_calls:
            messages = [self._safe_tool_result(c, {"ok": False, "error": "该工具不经过审批节点"}) for c in calls]
            return {"messages": messages, "trace": trace}
        call = propose_calls[0]
        args = call.get("args") or {}
        proposal, error = self._validate_proposal(args)
        extra_messages = [
            self._safe_tool_result(c, {"ok": False, "error": "一次只能提议一条知识卡片；请单独调用 propose_knowledge。"})
            for c in calls if c is not call
        ]
        if error or proposal is None:
            trace.append({"type": "tool", "name": "propose_knowledge", "summary": "提议未通过校验：" + (error or "参数错误")[:80]})
            return {
                "messages": [self._safe_tool_result(call, {"ok": False, "status": "invalid", "error": error or "参数错误"})] + extra_messages,
                "trace": trace,
            }

        # Read-only work is done. Everything below happens after a human decision.
        decision = interrupt({
            "type": "knowledge_write",
            "proposal": proposal,
            "reason": "Agent 根据原文提议新增或更新一条知识卡片。批准后才会写入本地知识库并生成新版本；拒绝不会修改知识库。",
        })
        if isinstance(decision, dict):
            approved = bool(decision.get("approved"))
            comment = str(decision.get("comment") or "").strip()[:300]
        else:
            approved = bool(decision)
            comment = ""

        if not approved:
            trace.append({"type": "approval", "name": "propose_knowledge", "decision": "rejected", "summary": f"人工拒绝写入《{proposal['title']}》" + (f"：{comment[:60]}" if comment else "")})
            return {
                "messages": [self._safe_tool_result(call, {"ok": True, "status": "rejected", "message": "人工审批拒绝写入该知识卡片", "comment": comment, "title": proposal["title"]})] + extra_messages,
                "trace": trace,
            }

        item = {
            "title": proposal["title"], "kind": proposal["kind"], "statement": proposal["statement"],
            "roles": proposal["roles"], "tags": proposal["tags"], "confidence": proposal["confidence"],
            "evidence": proposal["evidence"],
        }
        try:
            out = self.store.publish_knowledge_items(proposal["source_id"], [item], prompt_version=0, model=self._model_name())
        except Exception as exc:
            trace.append({"type": "approval", "name": "propose_knowledge", "decision": "approved", "summary": f"人工批准但写入失败：{exc}"})
            return {
                "messages": [self._safe_tool_result(call, {"ok": False, "status": "error", "message": f"写入知识库失败：{exc}", "title": proposal["title"]})] + extra_messages,
                "trace": trace,
            }
        version = out.get("version") or {}
        trace.append({
            "type": "approval", "name": "propose_knowledge", "decision": "approved",
            "summary": f"人工批准写入《{proposal['title']}》" + (f" → 版本 v{version.get('id')}" if version.get("id") else ""),
            "version_id": version.get("id"), "comment": comment,
        })
        return {
            "messages": [self._safe_tool_result(call, {
                "ok": True, "status": "approved", "message": out.get("message") or "人工审批通过，已写入知识卡片",
                "title": proposal["title"], "version_id": version.get("id"), "version": version, "comment": comment,
            })] + extra_messages,
            "trace": trace,
        }

    @staticmethod
    def _route_after_agent(state: AgentState) -> str:
        last = state["messages"][-1]
        if not isinstance(last, AIMessage) or not last.tool_calls:
            return END
        names = [str(c.get("name") or "") for c in last.tool_calls]
        if "propose_knowledge" in names:
            return "approval"
        if all(name in SAFE_TOOLS for name in names):
            return "tools"
        return "approval"

    def _build_graph(self, checkpointer, model: Any):
        builder = StateGraph(AgentState)
        builder.add_node("agent", lambda state: self._agent_node(state, model))
        builder.add_node("tools", self._tools_node)
        builder.add_node("approval", self._approval_node)
        builder.add_edge(START, "agent")
        builder.add_conditional_edges("agent", self._route_after_agent, {
            "tools": "tools", "approval": "approval", END: END,
        })
        builder.add_edge("tools", "agent")
        builder.add_edge("approval", "agent")
        return builder.compile(checkpointer=checkpointer)

    # ---------------------------------------------------------------- public
    def _response(self, graph, thread_id: str) -> dict[str, Any]:
        state = graph.get_state({"configurable": {"thread_id": thread_id}})
        values = state.values or {}
        messages = list(values.get("messages") or [])
        interrupts = list(state.interrupts or ())
        interrupt_payload = None
        if interrupts:
            item = interrupts[0]
            value = item.value if isinstance(item.value, dict) else {"value": item.value}
            interrupt_payload = {"id": getattr(item, "id", None), "value": value}
        evidence = [{k: v for k, v in e.items() if not str(k).startswith("_")} for e in (values.get("evidence") or [])]
        trace = list(values.get("trace") or [])
        last_human = next((_plain_content(m.content) for m in reversed(messages) if isinstance(m, HumanMessage)), "")
        return {
            "thread_id": thread_id,
            "question": last_human,
            "status": "interrupted" if interrupt_payload else "completed",
            "mode": "agentic",
            "route": "agentic",
            "route_label": "Agentic RAG · 多步检索",
            "answer": "" if interrupt_payload else _last_ai_text(messages),
            "citations": [] if interrupt_payload else evidence,
            "evidence": evidence,
            "trace": trace,
            "interrupt": interrupt_payload,
            "llm_used": True,
            "turns": sum(1 for m in messages if isinstance(m, HumanMessage)),
            "top_k": config.TOP_K,
        }

    def ask(self, question: str, thread_id: str | None = None, model: Any | None = None) -> dict[str, Any]:
        question = (question or "").strip()
        if not question:
            raise ValueError("question 不能为空")
        thread_id = (thread_id or "").strip() or ("agentic-" + uuid.uuid4().hex)
        built_model = self._build_model(model)
        config.ensure_dirs()
        with self._lock:
            with SqliteSaver.from_conn_string(str(config.CHECKPOINT_DB)) as checkpointer:
                graph = self._build_graph(checkpointer, built_model)
                try:
                    graph.invoke(
                        {"messages": [HumanMessage(content=question)], "evidence": [], "trace": []},
                        {"configurable": {"thread_id": thread_id}, "recursion_limit": 14},
                    )
                except Exception as exc:
                    if "recursion" in str(exc).lower() or exc.__class__.__name__ == "GraphRecursionError":
                        raise ValueError("Agentic 检索超过最大步数（已限制为 14 个图步骤），已停止；可以缩小问题范围后重试。") from exc
                    raise
                return self._response(graph, thread_id)

    def resume(self, thread_id: str, approved: bool, comment: str = "", model: Any | None = None) -> dict[str, Any]:
        thread_id = (thread_id or "").strip()
        if not thread_id:
            raise ValueError("thread_id 不能为空")
        built_model = self._build_model(model)
        comment = (comment or "").strip()[:300]
        with self._lock:
            with SqliteSaver.from_conn_string(str(config.CHECKPOINT_DB)) as checkpointer:
                graph = self._build_graph(checkpointer, built_model)
                state = graph.get_state({"configurable": {"thread_id": thread_id}})
                if state is None or not state.interrupts:
                    raise ValueError("当前会话没有待确认操作（可能已经处理或已过期）。")
                graph.invoke(
                    Command(resume={"approved": bool(approved), "comment": comment}),
                    {"configurable": {"thread_id": thread_id}, "recursion_limit": 14},
                )
                return self._response(graph, thread_id)
