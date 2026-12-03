from datetime import UTC, datetime
from uuid import uuid4

from sqlmodel import Session

from app.core.provider_config import redact_secrets
from app.core.debug_artifacts import WorkflowDebugArtifacts
from app.core.task import TaskStatus
from app.models.content_generation_task import ContentGenerationTask
from app.schemas.outline import Outline
from app.schemas.recovery import UnitExecutionsResponse, UnitExecutionView, UnitRecoveryResponse
from app.schemas.state import GenerationContext, TaskExecution, TaskProgress, TaskStreamEvent, UnitExecutionState, WorkflowError
from app.services.artifact_repository import ArtifactRepository
from app.services.asset_repository import AssetRepository
from app.services.task_repository import claim_task_mutation, now_utc
from app.workflows.finalization import finalize_units
from app.workflows.parallel_units import generate_units_parallel


CHAPTER_CONTENT_TYPES = {"lecture", "slide_deck", "interactive_html"}


class RecoveryNotFound(LookupError):
    pass


class RecoveryConflict(RuntimeError):
    pass


def _context_reason(task, context, execution):
    if task.content_type not in CHAPTER_CONTENT_TYPES:
        return "该内容类型使用素材重试，不支持章节操作。"
    if context is None or context.outline is None:
        return "缺少原始生成上下文，请创建新任务。"
    if execution is None or execution.outline_validation_report is None or not execution.outline_validation_report.passed:
        return "原大纲尚未通过校验，请创建新任务。"
    return None


def _retry_reason(unit):
    if unit is None or unit.status not in {"failed", "interrupted"} or unit.next_stage is None:
        return "该章节没有可恢复的失败阶段。"
    return None


def _finalization_reason(context, units, published):
    if context is None or context.outline is None or not context.outline.units:
        return "没有可用于组装的章节。"
    if any(item.id not in units or units[item.id].status != "completed" or item.id not in published
           for item in context.outline.units):
        return "请先完成所有章节，再重试最终组装。"
    return None


def get_executions(repository, task_id: str) -> UnitExecutionsResponse:
    task = repository.get_task(task_id)
    if task is None:
        raise RecoveryNotFound("任务不存在。")
    context = repository.get_generation_context(task_id)
    execution = repository.get_task_execution(task_id)
    units = repository.get_unit_executions(task_id)
    published = repository.get_published_units(task_id)
    reason = _context_reason(task, context, execution)
    if task.status in {TaskStatus.queued, TaskStatus.running}:
        reason = "该任务正在执行，请稍后再试。"
    with Session(repository.engine) as session:
        if AssetRepository(session).count_retrying(task_id):
            reason = "该任务正在重试素材，请稍后再试。"
    outline = context.outline if context else None
    if outline is None:
        artifact = repository.get_latest_artifact(task_id, "outline")
        outline = Outline.model_validate(artifact.payload) if artifact else None
    views = []
    for item in sorted(outline.units, key=lambda item: item.order) if outline else []:
        unit = units.get(item.id)
        previous = published.get(item.id)
        previous_available = previous is not None or repository.get_latest_artifact(task_id, "unit_render", item.id) is not None
        retry_reason = reason or _retry_reason(unit)
        views.append(UnitExecutionView(
            unit_id=item.id, title=item.title, order=item.order, status=unit.status if unit else "unavailable",
            attempt=unit.attempt if unit else None, completed_stage=unit.completed_stage if unit else None,
            next_stage=unit.next_stage if unit else None, errors=unit.errors if unit else [],
            validation_issues=[issue for report in [unit.spec_validation_report, unit.unit_validation_report, unit.render_validation_report]
                               if report for issue in report.issues] if unit else [],
            published_attempt=previous.published_attempt if previous else None,
            previous_content_available=previous_available,
            showing_previous_content=bool(previous and unit and previous.published_attempt != unit.attempt),
            can_retry=retry_reason is None, can_regenerate=reason is None,
            retry_blocked_reason=retry_reason, regenerate_blocked_reason=reason,
        ))
    finalization_reason = reason or _finalization_reason(context, units, published)
    return UnitExecutionsResponse(task_id=task_id, units=views, can_finalize=finalization_reason is None,
                                  finalization_blocked_reason=finalization_reason)


