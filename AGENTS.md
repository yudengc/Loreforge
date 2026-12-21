# AGENTS.md — Loreforge

## 定位
- 这是**独立的新项目**。用户要求：旧的 `D:\myself\项目助手\` 不要再改动；本目录是“复用本地开源轮子”的助手。
- 约束：**全部本地/内网运行**，不能用托管 SaaS、云向量库、外部 LLM API。用户环境 Windows，当前机器没有 Docker；GPU GTX 1660 Super 6GB。
- 当前可用栈：LlamaIndex + Qdrant local（embedded）+ 本地 BAAI/bge-small-zh-v1.5（sentence-transformers/Torch CPU）+ LangGraph + FastAPI；已接入本机 DSH OpenAI 兼容网关（失败时回退证据模式）。
- v0.2 已加：知识库版本/快照/回滚（`versions` 表，回滚重建 Qdrant）、来源软删除/恢复、Prompt Center（`data/prompts.sqlite3`：`answer_system`、`knowledge_extract`）、LLM 知识抽取（`knowledge_items` + evidence + 向量索引）。当前真实演示数据：2 个来源，基线版本 v1，Prompt 各 v1。
- LLM 已接入本机 DSH OpenAI 兼容网关：`REUSE_LLM_BASE_URL=http://127.0.0.1:8392/v1`，`REUSE_LLM_MODEL=deepseek-account/deepseek-flash`；该网关当前不需要认证（请求可以不带 Authorization），ChatOpenAI 需要非空 `api_key` 时代码使用占位值 `sk-local`，不读取密钥文件、不配置/索要 DeepSeek 官方 API Key；不要用 `deepseek/deepseek-*` 模型名。网关只监听 127.0.0.1:8392，只适用于当前 Windows 主机直跑的服务；不要改成 0.0.0.0。
- 真实数据目录：`data/qdrant`、`data/catalog.sqlite3`、`data/checkpoints.sqlite3`、`data/uploads`；模型缓存 `data/models/hf`（约 92MB）。不要手工改这些运行数据；测试用临时 `REUSE_DATA_DIR`。
- 运行：`.\run.cmd` → http://127.0.0.1:8790 （旧项目如占用 8787 不要动它）。
- 安装 / 换机：新机器先运行 `setup.cmd`（创建 `.venv`、装 CPU torch + requirements、首次 `.env`、准备 `data/models/hf` 模型缓存），再 `.\run.cmd`；完整指南在 `docs/QUICKSTART.md`，浏览器 `/quickstart`。模型缓存不在 Git 内，约 92MB；可拷贝或运行 `scripts\download_model.py`（联网/镜像）。`setup.cmd` 内置 `PIP_DISABLE_PIP_VERSION_CHECK=1`，否则 pip 在依赖全满足后可能因版本检查卡住；手动安装也建议加 `--disable-pip-version-check`。
- 上传 Git：`.gitignore` 已排除 `.env`、`.venv/`、`data/`、`*.key`、测试/缓存；`.env` 目前无 API Key（本机网关无需认证，代码用 `sk-local` 占位）。`AGENTS.md` 无密钥但含内部说明，公开仓前确认是否保留。
- Python 虚拟环境 `.venv\Scripts\python.exe`（Python 3.12，由 DSH 自带 Python 创建；不要用 3.14 的旧环境）。依赖完整版本在 `requirements.txt`。
- 注意：uv 安装曾出现损坏 wheel（Pillow / onnxruntime）；当前 venv 用 pip 修复。不要再装回 `onnxruntime`/`fastembed`，它在当前机器上 import 会崩溃；当前用 sentence-transformers/torch 本地嵌入，已通过测试。

