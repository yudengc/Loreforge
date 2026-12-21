# Loreforge · 本地知识引擎 v0.2

> **Loreforge** 是一个与 `D:\myself\项目助手\`（自研版）**完全独立**的新项目；旧项目未改动。  
> 目标：尽量复用成熟开源轮子，做一个**完全本机/内网可运行、不依赖任何托管服务**的项目知识引擎。

当前版本：**v0.2** · 运行地址：**http://127.0.0.1:8790**

> 图示：[逻辑视图](docs/logical-view.png) · [架构图](docs/architecture.png)。这两张图是 v0.1 基础架构视图；v0.2 在同一项目上新增了版本/回滚、Prompt 中心、知识抽取（详见下文）。
> 从零安装、配置、离线部署与常见问题：**[启动指南](docs/QUICKSTART.md)**（浏览器访问 `/quickstart`）。

## 1. 它复用了哪些轮子

| 层 | 轮子 | 在本项目中的职责 | 运行方式 |
|---|---|---|---|
| 文档切片 / 嵌入 / 检索编排 | **LlamaIndex 0.14** | `SentenceSplitter` 切片；`VectorStoreIndex`；`as_retriever` 检索 | 本地 Python 库 |
| 本地向量数据库 | **Qdrant Client 1.20 local mode** | 本地嵌入式向量存储与相似度召回 | `data/qdrant`，无需启动 Qdrant 服务 |
| 本地中文向量模型 | **BAAI/bge-small-zh-v1.5** | 中文语义嵌入（512 维） | `sentence-transformers` + Torch CPU；模型缓存在 `data/models/hf`，离线加载 |
| 运行态状态图 / 路由 | **LangGraph 1.3** | `router → retrieve → answer`；另含 direct / live_system 分支 | 本地执行 |
| 会话检查点 | **langgraph-checkpoint-sqlite** | 按 `thread_id` 保存对话历史 | `data/checkpoints.sqlite3` |
| 可选 LLM | **langchain-openai (ChatOpenAI)** | 回答生成 + 知识抽取；指向内网 OpenAI 兼容端点 | 可选，默认关闭；未配置时回答走证据模式 |
| API / 控制台 | **FastAPI + Uvicorn** | 本地 REST API + 静态 Web 控制台 | 仅 `127.0.0.1:8790` |
| 版本与 Prompt 存储 | **SQLite（stdlib sqlite3）** | 知识库版本 manifest、Prompt 版本表 | `data/catalog.sqlite3`、`data/prompts.sqlite3` |

**没有使用的**：Docker、RAGFlow、Onyx、Langfuse Server、Mem0/Zep 云、任何云端 API。  
（因为当前机器没有 Docker；RAGFlow/Onyx 这类整栈平台可等有 Docker/WSL 时再作为可选上层接入。）

## 2. 立即启动

新机器 / 换机请先看 **[启动指南](docs/QUICKSTART.md)**：先运行 `setup.cmd`（创建 `.venv`、安装依赖、准备模型缓存），再运行 `run.cmd`。已有环境可直接启动：

```powershell
cd D:\myself\loreforge
.\run.cmd
```

服务地址：**http://127.0.0.1:8790**。项目主页、运行态助手、构建与配置工作台和 README 是四个独立入口：

| 入口 | 地址 | 内容 |
|---|---|---|
| **项目首页** | `/` | 产品介绍、能力概览、v0.2 架构总览与当前本地数据状态；不放工作台表单，也不放 README 原文 |
| **运行态 · 项目助手** | `/assistant` | 面向业务用户的聊天页：欢迎页、推荐问题、多轮对话、路线标签、引用展开、会话续接与“新对话”；不含构建 / Prompt / 版本操作 |
| **构建与配置工作台** | `/console` | 构建态：投喂资料、来源移除/恢复、Prompt 配置中心与知识库版本历史；右侧保留“问项目助手”小卡片作为回归验证入口 |
| **README** | `/readme` | 以文档版式渲染本文件（README.md 仍是唯一来源） |

首页预览：[docs/homepage-v0.2.png](docs/homepage-v0.2.png)。

- 已准备好的机器无需再执行 pip install；新机器运行 `setup.cmd` 即可（Python 3.12）。
- 运行时通过 `HF_HUB_OFFLINE=1` 使用本地模型缓存，不访问 Hugging Face。
- 旧项目服务（8787）已关闭；新项目监听 8790。

> **上传 Git 前**：`.gitignore` 已排除 `.env`、`.venv/`、`data/`（知识库、向量、Prompt、检查点、模型缓存）及 Python 缓存。`data/models/hf` 不随仓库提交，换机时需要单独准备；`AGENTS.md` 不含密钥，但包含内部运行说明，公开仓库前请确认是否保留。

## 3. v0.2 新增能力

### 3.1 知识库版本、快照、回滚

- 每次成功的 **入库 / 知识抽取 / 来源移除 / 来源恢复 / 回滚** 都会写入一个新版本 `versions` 行：
  - 版本号 `vN`、类型、标题、摘要、时间；
  - `manifest_json`：当时完整逻辑快照（`sources` + `knowledge_items` + 嵌入/切片配置）；
  - `stats_json`：sources / removed_sources / chunks / knowledge_items 数量。
- 当前版本记录在 `meta.current_version_id`；控制台“知识库版本历史”可看到全部版本、当前生效版本和回滚按钮。
- **回滚**：把 `sources` 与 `knowledge_items` 恢复到目标版本的 manifest，然后关闭并重建本地 Qdrant 目录（从 `data/uploads` 原文 + 知识卡片重新嵌入），最后生成一条新的 `rollback` 版本（不删除历史）。回滚前会校验 active 来源的原文快照文件存在。
- **来源移除（软删除）**：`POST /api/sources/{id}/remove` 把来源标记为 `removed`，从 Qdrant 检索索引移除；原文与知识条目保留，可 `restore` 或回滚。原始文件不会删除。
- 现有演示数据在升级时被记录为 `v1 baseline`（当前版本 v1）；之后所有变更都有版本。
- 说明：这是**逻辑快照回滚 + 本地重建索引**，不是对 Qdrant 目录做字节级备份；回滚需要在本地重新嵌入，数据量大时会耗时。

### 3.2 Prompt 配置中心

控制台新增 **Prompt 配置中心**，配置保存在 `data/prompts.sqlite3`，带版本历史：

| slug | 作用 | 变量 |
|---|---|---|
| `knowledge_extract` | 从来源原文抽取结构化知识卡片 | `{{source_title}}`、`{{source_kind}}`、`{{source_text}}`、`{{output_schema}}` |
| `answer_system` | 配置本地 LLM 后的回答系统提示词 | `{{evidence}}` |

- 可编辑模板、输出 Schema、模型（留空用 `REUSE_LLM_MODEL`）、temperature、备注；
- “保存为新版本并激活”只影响之后的新任务；旧版本可在版本列表里一键激活；
- 每次保存是新的 Prompt 版本，不会覆盖旧版本。

### 3.3 知识抽取（LLM 可选）

- 当前默认未配置本地 LLM，因此 `POST /api/sources/{id}/extract`（或来源行的“抽取知识”）会返回明确 400 提示；此时只能做 LLM-free 的切片 + 检索。
- 在 `.env` 配置内网 OpenAI 兼容端点后，抽取流程为：
  1. 读取来源原文；
  2. 渲染当前激活的 `knowledge_extract` 模板（含 Prompt 版本、Schema）；
  3. 调用内网 LLM 返回严格 JSON：`items[]` + `warnings[]`；
  4. 校验必填字段与 evidence（quote 缺失/结构非法 → 拒绝，不写入）；
  5. 写入 `knowledge_items`（按标题 hash 生成 `logical_key`；内容变化 → 版本 +1）；
  6. 重建 Qdrant 索引（原文 chunk + 知识卡片）并创建新的 `extract` 版本。
- 检索时会混合返回原文 chunk 与知识卡片（citation 中 `entry_type` 为 `chunk` / `knowledge`）；知识卡片带原 `source_id`、来源文件、置信度、evidence。
- 知识卡片表字段：`source_id, logical_key, title, kind, statement, roles, tags, confidence, evidence, version, status, extraction_prompt_version, model, created_at, updated_at`。
- 当前知识卡片只使用 `knowledge_items` 一张表（kind 包含 concept/rule/process/architecture/troubleshooting/faq/glossary/config/code/decision/constraint/term/other），尚未单列 memory/skills 生命周期。

## 4. 它现在能做什么（原有能力）

### 运行态页面（`/assistant`）

- 独立于“构建与配置工作台”的面向业务用户聊天页；首页和 `/console` 顶部都有入口。
- 输入区上方可切换 **标准 RAG / Agentic RAG** 两种模式（默认标准 RAG；切换模式会开始新对话）。
- 标准 RAG：空态提供欢迎页与 3 个建议问题；发送后调用 `POST /api/ask`，展示路由标签（知识检索 / 直接回复 / 实时源系统）、生成方式（本机网关生成 / 证据模式）、Markdown 回答和可展开的引用证据。
- 多轮会话：`thread_id` 由服务端返回并由浏览器存入 `localStorage`；同一 thread 的历史进入 LangGraph `SqliteSaver`；页面刷新后恢复当前会话的消息。
- “新对话”清空浏览器里的消息与 `thread_id`，开始新会话；旧 checkpoint 仍留在 `data/checkpoints.sqlite3`。
- 当前限制：一轮回答完整返回后渲染，**尚未做流式输出**；会话列表/跨设备同步未做（本地单用户试点）；运行态页不放投喂、Prompt、版本回滚等构建配置操作，只提供“配置知识库”跳转。
- 预览：[docs/assistant-v0.2.png](docs/assistant-v0.2.png)。

### Agentic RAG（`/assistant` 内的可选模式）

参考 `D:\myself\我的学习资料\AI\langgraph-demo` 的工具循环 + `interrupt()` + `Command(resume=...)` 模式，在 Loreforge 内新增的 LangGraph 工作流（`app/agentic.py`）：

```
START → agent ──(tool_calls: search_docs / get_kb_state)──→ tools → agent
           ├──(tool_calls: propose_knowledge)──→ approval [interrupt 暂停] → 人工批准/拒绝 → agent
           └──(无 tool_calls)──→ END
