import operator
from typing import Annotated, Literal

from pydantic import Field

from app.core.task import TaskStatus
from app.schemas.base import ContentType, SchemaModel
from app.schemas.elements import ContentElement
from app.schemas.outline import Outline
from app.schemas.observability import GenerationMetric
from app.schemas.request import ContentGenerationRequest
from app.schemas.render import RenderModel
from app.schemas.specs import ContentSpec, ElementRequest, InteractiveHtmlSectionSpec, LectureSection, SlideSpecPage


class RetrievedChunk(SchemaModel):
    id: str
    source_id: str
    source_title: str
    content: str
    score: float = 1.0
    metadata: dict[str, object] = Field(default_factory=dict)


class RetrievalStatus(SchemaModel):
    state: Literal["disabled", "ok", "empty", "failed"] = "disabled"
    chunk_count: int = 0
    message: str = "知识库检索当前已关闭，未使用知识库资料。"


class WorkflowError(SchemaModel):
    stage: str
    code: str
    message: str
    detail: dict[str, object] = Field(default_factory=dict)
    recoverable: bool = True


class WorkflowLogEntry(SchemaModel):
    timestamp: str
    level: Literal["debug", "info", "warning", "error"]
    event: str
    message: str
    task_id: str
    content_type: str
    node: str | None = None
    unit_id: str | None = None
    detail: dict[str, object] = Field(default_factory=dict)


class RenderUnitSnapshot(SchemaModel):
    unit_id: str
    order: int
    content_type: str
    status: Literal["pending", "rendered", "failed"] = "pending"
    render_fragment: dict[str, object] = Field(default_factory=dict)
    updated_at: str | None = None
    errors: list[str] = Field(default_factory=list)


class TaskStreamEvent(SchemaModel):
    event_id: str
    task_id: str
    type: Literal[
        "task_started",
        "outline_ready",
        "unit_started",
        "unit_failed",
        "unit_retry_started",
        "unit_spec_ready",
        "element_ready",
        "unit_render_ready",
        "audio_segment_ready",
        "direct_spec_ready",
        "direct_render_ready",
        "task_completed",
        "task_failed",
        "task_partial_failed",
    ]
    unit_id: str | None = None
    payload: dict[str, object] = Field(default_factory=dict)
    created_at: str


class ElementStatus(SchemaModel):
    element_id: str
    type: Literal["image", "mindmap"]
    status: Literal["pending", "generating", "completed", "failed", "skipped"] = "pending"
    retry_count: int = 0
    error: str | None = None


class UnitGenerationResult(SchemaModel):
    unit_id: str
    status: Literal["pending", "completed", "failed"] = "pending"
    unit_spec: LectureSection | SlideSpecPage | InteractiveHtmlSectionSpec | None = None
    element_requests: dict[str, ElementRequest] = Field(default_factory=dict)
    elements: dict[str, ContentElement] = Field(default_factory=dict)
    validation_report: dict[str, object] | None = None
    errors: list[WorkflowError] = Field(default_factory=list)


UnitStage = Literal["retrieval", "spec", "elements", "render", "publish"]
UnitSpec = LectureSection | SlideSpecPage | InteractiveHtmlSectionSpec
GenerationOperation = Literal["initial_generation", "unit_retry", "unit_regeneration", "finalization_retry", "resource_retry"]


class ValidationIssue(SchemaModel):
    severity: Literal["error", "warning"] = "error"
    path: str | None = None
    message: str
    suggestion: str | None = None


class ValidationReport(SchemaModel):
    issues: list[ValidationIssue] = Field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(issue.severity == "error" for issue in self.issues)


class GenerationContext(SchemaModel):
    request: ContentGenerationRequest
    normalized_request: dict[str, object] = Field(default_factory=dict)
    outline: Outline | None = None
    planning_query_plan: dict[str, object] = Field(default_factory=dict)
    planning_chunks: list[RetrievedChunk] = Field(default_factory=list)
    planning_retrieval_record: dict[str, object] = Field(default_factory=dict)
    retrieval_status: RetrievalStatus = Field(default_factory=RetrievalStatus)
    style_guide: dict[str, object] | None = None


class UnitExecutionState(SchemaModel):
    unit_id: str
    order: int
    status: Literal["pending", "running", "completed", "failed", "interrupted"] = "pending"
    attempt: int = 1
    completed_stage: UnitStage | None = None
    next_stage: UnitStage | None = "retrieval"
    retrieval_context: list[RetrievedChunk] = Field(default_factory=list)
    retrieval_record: dict[str, object] = Field(default_factory=dict)
    unit_spec: UnitSpec | None = None
    spec_validation_report: ValidationReport | None = None
    element_requests: dict[str, ElementRequest] = Field(default_factory=dict)
    elements: dict[str, ContentElement] = Field(default_factory=dict)
    element_status: dict[str, ElementStatus] = Field(default_factory=dict)
    unit_validation_report: ValidationReport | None = None
    render_snapshot: RenderUnitSnapshot | None = None
    render_validation_report: ValidationReport | None = None
    retry_counts: dict[str, int] = Field(default_factory=dict)
    errors: list[WorkflowError] = Field(default_factory=list)


class PublishedUnit(SchemaModel):
    unit_id: str
    order: int
    published_attempt: int
    unit_spec: UnitSpec
    elements: dict[str, ContentElement] = Field(default_factory=dict)
    render_snapshot: RenderUnitSnapshot


class TaskProgress(SchemaModel):
    stage: str = "queued"
    percent: int = 0
    execution_attempt: int = 1
    current_node: str | None = None
    total_units: int | None = None
    completed_units: int | None = None
    failed_units: int | None = None
    active_unit_ids: list[str] = Field(default_factory=list)
    target_units: int = 0
    processed_target_units: int = 0
    resource_summary: dict[str, int] = Field(default_factory=dict)
    total_resources: int | None = None
    completed_resources: int | None = None


class TaskExecution(SchemaModel):
    operation: GenerationOperation = "initial_generation"
    execution_attempt: int = 1
    target_unit_ids: list[str] = Field(default_factory=list)
    target_resource_id: str | None = None
    outline_validation_report: ValidationReport | None = None
    content_validation_report: ValidationReport | None = None
    retry_counts: dict[str, int] = Field(default_factory=dict)
    task_errors: list[WorkflowError] = Field(default_factory=list)


class GenerationInput(SchemaModel):
    request_id: str
    context: GenerationContext


class UnitGenerationInput(GenerationInput):
    unit: UnitExecutionState


class ContentGenerationState(GenerationInput):
    operation: GenerationOperation = "initial_generation"
    execution_attempt: int = 1
    target_unit_ids: list[str] = Field(default_factory=list)
    target_resource_id: str | None = None
    unit_states: dict[str, UnitExecutionState] = Field(default_factory=dict)
    published_units: dict[str, PublishedUnit] = Field(default_factory=dict)
    content_spec: ContentSpec | None = None
    partial_render_model: RenderModel | None = None
    render_model: RenderModel | None = None
    outline_validation_report: ValidationReport | None = None
    content_validation_report: ValidationReport | None = None
    retry_counts: dict[str, int] = Field(default_factory=dict)
    task_errors: list[WorkflowError] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.queued
    current_node: str | None = None
    progress: TaskProgress = Field(default_factory=TaskProgress)
    stream_events: list[TaskStreamEvent] = Field(default_factory=list)
    logs: list[WorkflowLogEntry] = Field(default_factory=list)
    metrics: Annotated[list[GenerationMetric], operator.add] = Field(default_factory=list)