## 关键实现
- `app/config.py`：设置 env，默认 `HF_HUB_OFFLINE=1`，模型缓存本地。
- `app/store.py`：`LocalKnowledgeStore` 负责 catalog（SQLite）、切片/嵌入/Qdrant 写入、相似度检索、统计。
- `app/graph.py`：LangGraph `router → retrieve → answer / direct / live_system`；`SqliteSaver` per-thread 会话历史；可选 `ChatOpenAI` 指向内网端点，提示词读 active `answer_system` Prompt，未配置/失败时回退证据模式。
- `app/prompts.py` + `app/prompt_defaults.py`：版本化 Prompt 本地存储；`app/extraction.py`：`knowledge_extract` 调 LLM → JSON 校验 → `store.publish_knowledge_items`。
- `app/agentic.py`：Agentic RAG（参考 `D:\myself\我的学习资料\AI\langgraph-demo` 的 tool loop + interrupt/Command.resume 模式，但适配本项目的 SqliteSaver + Qdrant + 审批写入知识）：工具 `search_docs`/`get_kb_state`/`propose_knowledge`，`propose_knowledge` 进入 `approval` 节点 `interrupt()`，人工批准后才 `publish_knowledge_items()`，拒绝不写入；max recursion_limit=14；证据引用来 `evidence` state；`agent_system` Prompt 在 Prompt Center。
- `app/main.py`：FastAPI；`/api/health`、`/api/stats`、`/api/sources`、`/api/ingest`、`/api/ask`、`/api/agent/ask`、`/api/agent/resume`、`/api/knowledge`、`/api/versions`、回滚、来源移除/恢复/抽取、`/api/prompts` 系列；页面路由 `/`（首页 index.html）、`/assistant`（运行态聊天页 assistant.html）、`/console`（构建与配置 console.html）、`/readme`（用 markdown-it 渲染 README.md）、`/quickstart`（渲染 docs/QUICKSTART.md），`/project-docs/*` 提供 docs 图片。
- 前端已拆成四层：首页（`static/index.html` + `home.css` + `home.js`，深色产品主页，不放工作台表单，不放 README 原文）；运行态（`static/assistant.html` + `assistant.css` + `assistant.js`，面向业务用户的聊天页：欢迎页/建议问题/多轮/引用/会话恢复与重置，不含构建配置）；构建与配置工作台（`static/console.html` + `styles.css` + `app.js`，原有全部交互 + 一个小问答卡片做回归验证）；README（`static/readme.css`，内容仍来自 `README.md`）。用户明确要求：README 就是 README，首页就是首页，不要把 README 卡片塞进首页；构建态与运行态页面分开。
- 运行态会话：`assistant.js` 用 localStorage 存模式（`reuse_runtime_mode_v1`）、当前 thread_id（`reuse_runtime_thread_id_v1`）和消息（`reuse_runtime_messages_v1`）；页面输入区上方切换 `standard` / `agentic`，切换模式会清空当前 UI 并开始新对话（旧 checkpoint 仍在服务端）。`/api/ask` 与 `/api/agent/*` 返回的 thread_id 都交给同一份 SQLite checkpointer。Agentic 待审批消息的 `pendingApproval` 也存 localStorage，刷新后可继续审批。暂未做流式输出/服务端会话列表。
- 测试：`$env:HF_HUB_OFFLINE='1'; .\.venv\Scripts\python.exe -m unittest discover -s tests -v`。测试用项目内临时 `.test-runtime`，读取真实模型缓存；当前 9 个集成测试通过（含 Agentic 工具循环 + 审批/拒绝，用假工具模型）。
- 运行态浏览器 E2E：`node tests\ui_runtime_e2e.mjs`（标准 RAG，6 项 PASS）与 `node tests\ui_agentic_e2e.mjs http://127.0.0.1:8791`（Agentic 审批/拒绝；**会写入测试知识卡片，必须指向干净 temp 实例**，本机已实测 AGENTIC E2E OK）。使用一次性 Chrome profile + Chrome DevTools Protocol，本机用 DSH node。
- 运行中服务：`run.cmd` → http://127.0.0.1:8790；旧项目 8787 已关。生产数据在 `data/`，当前两篇演示资料、版本基线 v1、Prompt 各 v1（新增 `agent_system`）；LLM 网关已接入（标准回答 `llm_used=true`；Agentic 用临时数据 + 真网关实测 `search_docs → propose_knowledge → 批准写入 v4`，生产库未写入知识卡片）。若本机网关未启动/不可达/返回错误，标准回答回退证据模式、Agentic/抽取报错；不要伪造成功。

## 如果用户给资料
- 可以把 Markdown/文本资料在控制台入库，或 `POST /api/ingest {title,text,kind,filename}`。
- 不要直接向真实 Qdrant 写入测试垃圾；用临时 `REUSE_DATA_DIR` 或测试脚本。
- 不要修改旧项目。所有改动仅在此目录。
- 版本实现细节：`versions.manifest_json` 保存 sources + knowledge_items 逻辑快照；`rollback_to_version()` 恢复 manifest 后关闭并清空 `data/qdrant`，从 `data/uploads` 原文和知识卡片重新嵌入并重建索引；镜像要保留 `data/uploads` 和 `data/models/hf`。Qdrant local 的 `delete_collection` 在当前版本不可靠，重建必须走 `_reset_qdrant_storage()`（关闭 client + 删目录 + 新建）。
- 仍需未来接入：Docling/MinerU/PaddleOCR、Langfuse 自托管（有 Docker 时）、OpenFGA、真实源系统工具、memory/skills 生命周期、ACL；以及服务迁到 Docker/WSL/其他机器时需另行配置 LLM 网关可达性（当前网关只监听本机 127.0.0.1:8392）。