```

- 工具：`search_docs`（多次检索本地 Qdrant，证据自动编号 `[1]..[N]`）、`get_kb_state`（来源/chunks/版本等元信息）、`propose_knowledge`（**只提议、不直接写入**）。
- 人工在环：`propose_knowledge` 进入 `approval` 节点，先做只读校验（来源 active、`evidence_quote` 必须在原文逐字命中），再 `interrupt()` 暂停；UI 显示审批卡，批准后通过 `POST /api/agent/resume` 恢复同一个 `thread_id`，调用现有 `publish_knowledge_items()` 写入并生成版本；拒绝则不写入。写入副作用只放在 `interrupt()` 之后，避免恢复时重复执行。
- 续跑与恢复：使用现有 SQLite checkpointer；UI 在浏览器保存待审批消息，刷新后仍可继续审批（服务端 checkpoint + 审批 payload 均持久化）。
- 可观测：响应与 UI 中都有 `Agentic 执行轨迹`（每步工具调用 / 人工批准或拒绝），回答仍展示引用证据。
- 保护：默认最多 14 个图步骤（`recursion_limit`），避免无限工具循环；Agentic 模式需要本地 LLM，未配置时返回明确 400。
- System Prompt 位于 Prompt Center 的 **`agent_system`**：可版本化修改“检索规则、引用规则、何时提议写入知识”。
- 预览：[docs/agentic-hitl-v0.2.png](docs/agentic-hitl-v0.2.png)。

### 构建态（资料入库）
1. 控制台“投喂资料”粘贴 Markdown/文本/代码，或从文本文件读取；
2. LlamaIndex `SentenceSplitter` 切片（默认 chunk_size=420，overlap=48）；
3. 本地 BGE 模型中文向量嵌入（512 维）；
4. 写入本地 Qdrant（embedded）；
5. `sources` 记录 title/kind/filename/sha256/chunks/status 等；相同内容按 sha256 去重；
6. 原文保存在 `data/uploads/`；每次成功入库创建 `ingest` 版本。

### 运行态（问项目助手）
`POST /api/ask` 经 **LangGraph** 运行：

```
START → router
           ├─ knowledge   → retrieve（LlamaIndex 检索本地 Qdrant）→ answer → END
           ├─ direct      → 问候/能力咨询直接回复 → END
           └─ live_system → 实时工单/CI/审批等：提示应走源系统 API（当前未接入）→ END
