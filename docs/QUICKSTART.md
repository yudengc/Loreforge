# Loreforge 快速启动指南

> Loreforge（本地知识引擎）适用：Windows 10/11 x64，本机 / 内网单机运行。无需 Docker。  
> 当前验证环境：Windows 11 + Python 3.12 + 项目内 `.venv`。其他 Windows 电脑按本文从零安装即可。

项目有四个页面入口（启动后访问）：

| 页面 | 地址 | 用途 |
|---|---|---|
| 首页 | http://127.0.0.1:8790/ | 项目介绍、架构、预览入口 |
| **运行态 · 项目助手** | http://127.0.0.1:8790/assistant | 业务用户日常提问、看引用、继续追问 |
| **构建与配置工作台** | http://127.0.0.1:8790/console | 投喂资料、来源管理、Prompt 配置、版本回滚 |
| README | http://127.0.0.1:8790/readme | 项目文档 |

---

## 1. 准备条件

| 项目 | 是否必需 | 说明 |
|---|---|---|
| Windows 10/11 x64 | 必需 | 当前安装脚本与启动脚本是 Windows 批处理；其他系统可手动执行等价命令 |
| Python 3.12 x64 | 必需 | 已在 3.12.14 上验证；请安装到默认位置并勾选 “Add python.exe to PATH” |
| 磁盘空间 | 建议 3 GB 以上 | `.venv` 约 1.1 GB；BGE 模型缓存约 92 MB；加上运行数据 |
| 网络（仅安装阶段） | 视情况 | 安装 pip 依赖和首次下载模型需要；内网离线方式见第 6 节 |
| 端口 8790 | 默认 | 只监听 `127.0.0.1`；被占用时可用其他端口启动，见第 8 节 |
| LLM 网关 | 可选 | 不配置也能用：回答走证据模式；配置 OpenAI Chat Completions 兼容端点后，才有生成式回答 + 知识抽取 |

> 不需要 Docker、不需要 GPU、不需要任何云服务或 DeepSeek 官方 API Key。
> 默认嵌入计算在 CPU 上完成，Qdrant 使用本地 embedded 模式。

---

## 2. 最快启动（推荐）

### 2.1 取得项目

```powershell
git clone <你的仓库地址> loreforge
cd loreforge
```

如果拿到的是压缩包，解压后进入项目目录即可。项目内**不包含** `.venv/` 和 `data/`（模型缓存、知识库、版本、会话都在 `data/`，已被 `.gitignore` 排除）。

### 2.2 运行一键安装脚本

```powershell
.\setup.cmd
```

`setup.cmd` 会依次完成：

1. 检查 Python 3.12，没有 `.venv` 时创建 `.venv`；
2. 安装 CPU-only 版 `torch==2.16.0`，再安装 `requirements.txt` 的其余依赖；
3. 如果 `.env` 不存在，从 `.env.example` 复制一份（默认全部注释，即**不接 LLM、证据模式**）；
4. 检查本地 BGE 模型缓存；缺失时尝试下载 `BAAI/bge-small-zh-v1.5` 到 `data/models/hf`。

> 首次安装依赖可能几分钟，取决于网络；之后启动不需要再执行。

### 2.3 启动并打开页面

```powershell
.\run.cmd
```

看到类似 `Uvicorn running on http://127.0.0.1:8790` 后，浏览器打开：

**http://127.0.0.1:8790/**

建议按这个顺序用：

1. 打开 `/console`，在“投喂资料”里粘贴一份项目文档并写入本地 Qdrant；
2. 打开 `/assistant`，点击推荐问题或直接提问；
3. 回答下方展开引用，核对来源；
4. `/console` 底部“知识库版本历史”可以回滚；`Prompt 配置中心` 可以改回答 / 抽取 / Agentic Prompt。
5. `/assistant` 输入区上方可以切换“标准 RAG / Agentic RAG”。Agentic 模式需要配置 LLM；它可以多步检索并提议写入知识卡片，写入前会暂停并请你在审批卡里确认。

