# 内容生成、并发与恢复

一次任务保存原始请求、每章执行进度和上次成功内容。章节失败后，其他章节继续生成；用户可以在同一个任务中继续失败阶段，也可以重新生成指定章节。

## 1. LangGraph 主图

以下节点名称与 `app/workflows/content_generation_graph.py` 一致。图内共 13 个业务节点，条件判断直接连接后续节点。

```mermaid
flowchart TD
    START([开始]) --> normalize_request[normalize_request<br/>标准化请求]
    normalize_request --> retrieve_for_planning[retrieve_for_planning<br/>准备规划资料]
    retrieve_for_planning --> mode{生成方式}
    mode -->|社交文章、播客| generate_direct_content[generate_direct_content<br/>生成完整规格和专用素材]
    generate_direct_content --> validate_direct_content[validate_direct_content<br/>专用内容校验]
    validate_direct_content -->|通过| render_direct_content[render_direct_content<br/>生成完整预览]
    validate_direct_content -->|失败| fail_task[fail_task<br/>记录整任务失败]
    render_direct_content --> finalize_task[finalize_task<br/>计算任务结果]
    mode -->|讲义、幻灯片、互动讲义| plan_outline[plan_outline<br/>生成大纲]
    plan_outline --> validate_outline[validate_outline<br/>校验大纲]
    validate_outline -->|首次未通过| repair_outline[repair_outline<br/>修复大纲]
    repair_outline --> validate_outline
    validate_outline -->|仍未通过| fail_task
    validate_outline -->|通过| initialize_units[initialize_units<br/>初始化章节与共享样式]
    initialize_units --> generate_units_parallel[generate_units_parallel<br/>连续调度章节执行器]
    generate_units_parallel --> finalize_units[finalize_units<br/>组装、完整校验、计算结果]
    finalize_units --> END([结束])
    finalize_task --> END
    fail_task --> END
```

社交文章内部保留文章规划、正文、配图和微信文章转换；播客内部保留对话脚本、角色音色、分段语音和音频组装。两类内容不创建大纲章节状态。

大纲检查章节数量、顺序、类型、检索查询和引用编号。引用应使用真正支持该章内容的资料；没有可用资料时，章节引用可以为空。`metadata.insufficient_knowledge` 可以记录资料缺口，缺口本身不导致大纲失败，其他结构与规则检查仍需通过。

## 2. 一章如何执行

`parallel_units.process_unit_pipeline` 是初次生成、继续失败章节和重新生成章节共同使用的执行器。

```mermaid
flowchart TD
    LOAD[读取本章 next_stage] --> retrieval[retrieval：查询章节资料]
    retrieval --> spec[spec：生成并校验正文规格]
    spec --> elements[elements：生成素材并校验章节]
    elements --> render[render：生成并校验章节预览]
    render --> publish[publish：发布完整章节]
    publish --> SAVE[保存 PublishedUnit 和章节查询产物]
    retrieval -.阶段失败.-> FAILED[保存已有数据和失败阶段]
    spec -.阶段失败.-> FAILED
    elements -.阶段失败.-> FAILED
    render -.阶段失败.-> FAILED
    FAILED --> RETRY[用户继续本章]
    RETRY --> LOAD
```

图中顺序表示完整执行路径。继续执行直接进入 `next_stage` 指定的位置。例如 `completed_stage="elements"`、`next_stage="render"` 表示正文和素材已保存，继续执行仅重新生成页面及后续结果。

每个阶段成功或失败后保存本章状态；素材逐项保存。有效素材复用，失败素材可以通过资源接口重新生成。章节规格规则修复最多一次，互动页面规则修复最多一次。

