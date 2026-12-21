# -*- coding: utf-8 -*-
"""FastAPI app for Loreforge, the local-first project knowledge engine."""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from markdown_it import MarkdownIt
from pydantic import BaseModel, Field

from . import __version__, config
from .agentic import AgenticRAG
from .extraction import KnowledgeExtractor
from .graph import AssistantGraph
from .prompts import PromptStore
from .store import LocalKnowledgeStore

ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = ROOT / "static"

app = FastAPI(title="Loreforge", version=__version__, description="LlamaIndex + Qdrant local + LangGraph + local BGE, all local.")
prompts = PromptStore()
store = LocalKnowledgeStore()
assistant = AssistantGraph(store, prompts)
extractor = KnowledgeExtractor(store, prompts)
agentic = AgenticRAG(store, prompts)


class IngestRequest(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1)
    kind: str = "markdown"
    filename: str = ""


class AskRequest(BaseModel):
    question: str = Field(min_length=1)
    thread_id: str | None = None
    top_k: int | None = None


class AgentAskRequest(BaseModel):
    question: str = Field(min_length=1)
    thread_id: str | None = None


class AgentResumeRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    approved: bool
    comment: str = ""


class PromptVersionRequest(BaseModel):
    template: str | None = None
    output_schema: str | None = None
    model: str | None = None
    temperature: float | None = None
    note: str = ""


class PromptActivateRequest(BaseModel):
    version: int


def _components():
    return [
        {"name": "LlamaIndex", "role": "文档切片 / 嵌入 / 检索编排", "mode": "本地 Python 库"},
        {"name": "Qdrant local", "role": "本地嵌入式向量数据库", "mode": "data/qdrant（无需服务）"},
        {"name": "BAAI/bge-small-zh-v1.5", "role": "中文向量嵌入（sentence-transformers / Torch CPU）", "mode": "本地模型缓存"},
        {"name": "LangGraph", "role": "运行态路由 / 检索 / 回答状态图", "mode": "本地执行 + SQLite checkpointer"},
        {"name": "FastAPI", "role": "本地 API 与最小 Web 控制台", "mode": "127.0.0.1 本机"},
    ]


@app.get("/api/health")
def health():
    return {
        "ok": True, "name": "Loreforge", "version": __version__,
        "components": ["llama-index", "qdrant-local", "langgraph", "sentence-transformers", "fastapi"],
        "embedding_cached": config.EMBED_CACHE.exists() and any(config.EMBED_CACHE.glob("models--*")),
        "llm_configured": config.llm_configured(),
    }


@app.get("/api/stats")
def stats():
    s = store.stats()
    s.update({
        "version": __version__, "components": _components(),
        "embedding_cache": str(config.EMBED_CACHE), "llm_base_url": config.LLM_BASE_URL,
        "llm_model": config.LLM_MODEL if config.llm_configured() else "",
        "agentic_available": config.llm_configured(),
        "top_k": config.TOP_K, "chunk_size": config.CHUNK_SIZE, "chunk_overlap": config.CHUNK_OVERLAP,
        "checkpoint_db": str(config.CHECKPOINT_DB),
    })
    return s


@app.get("/api/sources")
def sources():
    return {"sources": store.list_sources()}


@app.get("/api/sources/{source_id}")
def source_get(source_id: int):
    try:
        return {"source": store.get_source(source_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/knowledge")
def knowledge():
    return {"items": store.list_knowledge()}


@app.get("/api/versions")
def versions():
    return {"versions": store.list_versions()}


@app.post("/api/versions/{version_id}/rollback")
def rollback(version_id: int):
    try:
        return store.rollback_to_version(version_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"回滚失败：{exc}")


@app.get("/api/prompts")
def prompt_list():
    return {"prompts": prompts.list_prompts()}


@app.get("/api/prompts/{slug}")
def prompt_get(slug: str):
    try:
        return prompts.get_prompt(slug)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/prompts/{slug}/versions")
def prompt_save_version(slug: str, req: PromptVersionRequest):
    try:
        cur = prompts.get_prompt(slug)["active_version"]
        template = req.template if req.template is not None else cur["template"]
        schema = req.output_schema if req.output_schema is not None else cur["output_schema"]
        model = req.model if req.model is not None else cur["model"]
        temperature = req.temperature if req.temperature is not None else cur["temperature"]
        return prompts.save_version(slug, template, schema, model, temperature, req.note or "控制台编辑")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"保存 Prompt 失败：{exc}")


@app.post("/api/prompts/{slug}/activate")
def prompt_activate(slug: str, req: PromptActivateRequest):
    try:
        return prompts.activate_version(slug, req.version)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/ingest")
def ingest(req: IngestRequest):
    try:
        return store.ingest_text(req.title, req.text, kind=req.kind, filename=req.filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"入库失败：{exc}")


@app.post("/api/sources/{source_id}/remove")
def source_remove(source_id: int):
    try:
        return store.remove_source(source_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"移除来源失败：{exc}")


@app.post("/api/sources/{source_id}/restore")
def source_restore(source_id: int):
    try:
        return store.restore_source(source_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"恢复来源失败：{exc}")


@app.post("/api/sources/{source_id}/extract")
def source_extract(source_id: int):
    try:
        return extractor.extract(source_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"知识抽取失败：{exc}")


@app.post("/api/ask")
def ask(req: AskRequest):
    try:
        return assistant.ask(req.question, thread_id=req.thread_id, top_k=req.top_k)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"查询失败：{exc}")


