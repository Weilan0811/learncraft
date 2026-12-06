# LearnCraft 配置指南

本指南帮助你完成本地安装、选择模型服务，并按需要启用图片、语音与知识库。命令从仓库根目录执行；示例使用 PowerShell，macOS 和 Linux 可用 `cp` 完成文件复制。

## 1. 安装与基本运行

准备 Python 3.11+、uv、Node.js 22.12+ 和 npm。

```powershell
uv sync
if (!(Test-Path -LiteralPath .env)) {
    Copy-Item .env.example .env
}
```

`.env` 保存本地配置，修改后需要重启后端。先完成下节的文本服务配置，再启动：

```powershell
uv run python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

另开终端，从仓库根目录执行：

```powershell
cd frontend
npm ci
npm run dev
```

| 入口 | 默认地址 |
| --- | --- |
| 工作台 | http://127.0.0.1:5173 |
| 后端接口文档 | http://127.0.0.1:8000/docs |

首次启动会建立数据库并执行现有迁移。在前后端终端分别按 `Ctrl+C` 停止服务。

## 2. 先配置文本服务

将 `.env` 中的模式改为 `real`。示例文件默认的 `stub` 是开发占位模式，不会生成真实内容。

百炼配置：

```dotenv
CONTENT_GENERATOR_PROVIDER_MODE=real
CONTENT_GENERATOR_TEXT_PROVIDER=bailian
CONTENT_GENERATOR_TEXT_MODEL=qwen3.5-flash
CONTENT_GENERATOR_BAILIAN_API_KEY=填写你的百炼Key
```

使用 DeepSeek 时，替换对应字段：

```dotenv
CONTENT_GENERATOR_TEXT_PROVIDER=deepseek
CONTENT_GENERATOR_TEXT_MODEL=deepseek-v4-flash
CONTENT_GENERATOR_DEEPSEEK_API_KEY=填写你的DeepSeekKey
```

模型名需要与你的服务账户可调用的模型一致。全部环境变量及服务地址见根目录 `.env.example`；真实密钥只保存在本地 `.env` 中。

### 请求方式、超时与重试

百炼和 DeepSeek 的文本请求共用 OpenAI SDK（官方 Python 客户端），调用 Chat Completions（聊天补全）接口。后端通过 SSE（服务端事件流）逐段接收回复，收齐正文后再解析 JSON、检查数据结构。思考过程与正文分开处理。

| 配置 | 含义 |
| --- | --- |
| `CONTENT_GENERATOR_REQUEST_TIMEOUT_SECONDS` | 连接、读取等网络操作的超时时间。`.env.example` 填写 120 秒，设置类的默认值为 60 秒。流式读取时限制等待下一段数据的时间，整次生成可以超过这个数值。 |
| `CONTENT_GENERATOR_MAX_RETRIES` | 文本服务的额外请求重试次数，默认 2，即最多尝试 3 次。SDK 自带重试设为 0，统一由项目控制。 |

连接错误、超时及 HTTP 408、409、429、5xx 响应会按重试设置处理，每次重试前逐步增加等待时间，并加入随机间隔。鉴权失败等错误直接返回。JSON 解析或结构检查失败时，文本服务另有一次格式修复调用；工作流的内容规则修复也单独计数，不能用请求重试次数推算整项任务的调用量。

模型向后端返回文本片段，与工作台接收生成进度是两条事件流。工作台按章节完成等事件刷新预览，当前不会逐字显示模型回复。图片和语音仍由各自服务通过 HTTP 请求、轮询及下载完成。

## 3. 各类内容需要哪些服务

| 内容 | 文本 | 图片 | 语音 |
| --- | --- | --- | --- |
| 交互讲义 | 需要 | 基本流程无需配置 | 无需配置 |
| 图文讲义、幻灯片、图文推文 | 需要 | 需要 | 无需配置 |
| 播客 | 需要 | 无需配置 | 需要 |

### 图片

默认图片供应商为 APIMart：

```dotenv
CONTENT_GENERATOR_IMAGE_PROVIDER=apimart
CONTENT_GENERATOR_IMAGE_MODEL=gpt-image-2
CONTENT_GENERATOR_IMAGE_RESOLUTION=1k
CONTENT_GENERATOR_APIMART_API_KEY=填写你的APIMartKey
```

也支持百炼图片服务。选择 `CONTENT_GENERATOR_IMAGE_PROVIDER=bailian` 时，填写相应可用图片模型，并使用 `CONTENT_GENERATOR_BAILIAN_API_KEY`。

### 播客语音

当前使用百炼语音服务：

```dotenv
CONTENT_GENERATOR_TTS_PROVIDER=bailian
CONTENT_GENERATOR_TTS_MODEL=qwen3-tts-flash
CONTENT_GENERATOR_BAILIAN_API_KEY=填写你的百炼Key
CONTENT_GENERATOR_TTS_PERSON1_VOICE=Ethan
CONTENT_GENERATOR_TTS_PERSON2_VOICE=Cherry
CONTENT_GENERATOR_TTS_OUTPUT_FORMAT=mp3
```

文本使用 DeepSeek 时，播客语音仍需要单独提供百炼密钥。完整音频通过 ffmpeg 编码合成，默认使用 `imageio-ffmpeg` 附带的程序；已有系统程序时，可用 `CONTENT_GENERATOR_FFMPEG_BINARY` 指定路径。

## 4. 可选知识库

默认关闭知识库，首次使用交互讲义无需建库。启用后，可使用自己的 UTF-8 Markdown 材料。

先验证关键词检索：

```powershell
New-Item -ItemType Directory -Force knowledge/raw
Copy-Item knowledge/examples/workbench-guide.md knowledge/raw/workbench-guide.md
uv run python -m knowledge.scripts.query "如何重试失败的资源" --method keyword
```

关键词检索不需要向量模型。完整混合检索还需要选择向量服务并建立索引。

**百炼向量服务：** 在建库和后端使用的终端中设置：

```powershell
$env:KB_EMBEDDER = "bailian"
$env:CONTENT_GENERATOR_BAILIAN_API_KEY = "填写你的百炼Key"
```

**本地 BGE-M3：** 安装可选依赖，并指定已有模型目录：

```powershell
uv sync --extra kb-local
$env:KB_EMBEDDER = "bge_m3"
$env:BGE_M3_PATH = "你的BGE-M3模型目录"
```

两种方式任选其一。设置后执行：

```powershell
uv run python -m knowledge.scripts.build_kb --rebuild
uv run python -m knowledge.scripts.query "如何重试失败的资源" --method router
```

再在 `.env` 中加入并重启后端：

```dotenv
CONTENT_GENERATOR_KB_PROVIDER=local
```

`KB_EMBEDDER`、`BGE_M3_PATH` 和 `KB_FILTER_JUNK` 通过启动进程的系统环境读取。独立建库命令也需要自己的凭据环境，不能只依赖后端读取 `.env`。

### 材料范围与更新

| 请求字段 | 检索范围 |
| --- | --- |
| `kb_mode=platform` | 平台知识库，默认模式 |
| `kb_mode=materials_only` | 当前请求的附件 |
| `kb_mode=fused` | 平台材料与附件分别检索后融合 |

附件通过 `attachments: [{filename, content}]` 提交正文，最多 10 份，每份最多 200,000 个字符。仅附件模式无需平台索引。`knowledge_base_ids` 尚未实现多用户库权限管理。

```powershell
uv run python -m knowledge.scripts.ingest --file knowledge/raw/workbench-guide.md
uv run python -m knowledge.scripts.ingest --retract workbench-guide
```

同名导入会替换该文档，撤回会移出索引并保留原文。建库或更新前，停止使用同一 Qdrant 本地目录的后端服务。材料格式、模型路径与维护命令详见[知识库使用说明](../knowledge/README.md)。

## 5. 数据、日志与调用成本

| 配置 | 默认值与用途 |
| --- | --- |
| `CONTENT_GENERATOR_DATABASE_URL` | `sqlite:///storage/tasks.db`，任务、学习事件与生成记录 |
| `CONTENT_GENERATOR_STORAGE_ROOT` | `storage`，产物与资源文件 |
| `CONTENT_GENERATOR_LOG_ROOT` | `storage/logs` |
| `CONTENT_GENERATOR_DEBUG_ROOT` | `storage/debug_workflow`，工作流调试快照 |