文本服务通过 OpenAI SDK 流式接收回复，由项目统一处理网络重试，SDK 自带重试关闭。默认额外重试 2 次。互动页面渲染遇到 `LLMRequestError` 时，章节执行器直接记录本章失败，用户可以继续失败阶段。结构化解析失败时的格式修复与工作流规则修复分别计数，详见[配置指南](../../docs/configuration.md#请求方式超时与重试)。

互动讲义的讲解 HTML/CSS 未通过规则检查时，`unit.render_snapshot` 保存失败内容，调试目录的 `<task_id>/render_failures/` 保存原始结果与错误。页面修复复用 `interactive_html_unit_render.md` 提示词，通过 `repair_context` 传入错误和已有失败讲解，修复后再次检查。

`allow_fallback`（允许替代内容）控制章节规格和互动页面的规则修复失败后的替代分支，替代内容也经过校验。互动页面的 `LLMRequestError` 会直接返回章节失败，当前不会进入该替代分支。图片失败时保留可见占位，失败资源仍列出具体原因和重试入口。

互动章节顺序来自大纲 `order`，所有局部和最终预览按这个顺序组装。幻灯片主题与互动讲义共享样式在章节执行前确定。

## 3. 连续有限并发

每次章节执行建立一个 `ThreadPoolExecutor`（线程池），`max_workers` 等于章节并发配置。所有目标章节一次提交进入队列，通过 `as_completed` 按完成情况接收结果；任意工作线程空闲后立即处理排队章节。

例如并发为 3，第 2 章先完成，第 4 章立即开始，第 1、3 章可以继续运行。并发上限作用于本次任务的章节执行器；多个任务和图片、语音请求各自有独立的并发设置。

工作线程只复制本章 `UnitExecutionState`，共享上下文在本次执行期间只读。工作线程使用独立数据库会话保存本章；主线程接收完成结果、更新局部预览与摘要。最终组装复用已校验的章节渲染片段，不会再次生成章节正文或转换章节。

## 4. 完整 State（工作流状态）

Python 定义位于 `app/schemas/state.py`。完整机器结构可运行 `python backend/scripts/export_json_schema.py` 生成，入口为 `backend/schema_exports/ContentGenerationState.schema.json`。

```mermaid
classDiagram
    ContentGenerationState *-- GenerationContext : context
    ContentGenerationState *-- UnitExecutionState : unit_states 按章节 ID 索引
    ContentGenerationState *-- PublishedUnit : published_units 按章节 ID 索引
    ContentGenerationState *-- TaskProgress : progress
    UnitExecutionState *-- RenderUnitSnapshot : render_snapshot
    PublishedUnit *-- RenderUnitSnapshot : render_snapshot
    class ContentGenerationState {
        string request_id
        string operation
        int execution_attempt
        list target_unit_ids
        string target_resource_id
        ContentSpec content_spec
        RenderModel partial_render_model
        RenderModel render_model
        ValidationReport outline_validation_report
        ValidationReport content_validation_report
        dict retry_counts
        list task_errors
        TaskStatus status
        string current_node
        list stream_events
        list logs
        list metrics
    }
    class GenerationContext {
        ContentGenerationRequest request
        dict normalized_request
        Outline outline
        dict planning_query_plan
        list planning_chunks
        dict planning_retrieval_record
        RetrievalStatus retrieval_status
        dict style_guide
    }
    class UnitExecutionState {
        string unit_id
        int order
        string status
        int attempt
        UnitStage completed_stage
        UnitStage next_stage
        list retrieval_context
        dict retrieval_record
        UnitSpec unit_spec
        ValidationReport spec_validation_report
        dict element_requests
        dict elements
        dict element_status
        ValidationReport unit_validation_report
        ValidationReport render_validation_report
        dict retry_counts
        list errors
    }
    class PublishedUnit {
        string unit_id
        int order
        int published_attempt
        UnitSpec unit_spec
        dict elements
    }
```

字段职责：

| 字段或类型 | 内容与规则 |
| --- | --- |
| `context.request` | 原始请求，保留系统提示、附件、知识库模式和显式参数记录。 |
| `context.normalized_request` | 本任务实际使用的参数。恢复沿用该值。 |
| `operation` | `initial_generation` 初次生成、`unit_retry` 继续本章、`unit_regeneration` 重新生成本章、`finalization_retry` 重试最终组装、`resource_retry` 素材重试。 |
| `execution_attempt` | 原任务每次人工执行的编号；新执行进度从零开始。 |
| `unit_states` | 当前尝试的完整中间状态，包含未成功发布的章节。 |
| `published_units` | 每章上次完整成功的结果；新的尝试成功后才替换。 |
| `UnitExecutionState.status` | `pending / running / completed / failed / interrupted`，分别为等待、执行、完成、失败、中断。 |
| `attempt` 与 `published_attempt` | 当前尝试编号和已发布编号；不同表示页面使用上次成功内容。人工继续执行也增加尝试编号，并保留可复用的阶段数据。 |
| `ValidationReport` | `issues` 中每条保留 `severity/path/message/suggestion`，即级别、字段路径、说明、建议。`passed` 由有无错误计算，警告不导致失败。 |
| `WorkflowError` | `stage/code/message/detail/recoverable`，用于定位实际未解决的错误。历史日志保留，但不参与当前成功判断。 |
| `TaskProgress` | 阶段、百分比、执行编号、当前节点、章节计数、活动章节、目标章节处理计数、资源摘要与资源计数。整篇生成的章节计数为空。 |
| `RenderUnitSnapshot` | 章节 ID、大纲顺序、内容类型、渲染状态、渲染片段、更新时间、错误。 |
| `GenerationInput / UnitGenerationInput` | 生成器读取固定上下文；章节生成器额外接收本章状态。 |

`TaskExecution` 是任务执行字段的持久化结构，保存操作、执行编号、目标、任务级报告和错误。它与章节状态、共享上下文分别保存。

### 五类内容的联合类型

| 内容 | `content_spec` | `render_model / partial_render_model` | 章节数据与专用数据 |
| --- | --- | --- | --- |
| 讲义 | `LectureSpec` | `LectureRenderModel` | 章节规格 `LectureSection`；图片等素材。 |
| 幻灯片 | `SlideDeckSpec` | `SlideRenderModel` | 章节规格 `SlideSpecPage`；页面元素、主题及图片。 |
| 互动讲义 | `InteractiveHtmlSpec` | `InteractiveHtmlRenderModel` | 章节规格 `InteractiveHtmlSectionSpec`；教学顺序、互动、HTML/CSS、清单与共享样式。 |
| 社交文章 | `SocialPostSpec` | `SocialPostRenderModel` | 章节字典为空；文章草稿、图片槽位、文章 JSON、HTML 和导出数据保留。 |
| 播客 | `PodcastSpec` | `PodcastRenderModel` | 章节字典为空；对话、音色、分段音频、音频清单和完整音频保留。 |

## 5. 保存与恢复

项目使用现有 SQLModel 任务表和产物表保存业务状态。LangGraph 编译时没有配置检查点存储器；恢复由任务仓库读取业务状态，调用同一个章节执行器完成。

| 产物类型 | 保存内容 |
| --- | --- |
| `generation_context` | 原请求、标准化参数、大纲、共享资料与样式。 |
| `task_execution` | 当前操作、执行编号、目标、任务级报告与错误。 |
| `unit_state` | 单章执行状态，每阶段及每项素材更新。 |
| `published_unit` | 单章上次完整成功的规格、素材与渲染快照。 |
| `unit_spec / unit_render` | 已发布章节的查询数据，和发布操作在同一事务内更新。 |
| `content_spec / partial_render / final_render` | 完整内容规格、局部预览与最终预览。 |

相同产物直接比较内容；内容未改变时保持版本和更新时间。主图保存任务摘要时不覆盖工作线程已经保存的章节状态。数据库提交完成后再发布展示事件。JSON 调试文件用于排查问题，恢复从数据库读取。

服务启动时将未完成任务和执行中的章节标记为 `interrupted`（中断）。已保存阶段继续保留，用户主动提交恢复后才再次调用收费服务。

## 6. 任务结果和用户操作

| 任务状态 | 含义与后续操作 |
| --- | --- |
| `completed` | 所需章节和完整校验通过，或整篇路径成功；可以预览、导出或重新生成指定章节。失败图片占位仍通过资源列表展示。 |
| `partial_failed` | 当前必需章节仍有失败或未完成；查看成功内容，继续失败章节，或重新生成指定章节。 |
| `failed` | 大纲、整篇生成或最终完整校验失败；有效章节都存在时，可重试最终组装。 |
| `interrupted` | 生成进程中断；读取已保存章节阶段后主动继续。 |
| `queued / running` | 等待或执行；同任务暂时不能提交其他修改操作。 |

章节尝试失败时，已有成功章节和上次完整预览保留。当前局部预览使用每章最近成功发布的结果，章节面板明确指出旧内容；当前任务未完成时，三类章节内容禁止新导出。新完整规格和预览仅在最终校验成功后替换。

章节恢复、重新生成、最终组装重试、素材重试共用数据库的同任务操作资格检查；重复请求返回 409。资源重试成功会同步章节执行状态、已发布章节、查询数据及预览，重新计算任务结果，并清除过期导出记录。历史章节尝试的失败资源在新版本发布后退出当前列表。

素材物理文件包含章节尝试编号或资源重试编号；重新生成失败不会覆盖旧图片、音频。逻辑素材 ID 保持稳定，用来关联正文引用和页面。

互动讲义发布重新生成的章节后，预览元数据记录 `regenerated_units`（重新生成章节编号）。前端据此创建新的学习会话并清除当前页面完成标记，旧学习事件保留在原会话中。初次生成时逐章显示内容不会重复创建会话。

完整接口和响应规则见项目级 [对外集成契约](../../docs/reference/platform-contract.md)，实际验收见 [质量升级验收记录](../../docs/quality-upgrade-verification.md)。