### 2.4 手动安装（不想用 setup.cmd 时）

在项目根目录依次执行：

```powershell
$env:PIP_DISABLE_PIP_VERSION_CHECK='1'
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip --disable-pip-version-check
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-input --index-url https://download.pytorch.org/whl/cpu torch==2.16.0
.\.venv\Scripts\python.exe -m pip install --disable-pip-version-check --no-input -r requirements.txt
copy .env.example .env
.\.venv\Scripts\python.exe scripts\download_model.py
.\run.cmd
```

> `PIP_DISABLE_PIP_VERSION_CHECK=1` 可以避免 pip 在依赖都已满足时因版本检查卡住；`setup.cmd` 已内置该设置。

如果已有同事给的一份可用 `data\models\hf`（约 92 MB），把它复制到项目 `data\models\hf` 即可跳过 `download_model.py`。

---

## 3. 首次启动后确认

```powershell
Invoke-RestMethod http://127.0.0.1:8790/api/health
Invoke-RestMethod http://127.0.0.1:8790/api/stats
```

健康时 `api/health` 返回类似：

```json
{
  "ok": true,
  "name": "Loreforge",
  "version": "0.2.0",
  "llm_configured": false
}
```

`llm_configured`：

- `false`：证据模式，正常可用；`/assistant` 会展示检索证据，知识抽取按钮会提示需要 LLM；
- `true`：已配置 LLM 网关，生成式回答和知识抽取可用（还需网关本身可访问）。

也可以跑回归测试确认环境：

```powershell
$env:HF_HUB_OFFLINE='1'
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## 4. 使用时要配置什么

### 4.1 最小配置：什么都不用配

`setup.cmd` 生成的 `.env` 默认全部是注释；以下都是默认值，**不接 LLM 也能启动**：

- 数据目录：项目内 `data/`
- 嵌入模型：`BAAI/bge-small-zh-v1.5`，CPU，512 维
- 向量库：Qdrant local，collection `project_docs`
- 切片：chunk_size 420，overlap 48；检索 top-k 5
- 文档加载：`HF_HUB_OFFLINE=1`，只用本地模型缓存
- 回答：证据模式

### 4.2 接入 LLM（可选，但生成式回答与知识抽取需要）

编辑项目根目录的 `.env`（**已被 `.gitignore` 排除，不要提交**）：

```dotenv
REUSE_LLM_BASE_URL=http://<网关主机>:<端口>/v1
REUSE_LLM_MODEL=<网关提供的模型 ID>
# 仅当网关要求 Bearer token 时才需要：
# REUSE_LLM_API_KEY=<你的密钥>
REUSE_LLM_TIMEOUT=180
```

然后**重启** `run.cmd`，再看 `/api/stats` 的 `llm_configured` 是否为 `true`。

注意：

- 网关需要兼容 OpenAI **Chat Completions**（`POST {BASE_URL}/chat/completions`）；LangChain 的 `ChatOpenAI` 会通过它生成回答和抽取知识。
- `REUSE_LLM_BASE_URL` 一般要以 `/v1` 结尾，具体以你的网关为准；本机服务只访问你配置的地址，不会访问公网 API。
- **本机当前 `.env` 的配置只适用于这台安装机**：`http://127.0.0.1:8392/v1` + `deepseek-account/deepseek-flash` + 无认证；其他人电脑上若没有这个本机网关，请换成自己的内网端点，或者留空使用证据模式。
- 当前本机网关不需要认证；`ChatOpenAI` 仍需要非空 `api_key`，代码在 `REUSE_LLM_API_KEY` 未配置时自动使用占位值 `sk-local`。这不是真实密钥，也不需要写进 `.env`。
- 如果使用本机 DSH 网关：模型要用带供应商前缀的 `deepseek-account/deepseek-flash`（或备选 `deepseek-account/deepseek-v4-pro`）；不要用 `deepseek/deepseek-flash`、`deepseek/deepseek-v4-pro`，会和 `deepseek-official` 供应商冲突报 ambiguous model。
- `.env` 有变化后必须重启服务；`.env` 不会热加载。