上述相对路径以仓库根目录为基准。备份时停止服务，保存数据库与关联资源文件；只保留数据库可能无法恢复图片、音频和导出内容。外部材料和索引也应按实际使用情况保存。

调用量取决于章节数、内容类型、重试和复习次数。启用本地知识库后，大纲前增加一次查询规划；云端向量、图片和语音分别产生对应服务费用。复习生成是一项新任务。

默认章节并发为 3、图片并发为 3、语音并发为 4，可通过 `.env.example` 中对应的并发字段调整。遇到服务商限流时先降低并发；提高并发不会减少总生成量。

章节设置为 `CONTENT_GENERATOR_GENERATION_UNIT_CONCURRENCY`，必须大于或等于 1。它控制每个任务的章节线程池；任何章节完成后，下一个排队章节立即开始。图片与语音服务使用各自并发设置，多个任务也分别运行，调整章节数量时需同时考虑供应商的总调用限制。

恢复操作沿用原任务保存的标准化参数、附件和共享样式。继续失败章节会复用成功阶段；重新生成本章从章节资料查询重新开始。两种操作都使用原任务 ID，收费取决于实际重新执行的模型和素材调用。

文本调用记录包含实际尝试次数、耗时、错误、响应编号和服务商返回的 token 用量。流式请求还记录首段数据时间、首段正文时间、接收片段数量和结束原因。调用记录保存在检索、大纲和章节等任务产物中；指标兼容接口当前返回空列表。服务商未返回用量的请求，需要结合账单核查费用。

