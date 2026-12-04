import json
import time
from collections.abc import Iterator

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from app.core.task import TaskStatus, TERMINAL_TASK_STATUSES
from app.schemas.artifacts import (
    ContentArtifactDetailResponse,
    ContentArtifactListResponse,
    GenerationMetricListResponse,
    ReferenceChunksResponse,
)
from app.schemas.base import ContentType
from app.schemas.export import ExportRequest, ExportResult
from app.schemas.request import ContentGenerationRequest
from app.schemas.resources import FailedResourceListResponse, ResourceRetryResponse
from app.schemas.task import PartialPreviewResponse, TaskEventsResponse, TaskListResponse, TaskResult, TaskUnitsResponse, UnitPreviewResponse, UnitTextResponse, PreviewResponse
from app.services import resource_retry_service as resources
from app.services import unit_recovery_service as recovery
from app.schemas.recovery import UnitExecutionsResponse, UnitRecoveryResponse
from app.services.task_service import InMemoryTaskService


router = APIRouter()
task_service = InMemoryTaskService()


@router.post("/tasks", response_model=TaskResult, status_code=status.HTTP_201_CREATED)
def create_content_generation_task(
    request: ContentGenerationRequest,
    background_tasks: BackgroundTasks,
    x_platform_log_id: str | None = Header(default=None, alias="X-Platform-Log-Id"),
    x_platform_user_id: str | None = Header(default=None, alias="X-Platform-User-Id"),
    x_platform_session_id: str | None = Header(default=None, alias="X-Platform-Session-Id"),
) -> TaskResult:
    # TODO(MVP-task): Replace the synchronous in-memory task execution with an
    # async task runner so queued/running/completed states reflect real progress.
    task = task_service.create_task(
        request,
        platform_context={
            "platform_log_id": x_platform_log_id,
            "platform_user_id": x_platform_user_id,
            "platform_session_id": x_platform_session_id,
        },
    )
    background_tasks.add_task(task_service.run_task, task.task_id)
    return task


@router.get("/tasks", response_model=TaskListResponse)
def list_content_generation_tasks(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    content_type: ContentType | None = Query(default=None),
    task_status: TaskStatus | None = Query(default=None, alias="status"),
) -> TaskListResponse:
    return task_service.list_tasks(
        page=page,
        page_size=page_size,
        content_type=str(content_type) if content_type else None,
        status=str(task_status) if task_status else None,
    )


@router.get("/tasks/{task_id}", response_model=TaskResult)
def get_content_generation_task(task_id: str) -> TaskResult:
    # TODO(MVP-task): Return node-level progress once workflow execution becomes
    # asynchronous: retrieving, planning, generating, and rendering.
    task = task_service.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return task


@router.get("/tasks/{task_id}/preview", response_model=PreviewResponse)
def get_content_generation_preview(task_id: str) -> PreviewResponse:
    # TODO(MVP-preview): Serve persisted render_model snapshots so previews are
    # repeatable after process restart and can support user editing/regeneration.
    preview = task_service.get_preview(task_id)
    if preview is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task preview not found")
    return preview


@router.get("/tasks/{task_id}/events", response_model=TaskEventsResponse)
def get_content_generation_events(task_id: str) -> TaskEventsResponse:
    events = task_service.get_events(task_id)
    if events is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return events


@router.get("/tasks/{task_id}/failed-resources", response_model=FailedResourceListResponse)
def list_failed_resources(task_id: str) -> FailedResourceListResponse:
    response = resources.list_failed_resources(task_service.repository, task_id)
    if response is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return response