### 4.3 环境变量一览

所有配置都通过环境变量或项目根目录 `.env` 设置；未设置时使用默认值。**`.env` 不进 Git，`.env.example` 是模板。**

| 变量 | 默认值 | 说明 |
|---|---|---|
| `REUSE_DATA_DIR` | `<项目>/data` | 所有运行数据的根目录（Qdrant、SQLite、上传原文、Prompt、检查点）；备份/迁移时要保留 |
| `REUSE_LLM_BASE_URL` | 空 | OpenAI 兼容网关地址；为空 = 证据模式，不做 LLM 调用 |
| `REUSE_LLM_MODEL` | `deepseek-chat` | 仅当网关接入时生效；请填网关实际模型 ID（本机 DSH 为 `deepseek-account/deepseek-flash`） |
| `REUSE_LLM_API_KEY` | 空 | 仅当网关需要认证时填；留空时 SDK 用占位值 `sk-local`；不要把真实 key 写进仓库 |
| `REUSE_LLM_TIMEOUT` | `180` | LLM 请求超时秒数 |
| `REUSE_EMBED_MODEL` | `BAAI/bge-small-zh-v1.5` | 本地嵌入模型；更换后索引向量空间会变，需要重新入库/重建 |
| `REUSE_EMBED_CACHE` | `<项目>/data/models/hf` | 嵌入模型缓存目录；默认固定在这里，不随 `REUSE_DATA_DIR` 自动移动 |
| `REUSE_EMBED_DEVICE` | `cpu` | 当前机器按 CPU 配置；保持不变即可 |
| `REUSE_EMBED_BATCH` | `8` | 嵌入批大小 |
| `REUSE_QDRANT_COLLECTION` | `project_docs` | Qdrant collection 名称 |
| `REUSE_CHUNK_SIZE` | `420` | 切片大小 |
| `REUSE_CHUNK_OVERLAP` | `48` | 切片重叠 |
| `REUSE_TOP_K` | `5` | 默认检索返回数量（1–20 可按 API 传入） |
| `HF_HUB_OFFLINE` | `1`（`run.cmd`/代码默认） | 运行时禁止联网下载模型；准备缓存时 `scripts/download_model.py` 会临时设为 `0` |

> 不建议改 `REUSE_DATA_DIR` 到项目外，除非同步处理模型缓存和备份；如果改了它，而模型仍在默认目录，一般仍能运行；若同时改 `REUSE_EMBED_CACHE`，记得把 `data/models/hf` 内容一起迁移。

### 4.4 不需要在 `.env` 里配的东西

| 配置 | 在哪里改 |
|---|---|
| 回答 Prompt | `/console` → Prompt 配置中心 → `answer_system`，保存新版本并激活 |
| 知识抽取 Prompt / JSON Schema | `/console` → Prompt 配置中心 → `knowledge_extract` |
| Agentic RAG Prompt | `/console` → Prompt 配置中心 → `agent_system`（多步检索规则、引用、何时提议写入知识） |
| 检索 top-k（单次请求） | `/api/ask` 请求体 `top_k`，控制台/助手默认用 `REUSE_TOP_K` |
| 知识库版本 / 回滚 / 来源移除 | `/console` 的“知识库版本历史”和来源列表 |
| LLM 网关地址与模型 ID | `.env` 后重启；Prompt Center 里的模型字段也可按 Prompt 覆盖模型名 |

---

## 5. 目录与哪些文件不要提交 Git