@app.post("/api/agent/ask")
def agent_ask(req: AgentAskRequest):
    try:
        return agentic.ask(req.question, thread_id=req.thread_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agentic 查询失败：{exc}")


@app.post("/api/agent/resume")
def agent_resume(req: AgentResumeRequest):
    try:
        return agentic.resume(req.thread_id, approved=req.approved, comment=req.comment)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agentic 审批恢复失败：{exc}")


README_SHELL = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>README · Loreforge</title>
  <link rel="stylesheet" href="/static/readme.css">
</head>
<body class="doc-body">
  <header class="doc-header">
    <div class="doc-nav">
      <a class="doc-brand" href="/"><span class="doc-mark">✦</span><span><b>Loreforge</b><small>README</small></span></a>
      <nav class="doc-links"><a href="/">首页</a><a href="/#architecture">架构</a><a href="/assistant">项目助手</a><a href="/console">构建与配置</a><a href="/quickstart">启动指南</a><span class="doc-current">README</span></nav>
      <a class="doc-cta" href="/assistant">打开项目助手 →</a>
    </div>
  </header>
  <main class="doc-main">
    <div class="doc-top">
      <div><div class="doc-eyebrow">DOCUMENTATION</div><div class="doc-file"><span>▤</span> README.md</div></div>
      <div class="doc-top-actions"><a href="/">← 返回项目首页</a><a href="/console">进入工作台 →</a></div>
    </div>
    <article class="markdown-body">
{{CONTENT}}
    </article>
    <footer class="doc-footer"><span>Loreforge · local reuse edition · v0.2</span><span><a href="/">首页</a> · <a href="/console">工作台</a> · <a href="/#architecture">架构</a></span></footer>
  </main>
</body>
</html>"""


@app.get("/console")
def console_page():
    return FileResponse(str(STATIC_DIR / "console.html"))


@app.get("/assistant")
def assistant_page():
    return FileResponse(str(STATIC_DIR / "assistant.html"))


@app.get("/readme", response_class=HTMLResponse)
def readme_page():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    text = text.replace("](docs/QUICKSTART.md)", "](/quickstart)")
    text = text.replace("](docs/", "](/project-docs/").replace("](<docs/", "](</project-docs/")
    md = MarkdownIt("commonmark", {"html": False, "linkify": True}).enable("table")
    html = md.render(text)
    return HTMLResponse(README_SHELL.replace("{{CONTENT}}", html))


QUICKSTART_SHELL = (
    README_SHELL
    .replace("<title>README · Loreforge</title>", "<title>启动指南 · Loreforge</title>")
    .replace("<small>README</small>", "<small>启动指南</small>")
    .replace('<a href="/quickstart">启动指南</a><span class="doc-current">README</span>', '<span class="doc-current">启动指南</span>')
    .replace("<span>▤</span> README.md", "<span>▤</span> QUICKSTART.md")
)


@app.get("/quickstart", response_class=HTMLResponse)
def quickstart_page():
    text = (ROOT / "docs" / "QUICKSTART.md").read_text(encoding="utf-8")
    md = MarkdownIt("commonmark", {"html": False, "linkify": True}).enable("table")
    html = md.render(text)
    return HTMLResponse(QUICKSTART_SHELL.replace("{{CONTENT}}", html))


@app.get("/")
def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/project-docs", StaticFiles(directory=str(ROOT / "docs")), name="project-docs")