互动讲义的讲解 HTML/CSS 未通过规则检查时，失败内容和错误会保存到章节状态，并写入 `CONTENT_GENERATOR_DEBUG_ROOT/<task_id>/render_failures/`，供修复调用使用和排查问题。

### 开发验证

后端测试使用已记录的真实生成样本、真实数据库、文件、渲染器及实际失败输入；外部服务的完整调用由独立验收脚本执行。命令在仓库根目录运行，并设置 `PYTHONPATH=backend;.`（Windows PowerShell）：

```powershell
$env:PYTHONPATH='backend;.'
python -m pytest backend/tests -q
npm --prefix frontend run build
python backend/scripts/export_json_schema.py
python backend/scripts/verify_generation_live.py --env-file .env --workspace storage/quality-verification --types lecture slide_deck interactive_html social_post podcast_script
```

真实验收要求 `.env` 已配置对应服务。验收脚本将数据库和生成文件放在指定目录；为同一目录运行验收时使用同一后端服务，避免启动恢复逻辑把另一进程正在处理的任务标记中断。更多恢复、资源和 HTTP 验收命令见[验收记录](quality-upgrade-verification.md)。

## 6. 常见问题

| 现象 | 检查方法 |
| --- | --- |
| 页面正常，生成内容像固定示例 | 检查模式是否为 `real`，修改后重启后端 |
| 文本生成失败 | 检查所选供应商、模型名、密钥和账户额度 |
| 平台显示请求成功，本地任务却失败 | 查看本地调用记录：网络读取超时、流中断、JSON 解析失败和内容规则错误都可能发生在平台接受请求之后 |
| 正文完成，部分图片或语音失败 | 查看对应资源错误，检查服务配置后单独重试 |
| 推文出现微信资源提示 | 本地预览使用本地资源；发布到微信还需要上传图片并取得微信资源编号，本地预览不等于发布完成 |
| 知识库没有结果 | 检查材料、向量模型、建库状态及检索记录中的空结果或失败原因 |
| Qdrant 目录被占用 | 停止其他读取同一索引目录的进程 |
| 重启后任务显示中断 | 已有预览会保留；多章节任务可主动继续失败章节，或单独重新生成某章 |

更多实现与接口阅读路径见[架构与开发指南](architecture.md)。