| 路径 | 内容 | 是否提交 |
|---|---|---|
| `.env` | 本机配置（可能含网关 token） | **不提交**（`.gitignore` 已忽略） |
| `.env.example` | 配置模板，无密钥 | 提交 |
| `.venv/` | Python 环境，约 1.1 GB，换机路径不同 | **不提交** |
| `data/` | Qdrant、知识库、原文、Prompt 版本库、会话检查点、模型缓存 | **不提交**（部署时单独准备/拷贝） |
| `data/models/hf/` | BGE 缓存，约 92 MB | 不提交；新机下载或拷贝 |
| `docs/` | 启动指南、预览图、架构图 | 提交 |
| `app/`、`static/`、`tests/`、`scripts/` | 源码 / 页面 / 测试 / 辅助脚本 | 提交 |
| `README.md`、`AGENTS.md` | 项目文档 / 内部协作说明 | 视仓库公开范围决定是否保留 `AGENTS.md` |

当前 `.gitignore` 已包含 `.env`、`.env.*`（保留 `.env.example`）、`*.key`、`.venv/`、`data/`、测试/缓存目录。

---

## 6. 内网 / 离线安装

### 6.1 最省事：整包复制（同 Windows / Python 环境）

如果目标机器和准备机器都是相同 Windows x64 + 相同路径布局，可以在**不上 Git** 的内网环境里，直接拷贝整个可运行目录：

- `app/`、`static/`、`tests/`、`docs/`、`scripts/`、`run.cmd`、`setup.cmd`
- `.venv/`（约 1.1 GB，路径相关，仅应急）
- `data/models/hf/`（约 92 MB）
- `.env`（如果已经配好）

然后在目标目录运行 `run.cmd`。注意：这是内网演示/应急方式，不如标准安装可移植。

### 6.2 标准离线方式：wheelhouse + 模型缓存

在**能联网、同 Windows x64、Python 3.12** 的机器上准备：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
# 1) 下载 CPU 版 torch 及全部依赖到 wheels 目录
.\.venv\Scripts\python.exe -m pip download --index-url https://download.pytorch.org/whl/cpu torch==2.16.0 -d wheels
.\.venv\Scripts\python.exe -m pip download -r requirements.txt -d wheels
# 2) 下载嵌入模型缓存
.\.venv\Scripts\python.exe scripts\download_model.py
```

把整个项目（含 `wheels/` 和 `data/models/hf/`）拷到内网机器；内网机器上执行：

```powershell
cd loreforge
set REUSE_WHEELS=%CD%\wheels
.\setup.cmd
.\run.cmd
```

`setup.cmd` 的离线分支会用 `--no-index --find-links "%REUSE_WHEELS%"` 安装 `requirements.txt`；**wheelhouse 中需要包含 CPU 版 `torch-2.16.0+cpu-*.whl` 及其余依赖 wheel**。如果模型缓存未拷贝成功，需要从有网络的机器复制 `data\models\hf` 过来。

> Hugging Face 访问慢时，可在下载模型前设置镜像，例如：  
> `$env:HF_ENDPOINT='https://hf-mirror.com'` 再执行 `scripts\download_model.py`。

---

## 7. 日常维护 / 备份与重置

- **完整备份**：停止服务后，复制 `data/` 和 `.env`（`.env` 里可能有密钥，妥善保管）；`data/models/hf` 可单独拷贝。
- **重置知识库但保留模型**：停止服务，删除 `data/qdrant`、`data/catalog.sqlite3`、`data/uploads`、`data/checkpoints.sqlite3`、`data/prompts.sqlite3`（保留 `data/models/hf`），再运行 `run.cmd`。
- **回滚一次错误入库**：优先用 `/console` 的“知识库版本历史”；回滚会重建本地 Qdrant，并把回滚本身记成新版本。回滚依赖 `data/uploads` 原文快照，不要手工删它。
- **改 Prompt 后**：`/console` → Prompt 配置中心保存新版本即可，不需要重启；改 `.env` 需要重启。
- **换机**：重装 `.venv` + 准备模型缓存 + 复制 `data/` 和 `.env`；不要依赖直接拷贝旧 `.venv` 之外的东西。

---

## 8. 常见问题

**Q：`'python' 不是内部或外部命令` / `setup.cmd` 提示 Python 3.12 not found**

安装 Python 3.12 x64（[python.org](https://www.python.org/downloads/) 或 `winget install -e --id Python.Python.3.12`），勾选 “Add python.exe to PATH”，重开终端后重跑 `setup.cmd`。本项目在 Python 3.12.14 上验证，其他版本未验证。

**Q：安装 `torch` 很慢 / 下载了好几个 GB**

`setup.cmd` 会先从 PyTorch CPU 索引安装 `torch==2.16.0`，再装其他依赖；如果你手动执行，先运行：
`.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.16.0`。

**Q：8790 端口被占用**

用另一个端口启动（应用内所有前端请求使用相对路径，换端口也能工作）：

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8791
```

