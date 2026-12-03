# 对外集成契约

系统预留了一套统一的对外集成契约：生成请求可以携带用户、知识库与平台会话上下文，学习结果可以按同一套字段回传。这样它既能独立运行，也能接入已有的学习平台或业务系统。

## 请求头

创建生成任务时可携带，后端写入任务记录：

| Header | 字段 | 用途 |
|---|---|---|
| `X-Platform-Log-Id` | `platform_log_id` | 跨服务日志追踪 |
| `X-Platform-User-Id` | `platform_user_id` | 学习者/教师标识 |
| `X-Platform-Session-Id` | `platform_session_id` | 平台侧学习会话 |

对应表字段位于 `content_generation_task`。学习会话可据此关联到用户或平台会话。

## 输入：知识库

```json
{
  "content_type": "interactive_html",
  "topic": "提示工程中的少样本示例",
  "user_prompt": "面向零基础学员，用 4 个章节讲解……",
  "knowledge_base_ids": ["kb_123"],
  "generation_options": { "difficulty": "introductory", "section_count": 4 }
}
```

- `knowledge_base_ids` 已进入请求契约并持久化。
- 当前本地库由服务配置决定，`knowledge_base_ids` 尚不承担分库授权。通过 `kb_mode` 选择平台库、仅附件或融合检索；通过 `attachments: [{filename, content}]` 传入材料正文。复习请求会保留原材料和检索模式。
- 检索状态通过任务 `progress.knowledge_base` 返回：`used / status / chunk_count / message`。
- 检索未启用时返回 `status="disabled"`、空片段，生成继续；启用后片段以 `RetrievedChunk` 进入状态：

| 字段 | 说明 |
|---|---|
| `id` | 片段 ID |
| `source_id` | 来源文档 ID |
| `source_title` | 来源标题 |
| `content` | 片段正文 |
| `score` | 相关度 |
| `metadata` | 页码、路径等 |

引用通过 `content_generation_reference` 与 `GET /tasks/{id}/references` 对外可见。

## 任务查询与恢复

以下路径以 `/api/content-generation` 为前缀。章节操作适用于 `lecture`（讲义）、`slide_deck`（幻灯片）、`interactive_html`（互动讲义）。

| 方法与路径 | 用途 |
| --- | --- |
| `GET /tasks/{id}` | 任务状态、进度、错误、完整校验报告及导出文件。 |
| `GET /tasks/{id}/preview` | 上次成功的完整预览。 |
| `GET /tasks/{id}/preview/partial` | 最近成功章节组成的局部预览。 |
| `GET /tasks/{id}/units` | 已发布章节列表；原有单章预览、文本、引用查询继续使用原路径。 |
| `GET /tasks/{id}/unit-executions` | 所有大纲章节的当前执行状态，包含未成功发布的失败章节。 |
| `POST /tasks/{id}/units/{unit_id}/retry` | 继续失败或中断章节的 `next_stage`（待执行阶段）。 |
| `POST /tasks/{id}/units/{unit_id}/regenerate` | 清空本章当前尝试，从章节查询重新生成，保留上次成功内容。 |
| `POST /tasks/{id}/finalize/retry` | 复用已完成章节，重试完整组装和校验。 |
| `GET /tasks/{id}/failed-resources` | 失败、缺失和重试中的图片或语音。 |
| `POST /tasks/{id}/resources/{resource_id}/retry` | 仅重新生成指定素材。 |

章节修改接受后返回 HTTP 202（已接受），使用原任务 ID：

```json
{
  "task_id": "task_example",
  "operation": "unit_retry",
  "execution_attempt": 2,
  "target_unit_ids": ["unit_1"],
  "status": "accepted"
}
```

返回 404 表示任务或章节不存在；409 表示该类型不支持章节操作、缺少原生成上下文、大纲未通过校验、章节没有待恢复阶段，或同任务已有操作正在执行。章节、最终组装和素材修改互相排斥；接入方应显示响应中的具体原因。

`unit-executions` 返回各章 `status/attempt/completed_stage/next_stage/errors/validation_issues/published_attempt`，以及 `can_retry/can_regenerate` 和不可操作的原因。`showing_previous_content=true` 表示当前预览使用上次成功内容；顶层 `can_finalize` 表示能否提交最终组装重试。社交文章、播客返回空章节列表，章节修改返回 409；其素材重试保留。

