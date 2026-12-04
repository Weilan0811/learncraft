from functools import lru_cache
from datetime import UTC, datetime
from collections.abc import Callable
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from app.core.debug_artifacts import WorkflowDebugArtifacts
from app.core.logging import append_workflow_log
from app.core.task import TaskStatus, TERMINAL_TASK_STATUSES
from app.core.telemetry import build_node_metric, drain_provider_metrics, monotonic_ms
from app.schemas.request import ContentGenerationRequest
from app.schemas.state import ContentGenerationState, GenerationContext, TaskStreamEvent
from app.workflows.nodes.helpers import build_progress
from app.workflows.nodes.finalizer_node import fail_task, finalize_task
from app.workflows.nodes.direct_content_node import (
    generate_direct_content,
    render_direct_content,
    route_after_direct_validation,
    validate_direct_content,
)
from app.workflows.nodes.generation_mode_node import route_generation_mode_choice
from app.workflows.nodes.normalize_request_node import normalize_request
from app.workflows.nodes.planner_node import plan_outline
from app.workflows.nodes.outline_repair_node import repair_outline
from app.workflows.nodes.retriever_node import retrieve_for_planning
from app.workflows.nodes.unit_loop_node import initialize_units
from app.workflows.parallel_units import generate_units_parallel
from app.workflows.finalization import finalize_units
from app.workflows.nodes.validator_node import route_after_outline_validation, validate_outline


def run_content_generation(
    request: ContentGenerationRequest,
    request_id: str | None = None,
) -> ContentGenerationState:
    """Run the synchronous MVP content-generation graph."""
    final_update = None
    for final_update in stream_content_generation(request, request_id=request_id):
        pass
    if final_update is None:
        raise RuntimeError("content generation produced no state updates")
    return ContentGenerationState.model_validate(final_update)


def stream_content_generation(
    request: ContentGenerationRequest,
    request_id: str | None = None,
    persist_unit_snapshot: Callable[[str, ContentGenerationState], object] | None = None,
    persist_unit_execution: Callable | None = None,
):
    """Stream the content-generation graph execution, yielding updates after each node."""
    state = ContentGenerationState(
        request_id=request_id or f"task_{uuid4().hex[:12]}",
        context=GenerationContext(request=request),
        status=TaskStatus.running,
        progress=build_progress(stage="running", current_node="run_content_generation"),
    )
    graph = build_content_generation_graph()
    debug_artifacts = WorkflowDebugArtifacts(state.request_id)
    debug_step_paths: dict[str, str] = {}

    current = state.model_dump(mode="python")
    current["stream_events"] = [
        TaskStreamEvent(
            event_id=f"event_{uuid4().hex[:12]}",
            task_id=state.request_id,
            type="task_started",
            payload={"topic": state.context.request.topic},
            created_at=datetime.now(UTC).isoformat(),
        ).model_dump(mode="python")
    ]
    current["logs"] = append_workflow_log(
        [],
        task_id=state.request_id,
        content_type=state.context.request.content_type,
        event="task_started",
        message="Content generation task started.",
        node="run_content_generation",
        detail={"topic": state.context.request.topic, "knowledge_base_ids": state.context.request.knowledge_base_ids},
    )
    current["metrics"] = []
    yield current

    previous_node_started_at = monotonic_ms()
    metric_sequence = 0
    config = {"configurable": {"persist_unit_snapshot": persist_unit_snapshot, "persist_unit_execution": persist_unit_execution}}
    for event_type, payload in graph.stream(state, config=config, stream_mode=["updates", "values"]):
        if event_type == "updates":
            for node_name, node_output in payload.items():
                debug_step_paths[str(node_name)] = debug_artifacts.write_step(str(node_name), node_output)
            continue
        if event_type != "values":
            continue
        event = payload
        previous_logs = current.get("logs", [])
        previous_stream_events = current.get("stream_events", [])
        current.update(event)
        current = ContentGenerationState.model_validate(current).model_dump(mode="python")
        if not current.get("logs"):
            current["logs"] = previous_logs
        if event.get("stream_events") and previous_stream_events:
            current["stream_events"] = _merge_stream_events(previous_stream_events, current.get("stream_events", []))
        elif not current.get("stream_events"):
            current["stream_events"] = previous_stream_events
        if current.get("progress") is None:
            current["progress"] = build_progress(
                stage=str(current.get("status", TaskStatus.running)),
                current_node=current.get("current_node"),
            )
        now_ms = monotonic_ms()
        node_name = str(current.get("current_node") or "unknown")
        metric_sequence += 1
        provider_metrics = []
        for provider_index, metric in enumerate(
            drain_provider_metrics(
                task_id=str(current.get("request_id")),
                node=node_name,
            ),
            start=1,
        ):
            metadata = dict(metric.metadata)
            metadata["stream_index"] = f"{metric_sequence}.{provider_index}"
            provider_metrics.append(metric.model_copy(update={"metadata": metadata}))
        current.setdefault("metrics", [])
        current["metrics"] = [
            *list(current.get("metrics") or []),
            build_node_metric(
                task_id=str(current.get("request_id")),
                node=node_name,
                duration_ms=max(0, now_ms - previous_node_started_at),
                metadata={
                    "status": str(getattr(current.get("status"), "value", current.get("status"))),
                    "stream_index": metric_sequence,
                },
            ).model_dump(mode="python"),
            *[metric.model_dump(mode="python") for metric in provider_metrics],
        ]
        previous_node_started_at = now_ms
        current = _append_stream_log(current, debug_artifact_path=debug_step_paths.get(str(current.get("current_node"))))
        if current["status"] in TERMINAL_TASK_STATUSES:
            debug_artifacts.write_state_artifacts(current)
        yield current