然后打开 http://127.0.0.1:8791/。

**Q：启动报模型加载 / 找不到本地模型**

`run.cmd` 会设置 `HF_HUB_OFFLINE=1`，不会在运行时联网补下载。请确认 `data\models\hf\models--BAAI--bge-small-zh-v1.5` 存在；没有就从其他机器拷贝，或在联网环境执行：

```powershell
.\.venv\Scripts\python.exe scripts\download_model.py
```

**Q：回答只有证据，没有自然语言总结**

说明当前处于证据模式：没有配置 `REUSE_LLM_BASE_URL`，或网关不可达导致回退。检查 `.env`、重启服务，并确认 `/api/stats` 的 `llm_configured=true`，且网关地址可达。证据模式是正常功能，不是报错。

**Q：点“抽取知识”报未配置 LLM / 400**

知识抽取需要 LLM。配置 `.env` 的 `REUSE_LLM_*` 并重启；不配置时只能做切片 + 向量检索。

**Q：LLM 返回错误或超时**

先确认网关 `REUSE_LLM_BASE_URL` 可访问、模型 ID 与网关一致；本机 DSH 网关模型要写 `deepseek-account/deepseek-flash`，不要写 `deepseek/deepseek-flash`。认证网关需要正确设置 `REUSE_LLM_API_KEY`。服务会自动回退到证据模式，不会因此丢数据。超时可调大 `REUSE_LLM_TIMEOUT`。

**Q：控制台界面正常，但 `/assistant` 刷新后会话不见？**

当前运行态会话只保存在当前浏览器的 `localStorage`（键 `reuse_runtime_thread_id_v1`、`reuse_runtime_messages_v1`）；换浏览器或清浏览器数据后不会自动恢复。服务端仍保留 checkpointer 中的 thread 记录，但目前没有会话列表页面。

**Q：`.env` 里可以写 API Key 吗？**

如果你的网关需要认证，可以写 `REUSE_LLM_API_KEY`，但**只能放在本机 `.env` 中**，不要写进 README、Prompt、源码或提交 Git。项目 `.gitignore` 已排除 `.env`；当前本机网关不需要认证，因此 `.env` 中没有 API Key。

**Q：能直接暴露到公网 / 多人同时用吗？**

当前是本地单机试点：只监听 `127.0.0.1`，无 ACL/多用户，Qdrant 是单进程 local 模式。不要改成 `0.0.0.0` 直接暴露公网；如需团队使用，先放在有认证的内网网关/反向代理后，并评估 Qdrant Server 与权限方案。

---

## 9. 验证清单（安装完成后）

- [ ] `.\setup.cmd` 最后显示 `Setup complete.`
- [ ] `.\run.cmd` 输出 `Uvicorn running on http://127.0.0.1:8790`
- [ ] `GET /api/health` 返回 `ok: true`
- [ ] 浏览器能打开 `http://127.0.0.1:8790/`、`/console`、`/assistant`、`/readme`
- [ ] `.\.venv\Scripts\python.exe -m unittest discover -s tests -v` 通过
- [ ] 如需 LLM：`/api/stats` 显示 `llm_configured: true`，在 `/assistant` 提问能看到“本机网关生成”标记和引用
- [ ] `git status` 中不包含 `.env`、`.venv/`、`data/`、轮子缓存目录

更完整的项目设计、API、边界说明见项目根目录的 `README.md`（浏览器访问 http://127.0.0.1:8790/readme）。