| 状态 | 含义 |
| --- | --- |
| `queued / running` | 等待、执行；恢复执行的百分比重新开始。 |
| `completed` | 完整生成与必要校验通过。 |
| `partial_failed` | 当前仍有未完成的必需章节，成功章节可继续查看。 |
| `failed` | 大纲、整篇生成或最终完整校验失败。 |
| `interrupted` | 服务启动时发现上次执行尚未结束，保留已保存阶段。 |

事件流和轮询遇到任一终止状态均结束等待；恢复后按新的 `execution_attempt` 重新订阅。整篇生成的章节计数为空，播客进度使用实际语音分段数。

`validation_report.issues` 每项包含 `severity/path/message/suggestion`（级别、字段路径、说明、建议）。只有 `error`（错误）影响通过结果，`warning`（警告）保持可见。当前任务错误与历史事件分别查询。

章节修改未完成时，完整预览和已发布章节保留，章节内容导出返回 `status="failed"` 及说明。恢复成功后可重新导出；旧导出记录会清除。资源响应中的 `resource_id` 用于重试，`element_id` 用于关联正文素材，`asset_url` 是当前文件地址。

缺少 `generation_context`（原生成上下文）的历史任务继续提供既有结果与资源操作；章节恢复响应会说明缺少的数据。完整内部状态见[工作流说明](../../backend/docs/content_generation_workflow.md)。

## 输出：学习数据

### 学习事件

平台或前端提交：

```json
{
  "section_id": "unit_2_why_it_works",
  "interaction_id": "unit_2_why_it_works_choice",
  "event_type": "single_choice_answered",
  "payload": {
    "selected_option_ids": ["b"],
    "is_correct": false,
    "time_spent_seconds": 40,
    "confidence": "medium",
    "client_timestamp": "2026-11-10T09:00:00Z"
  }
}
```

事件类型见 [learning-loop.md](../design/learning-loop.md)。

### 学习摘要

`GET /api/interactive-lessons/{lesson_id}/sessions/{session_id}/summary`

平台可直接消费的字段：

- `accuracy`、`completion_rate`、`help_requested_count`、`total_time_spent_seconds`；
- `weak_concepts[]`：概念名、薄弱分值、涉及章节；
- `review_sections[]`：建议复习章节；
- `section_progress[]`：逐章作答与正确率。

### adaptive brief

`POST /api/interactive-lessons/{lesson_id}/sessions/{session_id}/adaptive-brief`

平台可用于：

- 直接创建复习任务（`topic_suggestion` + `focus_prompt` + `suggested_difficulty`）；
- 写入学生画像的“最近薄弱点”；
- 触发平台侧推荐或作业布置。

### 离线讲义

`POST /api/content-generation/tasks/{task_id}/export`，`export_type="html"`，`export_options.session_id` 指定会话，导出的 HTML 含答题记录、对错、参考答案与引用。

## 画像数据扩展

如果希望把学习数据继续写入画像服务，建议使用以下字段结构：

```json
{
  "platform_user_id": "u_123",
  "concept_mastery": {
    "少样本示例": { "score": 0.35, "attempts": 4, "last_seen": "2026-11-10T09:00:00Z" }
  },
  "preferred_difficulty": "introductory",
  "common_mistakes": ["把示例数量等同于效果", "忽略示例格式一致性"],
  "recent_sessions": ["session_fff9c77aac06"]
}
```

建议的写入时机：

1. 会话结束后由摘要聚合；
2. brief 生成后更新“最近薄弱点”；
3. 新任务创建时读取画像，作为 `generation_options` 或 brief 的输入。

## 对接顺序

```mermaid
sequenceDiagram
    participant P as 教育平台
    participant G as 内容生成模块
    participant L as 学习数据
    P->>G: 创建任务（用户、知识库、要求）
    G-->>P: 任务与预览
    P->>L: 学生答题事件
    P->>L: 请求学习摘要
    L-->>P: 薄弱概念 / 复习章节
    P->>G: 创建复习任务（brief）
    P->>P: 回写画像与推荐
```