@router.post(
    "/tasks/{task_id}/resources/{resource_id}/retry",
    response_model=ResourceRetryResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_task_resource(
    task_id: str,
    resource_id: str,
    background_tasks: BackgroundTasks,
) -> ResourceRetryResponse:
    try:
        response = resources.submit_retry(task_service.repository, task_id, resource_id)
    except resources.ResourceNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except (resources.RetryNotAllowed, resources.RetryConflict) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    background_tasks.add_task(resources.execute_retry, task_service.repository, task_id, resource_id)
    return response


@router.get("/tasks/{task_id}/preview/partial", response_model=PartialPreviewResponse)
def get_content_generation_partial_preview(task_id: str) -> PartialPreviewResponse:
    preview = task_service.get_partial_preview(task_id)
    if preview is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task partial preview not found")
    return preview


@router.get("/tasks/{task_id}/units", response_model=TaskUnitsResponse)
def get_content_generation_units(task_id: str) -> TaskUnitsResponse:
    units = task_service.get_units(task_id)
    if units is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return units


@router.get("/tasks/{task_id}/unit-executions", response_model=UnitExecutionsResponse)
def get_unit_executions(task_id: str) -> UnitExecutionsResponse:
    try:
        return recovery.get_executions(task_service.repository, task_id)
    except recovery.RecoveryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _submit_recovery(task_id: str, operation: str, background_tasks: BackgroundTasks, unit_id: str | None = None):
    try:
        response = recovery.submit_operation(task_service.repository, task_service.event_store, task_id, operation, unit_id)
    except recovery.RecoveryNotFound as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except recovery.RecoveryConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    background_tasks.add_task(recovery.execute_operation, task_service.repository, task_service.event_store, task_id)
    return response


@router.post("/tasks/{task_id}/units/{unit_id}/retry", response_model=UnitRecoveryResponse, status_code=202)
def retry_unit(task_id: str, unit_id: str, background_tasks: BackgroundTasks) -> UnitRecoveryResponse:
    return _submit_recovery(task_id, "unit_retry", background_tasks, unit_id)


@router.post("/tasks/{task_id}/units/{unit_id}/regenerate", response_model=UnitRecoveryResponse, status_code=202)
def regenerate_unit(task_id: str, unit_id: str, background_tasks: BackgroundTasks) -> UnitRecoveryResponse:
    return _submit_recovery(task_id, "unit_regeneration", background_tasks, unit_id)


@router.post("/tasks/{task_id}/finalize/retry", response_model=UnitRecoveryResponse, status_code=202)
def retry_finalization(task_id: str, background_tasks: BackgroundTasks) -> UnitRecoveryResponse:
    return _submit_recovery(task_id, "finalization_retry", background_tasks)


@router.get("/tasks/{task_id}/artifacts", response_model=ContentArtifactListResponse)
def list_content_generation_artifacts(task_id: str) -> ContentArtifactListResponse:
    artifacts = task_service.list_artifacts(task_id)
    if artifacts is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return artifacts


@router.get("/tasks/{task_id}/artifacts/{artifact_id}", response_model=ContentArtifactDetailResponse)
def get_content_generation_artifact(task_id: str, artifact_id: str) -> ContentArtifactDetailResponse:
    artifact = task_service.get_artifact(task_id, artifact_id)
    if artifact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task artifact not found")
    return artifact


@router.get("/tasks/{task_id}/outline", response_model=ContentArtifactDetailResponse)
def get_content_generation_outline(task_id: str) -> ContentArtifactDetailResponse:
    outline = task_service.get_outline_artifact(task_id)
    if outline is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task outline not found")
    return outline


@router.get("/tasks/{task_id}/references", response_model=ReferenceChunksResponse)
def list_content_generation_references(
    task_id: str,
    stage: str | None = Query(default="planning"),
) -> ReferenceChunksResponse:
    references = task_service.list_references(task_id, stage=stage, unit_id=None)
    if references is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return references


@router.get("/tasks/{task_id}/units/{unit_id}/references", response_model=ReferenceChunksResponse)
def list_content_generation_unit_references(task_id: str, unit_id: str) -> ReferenceChunksResponse:
    references = task_service.list_references(task_id, stage="unit_spec", unit_id=unit_id)
    if references is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task unit references not found")
    return references


@router.get("/tasks/{task_id}/metrics", response_model=GenerationMetricListResponse)
def list_content_generation_metrics(task_id: str) -> GenerationMetricListResponse:
    metrics = task_service.list_metrics(task_id)
    if metrics is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return metrics


@router.get("/tasks/{task_id}/units/{unit_id}/preview", response_model=UnitPreviewResponse)
def get_content_generation_unit_preview(task_id: str, unit_id: str) -> UnitPreviewResponse:
    preview = task_service.get_unit_preview(task_id, unit_id)
    if preview is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task unit preview not found")
    return preview


@router.get("/tasks/{task_id}/units/{unit_id}/text", response_model=UnitTextResponse)
def get_content_generation_unit_text(task_id: str, unit_id: str) -> UnitTextResponse:
    unit_text = task_service.get_unit_text(task_id, unit_id)
    if unit_text is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task unit text not found")
    return unit_text


@router.post("/tasks/{task_id}/export", response_model=ExportResult)
def export_content_generation_task(task_id: str, request: ExportRequest) -> ExportResult:
    # TODO(MVP-export): Route export_type to real PDF/Slide JSON exporters and
    # return downloadable storage URLs instead of placeholder asset paths.
    export_result = task_service.export_task(task_id, request)
    if export_result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    return export_result


@router.get("/tasks/{task_id}/events/stream")
def stream_content_generation_task(task_id: str) -> StreamingResponse:
    """Server-Sent Events stream of lightweight task progress snapshots.

    Each frame carries only status/progress/counters so the frontend can
    react within ~600ms instead of blind-polling at 1.2s. Heavy payloads
    (units, partial preview) are still fetched through the regular
    endpoints when the counters change.
    """

    def _frame(payload: dict[str, object]) -> str:
        return f"data: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"

    def event_source() -> Iterator[str]:
        last_signature: tuple[object, ...] | None = None
        idle_ticks = 0
        deadline = time.monotonic() + 3600
        while True:
            task = task_service.get_task(task_id)
            if task is None:
                yield _frame({"task_id": task_id, "missing": True, "done": True})
                return
            units = task_service.get_units(task_id)
            events = task_service.get_events(task_id)
            units_count = len(units.units) if units else 0
            events_count = len(events.events) if events else 0
            progress = task.progress or {}
            terminal = task.status in TERMINAL_TASK_STATUSES
            signature = (
                str(task.status),
                json.dumps(progress, sort_keys=True, default=str),
                units_count,
                events_count,
            )
            if signature != last_signature:
                last_signature = signature
                idle_ticks = 0
                yield _frame(
                    {
                        "task_id": task_id,
                        "status": str(task.status),
                        "progress": progress,
                        "current_node": task.current_node,
                        "errors": task.errors,
                        "units_count": units_count,
                        "events_count": events_count,
                        "done": terminal,
                    }
                )
            else:
                idle_ticks += 1
                if idle_ticks % 15 == 0:
                    yield ": keep-alive\n\n"
            if terminal or time.monotonic() > deadline:
                return
            time.sleep(0.6)

    return StreamingResponse(
        event_source(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )
