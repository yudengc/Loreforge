# -*- coding: utf-8 -*-
"""Runtime orchestration with LangGraph.

The graph is deliberately small but real:
START -> router -> (retrieve -> answer) | direct | live_system -> END

- router: route to knowledge retrieval / direct reply / live source-system path;
- retrieve: LlamaIndex retriever over Qdrant-local (using local BGE embedding);
- answer: optional local OpenAI-compatible LLM, otherwise an evidence-only fallback;
- checkpointer: langgraph-checkpoint-sqlite keeps per-thread conversation history.
"""
from __future__ import annotations

import re
import sqlite3
import threading
import uuid
from typing import Any, TypedDict

from . import config
from .prompts import PromptStore
from .store import LocalKnowledgeStore


class AskState(TypedDict, total=False):
    question: str
    top_k: int | None
    history: list[dict]
    route: str
    route_reason: str
    contexts: list[dict]
    answer: str
    citations: list[dict]
    llm_used: bool


GREETING_RE = re.compile(r"^\s*(你好|您好|hi|hello|嗨|在吗|谢谢|你是谁|你能做什么|help)[!！。.?？\s]*$", re.I)
LIVE_MARKERS = [
    "工单状态", "当前进度", "最新进度", "最新状态", "审批到哪", "审批进度", "审批状态",
    "谁负责", "负责人是谁", "今天工单", "实时数据", "实时状态", "CI结果", "CI 结果",
    "构建结果", "当前负责人", "现在谁", "现在上线了吗", "发布到哪一步",
]
KNOWLEDGE_MARKERS = [
    "如何", "为什么", "规范", "流程", "规则", "是什么", "注意", "方案", "步骤", "方法", "清单", "说明",
    "怎么处理", "怎么做", "怎么排查", "怎么配置", "怎么解决", "怎么用", "怎么生成", "怎么写", "怎么改",
]


def _append_turn(history: list[dict] | None, question: str, answer: str) -> list[dict]:
    h = list(history or [])
    h.append({"role": "user", "content": question})
    h.append({"role": "assistant", "content": answer})
    return h[-12:]