def submit_operation(repository, event_store, task_id: str, operation: str, unit_id: str | None = None) -> UnitRecoveryResponse:
    with Session(repository.engine) as session:
        task = session.get(ContentGenerationTask, task_id)
        if task is None:
            raise RecoveryNotFound("任务不存在。")
        if not claim_task_mutation(session, task_id, status=TaskStatus.running):
            raise RecoveryConflict("该任务已有操作正在执行，请稍后再试。")
        artifacts = ArtifactRepository(session)
        context_artifact = artifacts.get_latest_artifact(task_id, "generation_context")
        execution_artifact = artifacts.get_latest_artifact(task_id, "task_execution")
        context = GenerationContext.model_validate(context_artifact.payload) if context_artifact else None
        execution = TaskExecution.model_validate(execution_artifact.payload) if execution_artifact else None
        # 资格已经在事务内取得，这里检查原输入是否支持本次操作。
        reason = _context_reason(task, context, execution)
        if reason:
            raise RecoveryConflict(reason)
        previous_counts = {}
        previous_errors = []
        if unit_id is not None:
            item = next((item for item in context.outline.units if item.id == unit_id), None)
            if item is None:
                raise RecoveryNotFound("章节不存在。")
            artifact = artifacts.get_latest_artifact(task_id, "unit_state", unit_id)
            previous = UnitExecutionState.model_validate(artifact.payload) if artifact else None
            if operation == "unit_retry":
                reason = _retry_reason(previous)
                if reason:
                    raise RecoveryConflict(reason)
                unit = previous.model_copy(deep=True)
            else:
                unit = UnitExecutionState(unit_id=unit_id, order=item.order)
            if previous:
                previous_counts = previous.retry_counts
                previous_errors = [error.model_dump(mode="json") for error in previous.errors]
            unit.attempt = previous.attempt + 1 if previous else 1
            unit.status, unit.retry_counts, unit.errors = "pending", {}, []
            artifacts.upsert_artifact(task_id, "unit_state", unit.model_dump(mode="json"), unit_id=unit_id)
            target_ids = [unit_id]
        else:
            units = repository.get_unit_executions(task_id)
            published = repository.get_published_units(task_id)
            reason = _finalization_reason(context, units, published)
            if reason:
                raise RecoveryConflict(reason)
            target_ids = []
        execution.operation = operation
        execution.execution_attempt += 1
        execution.target_unit_ids = target_ids
        execution.target_resource_id = None
        execution.task_errors, execution.retry_counts = [], {}
        execution.content_validation_report = None
        artifacts.upsert_artifact(task_id, "task_execution", execution.model_dump(mode="json"))
        progress = TaskProgress(stage="queued", execution_attempt=execution.execution_attempt,
                                total_units=len(context.outline.units), target_units=len(target_ids)).model_dump(mode="json")
        progress["knowledge_base"] = (task.progress or {}).get("knowledge_base", {})
        task.progress, task.status, task.error_message = progress, TaskStatus.running, None
        task.started_at, task.completed_at, task.updated_at = now_utc(), None, now_utc()
        session.add(task)
        session.commit()
    event_store.save_events(task_id, [TaskStreamEvent(
        event_id=f"event_{uuid4().hex[:12]}", task_id=task_id,
        type="unit_retry_started" if unit_id else "task_started", unit_id=unit_id,
        created_at=datetime.now(UTC).isoformat(), payload={"operation": operation,
            "execution_attempt": execution.execution_attempt, "previous_retry_counts": previous_counts,
            "previous_errors": previous_errors},
    )])
    return UnitRecoveryResponse(task_id=task_id, operation=operation,
                                execution_attempt=execution.execution_attempt, target_unit_ids=target_ids)


def execute_operation(repository, event_store, task_id: str) -> None:
    state = repository.load_state(task_id)

    def save_snapshot(task_id, snapshot):
        repository.save_unit_snapshot(task_id, snapshot)
        event_store.save_events(task_id, snapshot.stream_events)

    try:
        if state.operation != "finalization_retry":
            state = state.model_copy(update=generate_units_parallel(state, config={"configurable": {
                "persist_unit_execution": repository.save_unit_execution, "persist_unit_snapshot": save_snapshot,
            }}))
        state = state.model_copy(update=finalize_units(state))
        repository.save_state(task_id, state)
        WorkflowDebugArtifacts(task_id).write_state_artifacts(state.model_dump(mode="python"))
        event_store.save_events(task_id, state.stream_events)
    except Exception as exc:
        execution = repository.get_task_execution(task_id)
        execution.task_errors.append(WorkflowError(stage="unit_recovery", code=type(exc).__name__, message=redact_secrets(str(exc))))
        repository.save_task_execution(task_id, execution)
        repository.update_task(task_id, status=TaskStatus.failed, errors=[redact_secrets(str(exc))],
                               progress=TaskProgress(stage="failed", percent=100,
                                                     execution_attempt=execution.execution_attempt).model_dump(mode="json"))
        event_store.save_events(task_id, [TaskStreamEvent(
            event_id=f"event_{uuid4().hex[:12]}", task_id=task_id, type="task_failed",
            created_at=datetime.now(UTC).isoformat(), payload={"errors": [redact_secrets(str(exc))]},
        )])