def _append_stream_log(current: dict[str, object], debug_artifact_path: str | None = None) -> dict[str, object]:
    node = current.get("current_node")
    status = current.get("status")
    status_value = getattr(status, "value", status)
    logs = [dict(entry) for entry in current.get("logs", [])]
    current["logs"] = append_workflow_log(
        logs,
        task_id=str(current.get("request_id")),
        content_type=current["context"]["request"]["content_type"],
        event="node_completed",
        message=f"Workflow node completed: {node or 'unknown'}.",
        level="info",
        node=str(node) if node else None,
        detail={
            "status": str(status_value),
            "progress": current.get("progress") or {},
            "task_errors": current.get("task_errors") or [],
            **({"debug_artifact_path": debug_artifact_path} if debug_artifact_path else {}),
        },
    )
    if status_value in {TaskStatus.completed, TaskStatus.failed, TaskStatus.partial_failed}:
        terminal_event = {TaskStatus.completed: "task_completed", TaskStatus.failed: "task_failed", TaskStatus.partial_failed: "task_partial_failed"}[status_value]
        current["logs"] = append_workflow_log(
            [dict(entry) for entry in current.get("logs", [])],
            task_id=str(current.get("request_id")),
            content_type=current["context"]["request"]["content_type"],
            event=terminal_event,
            message="Content generation task completed." if terminal_event == "task_completed" else "Content generation task failed.",
            level="error" if terminal_event == "task_failed" else "info",
            node=str(node) if node else None,
            detail={
                "status": str(status_value),
                "progress": current.get("progress") or {},
                "task_errors": current.get("task_errors") or [],
            },
        )
    return current


def _merge_stream_events(existing: object, incoming: object) -> list[object]:
    merged: list[object] = []
    seen: set[str] = set()
    for event in [*list(existing or []), *list(incoming or [])]:
        event_id = event.get("event_id") if isinstance(event, dict) else getattr(event, "event_id", None)
        key = str(event_id or len(merged))
        if key in seen:
            continue
        seen.add(key)
        merged.append(event)
    return merged


@lru_cache(maxsize=1)
def build_content_generation_graph():
    workflow = StateGraph(ContentGenerationState)
    for name, node in {
        "normalize_request": normalize_request, "retrieve_for_planning": retrieve_for_planning,
        "generate_direct_content": generate_direct_content, "validate_direct_content": validate_direct_content,
        "render_direct_content": render_direct_content, "plan_outline": plan_outline,
        "validate_outline": validate_outline, "repair_outline": repair_outline,
        "initialize_units": initialize_units, "generate_units_parallel": generate_units_parallel,
        "finalize_units": finalize_units, "finalize_task": finalize_task, "fail_task": fail_task,
    }.items():
        workflow.add_node(name, node)
    workflow.add_edge(START, "normalize_request")
    workflow.add_edge("normalize_request", "retrieve_for_planning")
    workflow.add_conditional_edges("retrieve_for_planning", route_generation_mode_choice,
                                   {"unit_loop": "plan_outline", "direct": "generate_direct_content"})
    workflow.add_edge("generate_direct_content", "validate_direct_content")
    workflow.add_conditional_edges("validate_direct_content", route_after_direct_validation,
                                   {"pass": "render_direct_content", "fail": "fail_task"})
    workflow.add_edge("render_direct_content", "finalize_task")
    workflow.add_edge("plan_outline", "validate_outline")
    workflow.add_conditional_edges("validate_outline", route_after_outline_validation,
                                   {"pass": "initialize_units", "repair": "repair_outline", "fail": "fail_task"})
    workflow.add_edge("repair_outline", "validate_outline")
    workflow.add_edge("initialize_units", "generate_units_parallel")
    workflow.add_edge("generate_units_parallel", "finalize_units")
    workflow.add_edge("finalize_units", END)
    workflow.add_edge("finalize_task", END)
    workflow.add_edge("fail_task", END)
    return workflow.compile()


__all__ = [
    "run_content_generation",
    "stream_content_generation",
    "build_content_generation_graph",
]
