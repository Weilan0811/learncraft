from datetime import UTC, datetime
from uuid import uuid4

from app.core.task import TaskStatus
from app.schemas.state import ContentGenerationState, TaskStreamEvent
from app.workflows.nodes.helpers import unit_progress


def finalize_task(state: ContentGenerationState, *, failed: bool = False) -> dict[str, object]:
    status = TaskStatus.failed if failed or state.task_errors else TaskStatus.completed
    if not failed and state.context.outline and any(
        unit.id not in state.unit_states or state.unit_states[unit.id].status != "completed"
        for unit in state.context.outline.units
    ):
        status = TaskStatus.partial_failed
    if state.render_model is None and status == TaskStatus.completed:
        status = TaskStatus.failed
    event = TaskStreamEvent(
        event_id=f"event_{uuid4().hex[:12]}", task_id=state.request_id,
        type={TaskStatus.completed: "task_completed", TaskStatus.failed: "task_failed",
              TaskStatus.partial_failed: "task_partial_failed"}[status],
        payload={"status": status, "errors": [error.message for error in state.task_errors]},
        created_at=datetime.now(UTC).isoformat(),
    )
    return {
        "status": status, "stream_events": [*state.stream_events, event], "current_node": "finalize_task",
        "progress": unit_progress(state, status.value, percent=100, current_node="finalize_task"),
    }


def fail_task(state: ContentGenerationState) -> dict[str, object]:
    return finalize_task(state, failed=True)