class AssistantGraph:
    def __init__(self, store: LocalKnowledgeStore, prompts: PromptStore | None = None):
        self.store = store
        self.prompts = prompts or PromptStore()
        self._lock = threading.Lock()

    # ------------------------------------------------------------- routing
    def _classify(self, question: str) -> tuple[str, str]:
        q = (question or "").strip()
        ql = q.lower()
        if not q:
            return "direct", "空问题"
        if GREETING_RE.match(q):
            return "direct", "问候 / 能力咨询，不需要检索"
        has_live = any(m.lower() in ql for m in LIVE_MARKERS)
        has_knowledge = any(m in q for m in KNOWLEDGE_MARKERS)
        if has_live and not has_knowledge:
            return "live_system", "询问实时业务状态，应走源系统 API/SQL 而非向量库"
        if has_live and has_knowledge:
            # Mixed question: prefer knowledge first; an answer can mention the need for live API.
            return "knowledge", "同时包含知识/实时意图，先检索知识并提示实时部分"
        return "knowledge", "默认走项目知识检索"

    def _router_node(self, state: AskState) -> dict:
        route, reason = self._classify(state.get("question", ""))
        return {"route": route, "route_reason": reason, "contexts": [], "citations": [], "answer": "", "llm_used": False}

    # ------------------------------------------------------------ retrieve
    def _retrieve_node(self, state: AskState) -> dict:
        contexts = self.store.retrieve(state.get("question", ""), top_k=state.get("top_k") or config.TOP_K)
        return {"contexts": contexts}

    # ------------------------------------------------------------- LLM answer
    def _llm_answer(self, question: str, contexts: list[dict], history: list[dict]) -> str:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
        from langchain_openai import ChatOpenAI

        pv = self.prompts.active_version("answer_system")
        llm = ChatOpenAI(
            model=(pv.get("model") or config.LLM_MODEL),
            base_url=config.LLM_BASE_URL,
            # The local DSH gateway does not require auth; ChatOpenAI still wants a non-empty value.
            api_key=config.LLM_API_KEY or "sk-local",
            temperature=float(pv.get("temperature", 0.0)),
            timeout=config.LLM_TIMEOUT,
            max_retries=0,
        )
        evidence = "\n\n".join(
            f"[{c['ref']}] 标题：{c.get('title', '')}；来源：{c.get('filename', '')}；相似度：{c.get('score')}\n{c.get('text', '')}"
            for c in contexts
        )
        system = self.prompts._render(pv["template"], {"evidence": evidence})
        messages: list[Any] = [SystemMessage(content=system)]
        for turn in (history or [])[-6:]:
            if turn.get("role") == "user":
                messages.append(HumanMessage(content=turn.get("content", "")))
            elif turn.get("role") == "assistant":
                messages.append(AIMessage(content=turn.get("content", "")))
        messages.append(HumanMessage(content=question))
        resp = llm.invoke(messages)
        content = getattr(resp, "content", resp)
        if isinstance(content, list):
            content = "".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content)
        return str(content).strip()

    def _fallback_answer(self, contexts: list[dict]) -> str:
        if not contexts:
            return "知识库中没有检索到足够依据。请补充项目资料后重试。"
        parts = ["当前未配置本地 LLM API（REUSE_LLM_BASE_URL），以下为本地向量检索到的证据："]
        for c in contexts:
            snippet = c.get("text", "").replace("\n", " ")
            if len(snippet) > 220:
                snippet = snippet[:220] + "…"
            parts.append(f"[{c['ref']}] {snippet}\n   来源：{c.get('title', '')}（{c.get('filename', '')}） 相似度 {c.get('score')}")
        return "\n".join(parts)

    def _answer_node(self, state: AskState) -> dict:
        question = state.get("question", "")
        contexts = state.get("contexts") or []
        history = state.get("history") or []
        llm_used = False
        warning = ""
        if not contexts:
            answer = "知识库中没有检索到足够依据。请补充项目资料后重试。"
        elif config.llm_configured():
            try:
                answer = self._llm_answer(question, contexts, history)
                llm_used = True
            except Exception as exc:
                warning = f"本地 LLM 调用失败，已回退到证据模式：{exc}"
                answer = self._fallback_answer(contexts)
        else:
            answer = self._fallback_answer(contexts)
        if warning:
            answer = answer + "\n\n（" + warning + "）"
        return {"answer": answer, "citations": contexts, "llm_used": llm_used, "history": _append_turn(history, question, answer)}

    def _direct_node(self, state: AskState) -> dict:
        answer = "你好，我是本地的项目文档助手。请把 Markdown / 文本资料投喂给我，然后提问；我会用本地 BGE 嵌入 + Qdrant 本地向量检索返回带来源的证据。配置本地 OpenAI 兼容 LLM 后可以生成带引用的回答。"
        return {"answer": answer, "citations": [], "llm_used": False, "history": _append_turn(state.get("history"), state.get("question", ""), answer)}

    def _live_node(self, state: AskState) -> dict:
        answer = "这个问题需要实时源系统数据（如 Jira、CI、工单、审批）。当前本地复用版尚未接入企业系统 API；正确做法是调用源系统工具，而不是把实时状态复制到向量库。"
        return {"answer": answer, "citations": [], "llm_used": False, "history": _append_turn(state.get("history"), state.get("question", ""), answer)}

    # --------------------------------------------------------------- build/run
    def _build(self, checkpointer):
        from langgraph.graph import END, START, StateGraph

        builder = StateGraph(AskState)
        builder.add_node("router", self._router_node)
        builder.add_node("retrieve", self._retrieve_node)
        builder.add_node("answer", self._answer_node)
        builder.add_node("direct", self._direct_node)
        builder.add_node("live", self._live_node)
        builder.add_edge(START, "router")
        builder.add_conditional_edges(
            "router", lambda s: s.get("route", "knowledge"),
            {"knowledge": "retrieve", "direct": "direct", "live_system": "live"},
        )
        builder.add_edge("retrieve", "answer")
        builder.add_edge("answer", END)
        builder.add_edge("direct", END)
        builder.add_edge("live", END)
        return builder.compile(checkpointer=checkpointer)

    def ask(self, question: str, thread_id: str | None = None, top_k: int | None = None) -> dict:
        question = (question or "").strip()
        if not question:
            raise ValueError("question 不能为空")
        thread_id = (thread_id or "").strip() or uuid.uuid4().hex
        from langgraph.checkpoint.sqlite import SqliteSaver
        config.ensure_dirs()
        with self._lock:
            with SqliteSaver.from_conn_string(str(config.CHECKPOINT_DB)) as checkpointer:
                graph = self._build(checkpointer)
                state = graph.invoke(
                    {"question": question, "top_k": top_k},
                    {"configurable": {"thread_id": thread_id}},
                )
        return {
            "thread_id": thread_id,
            "question": question,
            "route": state.get("route", ""),
            "route_reason": state.get("route_reason", ""),
            "answer": state.get("answer", ""),
            "citations": state.get("citations") or [],
            "contexts": state.get("contexts") or [],
            "llm_used": bool(state.get("llm_used")),
            "route_labels": {
                "knowledge": "知识检索 RAG",
                "direct": "直接回复（无需检索）",
                "live_system": "实时源系统（尚未接入）",
            },
            "turns": len(state.get("history") or []) // 2,
        }