```

- **路由是规则路由**（关键词，`app/graph.py`），不是 LLM 分类器；可后续替换。
- **检索是向量语义检索**：LlamaIndex retriever → 本地 BGE 嵌入 → Qdrant local top-k（默认 5）；索引包含原文 chunks 与已抽取的知识卡片。
- **回答**：
  - 未配置本地 LLM → **证据模式**：返回证据、来源、相似度；
  - 配置 `REUSE_LLM_BASE_URL` → 使用当前激活的 `answer_system` Prompt + 证据 + 最近 history，生成带 [1][2] 引用的回答；失败自动回退证据模式。
- **会话**：LangGraph checkpointer 按 `thread_id` 保存对话历史；控制台“重置会话”会换用新 thread id。

## 5. 本地 LLM 网关（当前已接入）

当前 `.env` 指向本机已启动的 DSH OpenAI 兼容网关（仅监听 `127.0.0.1:8392`，适用于直接运行在这台 Windows 主机上的服务）：

```dotenv
REUSE_LLM_BASE_URL=http://127.0.0.1:8392/v1
REUSE_LLM_MODEL=deepseek-account/deepseek-flash
REUSE_LLM_TIMEOUT=180
```

当前本机 DSH 网关**不需要认证**，请求可以完全不带 Authorization；LangChain 的 `ChatOpenAI` 仍要求非空 `api_key`，因此代码在 `REUSE_LLM_API_KEY` 未配置时自动使用占位值 `sk-local`。不读取密钥文件、不索要或配置 DeepSeek 官方 API Key。若将来换成确实需要 Bearer token 的网关，可设置 `REUSE_LLM_API_KEY`（不要把密钥写进仓库）。网关的模型必须使用带供应商前缀的全名（`deepseek-account/...`），不要使用易冲突的 `deepseek/deepseek-*` 名称。

这个端点同时用于：
- `answer_system` 回答生成；
- `knowledge_extract` 知识抽取。
- `agent_system` Agentic RAG（工具调用 + 知识写入审批）。

若把 `REUSE_LLM_BASE_URL` 留空：回答回退证据模式，抽取按钮会提示需要 LLM。若网关不可达或返回错误：回答自动回退证据模式；抽取会返回 400 或 500 提示。

其他可调项：`REUSE_TOP_K`、`REUSE_CHUNK_SIZE`、`REUSE_CHUNK_OVERLAP`、`REUSE_EMBED_MODEL`、`REUSE_EMBED_CACHE`、`REUSE_DATA_DIR`、`REUSE_QDRANT_COLLECTION`。详见 `.env.example`。

## 6. API 摘要（v0.2）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查、embedding 缓存/LLM 配置状态 |
| GET | `/api/stats` | active 来源数、chunks、knowledge_items、Qdrant 点数、当前版本、版本总数、`agentic_available` |
| GET | `/api/sources` | 来源列表（含 status、knowledge_items）；`/api/sources/{id}` 可用 store.get_source |
| POST | `/api/ingest` | `{title, text, kind?, filename?}` → 切片/嵌入/Qdrant 入库 + 版本 |
| POST | `/api/sources/{id}/remove` | 软删除来源（从索引移除；原文/条目保留；生成版本） |
| POST | `/api/sources/{id}/restore` | 恢复来源（重建索引；生成版本） |
| POST | `/api/sources/{id}/extract` | 使用激活的 `knowledge_extract` Prompt 调 LLM 抽取知识卡片 + 版本（需本地 LLM） |
| GET | `/api/knowledge` | 当前 active 知识卡片列表 |
| GET | `/api/versions` | 版本历史（id、kind、title、summary、stats、current、rollback_to、created_at） |
| POST | `/api/versions/{id}/rollback` | 回滚到该版本（重建索引；生成新的回滚版本） |
| GET | `/api/prompts` | Prompt 列表 |
| GET | `/api/prompts/{slug}` | Prompt 详情 + 全部版本 |
| POST | `/api/prompts/{slug}/versions` | 保存新 Prompt 版本并激活 |
| POST | `/api/prompts/{slug}/activate` | `{version}` 激活旧版本 |
| POST | `/api/ask` | `{question, thread_id?, top_k?}` → LangGraph 路由、检索、回答/证据 |
| POST | `/api/agent/ask` | `{question, thread_id?}` → Agentic RAG；返回 `status=completed` 或 `status=interrupted` + `interrupt.value`（知识写入提议） |
| POST | `/api/agent/resume` | `{thread_id, approved, comment?}` → 用 `Command(resume=...)` 恢复审批；批准后才写入知识卡片 + 新版本 |
| GET | `/`、`/assistant`、`/console`、`/readme`、`/static/*` | 项目首页、运行态助手、构建与配置工作台、README 文档页与静态资源（`/project-docs/*` 提供 docs 图片） |

`/api/ask` 返回示例：

```json
{
  "thread_id": "…",
  "route": "knowledge",
  "route_reason": "默认走项目知识检索",
  "answer": "…（证据模式或本地 LLM 回答）…",
  "citations": [{"ref": 1, "title": "发布规范", "entry_type": "chunk", "score": 0.72, "text": "…"}],
  "llm_used": false,
  "turns": 1
}
```

## 7. 目录结构

```
loreforge/
├─ app/
│  ├─ config.py          # 环境变量、路径；默认 HF 离线加载；PROMPTS_DB
│  ├─ store.py           # LlamaIndex + Qdrant local + 本地 BGE + catalog + versions + knowledge_items
│  ├─ prompts.py         # PromptStore：版本化 Prompt 持久化
│  ├─ prompt_defaults.py # 默认 answer_system / knowledge_extract / agent_system 模板与 Schema
│  ├─ extraction.py      # LLM 知识抽取、JSON 解析、结果校验、KnowledgeExtractor
│  ├─ graph.py           # LangGraph 路由/检索/回答 + SqliteSaver 会话 + 读取 answer_system Prompt
│  ├─ agentic.py         # Agentic RAG：search_docs/get_kb_state/propose_knowledge、interrupt 审批、resume
│  └─ main.py            # FastAPI API + 首页 / 工作台 / README 路由
├─ static/               # index.html + home.css + home.js（首页）；assistant.html + assistant.css + assistant.js（运行态）；console.html + styles.css + app.js（构建与配置）；readme.css（README 文档页）
├─ docs/                 # QUICKSTART.md（启动指南）、首页/运行态/审批预览、逻辑视图、架构图等（/project-docs/*）
├─ scripts/
│  └─ download_model.py  # 首次安装/联网时把 BAAI/bge-small-zh-v1.5 下载到 data/models/hf
├─ tests/
│  ├─ test_smoke.py      # 9 个集成测试（含 Agentic 工具循环 + 人工审批/拒绝）
│  ├─ ui_runtime_e2e.mjs # 标准 RAG 运行态页浏览器 E2E（Chrome DevTools Protocol）
│  └─ ui_agentic_e2e.mjs # Agentic UI E2E：审批卡 → 刷新恢复 → 批准/拒绝（需 LLM，会写测试库）
├─ data/
│  ├─ models/hf/         # 已缓存的 BAAI/bge-small-zh-v1.5（约 92MB）
│  ├─ qdrant/            # Qdrant local 嵌入式存储
│  ├─ uploads/           # 原文快照（回滚/重建依赖）
│  ├─ catalog.sqlite3    # sources / knowledge_items / versions / meta
│  ├─ prompts.sqlite3    # prompts / prompt_versions
│  └─ checkpoints.sqlite3# LangGraph 会话状态
├─ requirements.txt      # 完整版本锁定（pip freeze）
├─ .env.example
├─ setup.cmd             # 一键安装：.venv + 依赖 + CPU torch + 模型缓存 + 首次 .env
├─ run.cmd
├─ .gitignore            # 排除 .env / .venv / data / key / 缓存
└─ README.md
```

## 8. 测试

```powershell
cd D:\myself\loreforge
$env:HF_HUB_OFFLINE='1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

测试使用项目内临时目录 `.test-runtime`（不动真实 `data/qdrant`、`checkpoints`），当前 9 个测试覆盖：
- LlamaIndex 切片 + 本地 BGE 嵌入 + Qdrant 相似度检索；
- 重复入库去重；
- LangGraph `knowledge` / `direct` / `live_system` 路由与会话历史；
- 无 LLM 的证据模式；
- Prompt 版本保存/激活；
- 知识库版本：新增 ingest 版本、回滚移除新增来源并重建索引；
- 来源移除/恢复（软删除、索引重建）；
- 抽取结果校验 + 注入假 LLM 抽取知识卡片 + 检索知识卡片 + 回滚抽取版本。
- Agentic RAG：假工具调用模型 `search_docs → propose_knowledge → 人工批准 → 写入 + 新版本`，以及拒绝不写入、暂停前不改库。

### 运行态页面浏览器 E2E

先确保 8790 服务与本地 LLM 网关已启动；需要 Chrome 和 Node.js >= 22（脚本用内置 WebSocket 直连 Chrome DevTools Protocol，不依赖 Playwright/npm 包）：

```powershell
cd D:\myself\loreforge
node tests\ui_runtime_e2e.mjs
# 可选：指定地址 / Chrome 路径
# node tests\ui_runtime_e2e.mjs http://127.0.0.1:8790
# $env:CHROME_PATH='C:\Program Files\Google\Chrome\Application\chrome.exe'
```

脚本使用一次性 Chrome profile，对 `/assistant` 实测：空态加载 → 点击推荐问题 → 校验回答/引用/路由 → 同一 thread 追问第二轮 → 刷新页面恢复消息 → “新对话”清空本地状态 → 无 JS 异常。本次实测 6 项 PASS；它不会改动来源、Prompt 或版本数据（仅新增一条 LangGraph 会话 checkpoint）。

### Agentic RAG 浏览器 E2E

`tests/ui_agentic_e2e.mjs` 会真实走 Agentic 模式，并且**会写入一条测试知识卡片**，必须指向一个干净的测试实例（不要对生产数据直接跑）。示例：

```powershell
# 单独起一个 temp 实例，例如 REUSE_DATA_DIR=D:\myself\loreforge\data\_agentic_ui，端口 8791
$env:REUSE_DATA_DIR='D:\myself\loreforge\data\_agentic_ui'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8791

# 另有终端：向 8791 投喂 2 条测试资料后运行
node tests\ui_agentic_e2e.mjs http://127.0.0.1:8791
```

覆盖：切到 Agentic → 点“把一条规则写入知识库” → 审批卡出现且库未变 → 刷新后待审批卡恢复 → 批准写入 + 新版本 → 新对话再提议并拒绝 → 库保持不变 → 无 JS 异常。本机实测通过；测试后删除 temp 数据目录即可。

## 9. 本版边界（v0.2）

- 只支持文本类资料（Markdown / txt / 代码等）；**尚未接入 Docling / MinerU / PaddleOCR**，图片/扫描件/复杂 PDF 视觉解析是下一步可插拔轮子。
- Qdrant 是 **local embedded 模式**（单进程、单机）。适合本地/内网单实例试点；多用户高并发时改连 Qdrant Server。
- 当前没有 ACL/多用户/权限过滤；仅监听 `127.0.0.1`，用于内网单用户试点。
- 知识抽取需要本地 OpenAI 兼容 LLM 端点；**未配置时只能切片/检索，不能真正做 LLM 抽取**。抽取结果当前只有 `knowledge_items`，还没有独立的 memory / skills 生命周期。
- 版本回滚是逻辑快照 + 重建 Qdrant；未做 Qdrant 文件级快照或并发事务；重建对大量数据可能耗时。Prompt 版本与知识库版本是独立历史，不互相回滚。
- 路由仍是规则路由，尚未接入 Jira / CI / 工单 / 审批等实时源系统工具。
- 还没有 Langfuse 等自托管观测平台；没有长期记忆/自学习闭环；下一步再考虑。
- 运行态页面 `/assistant` 目前一次性返回完整回答，**暂未接流式输出**；会话消息保存在浏览器 localStorage + 服务端 checkpoint，暂无服务端会话列表/跨设备同步。
- Agentic 模式仍不是全自动多 Agent 平台：目前是单 Agent 的工具循环 + 人工审批写入；每轮最多 14 个图步骤；`propose_knowledge` 只允许引用本地已有 active 来源的逐字证据，不能凭空写入；审批后的知识写入复用现有版本/回滚机制。它不等于“自学习”，也没有自动修改 Prompt。
- 架构图与逻辑图是 v0.1 基础视图，v0.2 的新增模块（版本、Prompt、抽取、Agentic RAG）以本 README 和代码为准。

## 10. 为什么没有直接上 RAGFlow / Onyx / Langfuse Server

当前机器检查结果：**无 Docker、无 Ollama**，GPU 6GB，内网环境。因此本版优先选择**单个 Python 进程可运行**的轮子组合，确保今天就能启动、测试、观测和改造。  
当你后续有 Docker/WSL 时，可在这个项目旁边增加可选上层：
- 解析：Docling / MinerU / PaddleOCR（pip 或服务）
- 观测/评测：自托管 Langfuse + Ragas/Promptfoo
- 运行时：LlamaIndex/LangGraph 已在本项目内
- 身份权限：OpenFGA
- 企业连接器：MCP / n8n

这样不会把当前可运行的小闭环推倒重来。
