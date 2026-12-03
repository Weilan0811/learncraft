from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Callable
from uuid import uuid4

from langchain_core.runnables import RunnableConfig

from app.core.config import get_settings
from app.core.telemetry import drain_provider_metrics
from app.schemas.specs import InteractiveHtmlSectionSpec
from app.schemas.state import (
    ContentGenerationState, ElementStatus, PublishedUnit, TaskStreamEvent,
    UnitExecutionState, UnitGenerationInput, ValidationReport, WorkflowError,
)
from app.workflows.nodes.element_flow_node import collect_unit_required_elements
from app.workflows.nodes.helpers import report_errors, report_from_messages, unit_progress
from app.workflows.nodes.image_element_node import generate_image_element
from app.workflows.nodes.mindmap_element_node import generate_mindmap_element
from app.workflows.nodes.render_unit_repair_node import fallback_render_unit, repair_render_unit
from app.workflows.nodes.retriever_node import retrieve_for_unit
from app.workflows.nodes.unit_renderer_node import (
    MAX_RENDER_TRANSPORT_RETRIES, _build_partial_render_model, _is_render_transport_error_message, render_unit,
)
from app.workflows.nodes.unit_spec_generator_node import generate_unit_spec
from app.workflows.nodes.unit_spec_repair_node import fallback_unit_spec, repair_unit_spec
from app.workflows.nodes.validator_node import route_after_unit_spec_validation, validate_unit, validate_unit_spec


@dataclass
class UnitPipelineResult:
    unit: UnitExecutionState
    published: PublishedUnit | None
    started_at: str
    finished_at: str


def build_unit_batches(unit_ids: list[str], concurrency: int) -> list[list[str]]:
    return [unit_ids[index:index + concurrency] for index in range(0, len(unit_ids), concurrency)]


def generate_units_parallel(
    state: ContentGenerationState, concurrency: int | None = None, *, config: RunnableConfig | None = None,
) -> dict[str, object]:
    workers = concurrency if concurrency is not None else get_settings().generation_unit_concurrency
    callbacks = (config or {}).get("configurable", {})
    save_unit = callbacks.get("persist_unit_execution")
    save_snapshot = callbacks.get("persist_unit_snapshot")
    current = state.model_copy(deep=False)
    current.unit_states = dict(state.unit_states)
    current.published_units = dict(state.published_units)
    current.stream_events = list(state.stream_events)
    for batch in build_unit_batches(state.target_unit_ids, workers):
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(process_unit_pipeline, state.request_id, state.context,
                                       state.unit_states[unit_id], save_unit) for unit_id in batch]
            for future in as_completed(futures):
                result = future.result()
                unit = result.unit
                current.unit_states[unit.unit_id] = unit
                if result.published:
                    current.published_units[unit.unit_id] = result.published
                current.stream_events.extend([
                    TaskStreamEvent(event_id=f"event_{uuid4().hex[:12]}", task_id=state.request_id,
                                    type="unit_started", unit_id=unit.unit_id, created_at=result.started_at),
                    TaskStreamEvent(event_id=f"event_{uuid4().hex[:12]}", task_id=state.request_id,
                                    type="unit_render_ready" if result.published else "unit_failed",
                                    unit_id=unit.unit_id, created_at=result.finished_at,
                                    payload={"status": unit.status, "order": unit.order,
                                             "errors": [error.message for error in unit.errors]}),
                ])
                snapshots = {key: published.render_snapshot for key, published in current.published_units.items()}
                if snapshots:
                    current.partial_render_model = _build_partial_render_model(current, snapshots)
                current.current_node = "generate_units_parallel"
                current.progress = unit_progress(current, "unit_completed")
                if save_snapshot:
                    save_snapshot(state.request_id, current)
    return {key: getattr(current, key) for key in (
        "unit_states", "published_units", "stream_events", "partial_render_model", "current_node", "progress",
    )}


def process_unit_pipeline(request_id, context, unit: UnitExecutionState, save_unit: Callable | None = None) -> UnitPipelineResult:
    unit = unit.model_copy(deep=True)
    inputs = UnitGenerationInput(request_id=request_id, context=context, unit=unit)
    started_at = datetime.now(UTC).isoformat()
    unit.status = "running"
    unit.errors = []
    published = None
    stages = ["retrieval", "spec", "elements", "render", "publish"]
    while unit.next_stage is not None:
        stage = unit.next_stage
        try:
            if stage == "retrieval":
                _apply(inputs, retrieve_for_unit(inputs))
            elif stage == "spec":
                _generate_spec(inputs)
            elif stage == "elements":
                _generate_elements(inputs, save_unit)
            elif stage == "render":
                _render(inputs)
            else:
                published = PublishedUnit(
                    unit_id=unit.unit_id, order=unit.order, published_attempt=unit.attempt,
                    unit_spec=unit.unit_spec, elements=unit.elements, render_snapshot=unit.render_snapshot,
                )
        except Exception as exc:
            unit.status = "failed"
            unit.errors = [WorkflowError(stage=stage, code=type(exc).__name__, message=str(exc))]
        calls = drain_provider_metrics(task_id=request_id, node=stage, unit_id=unit.unit_id)
        if calls:
            unit.retrieval_record["model_calls"] = [*unit.retrieval_record.get("model_calls", []),
                                                   *[call.model_dump(mode="json") for call in calls]]
        if unit.status != "failed":
            unit.completed_stage = stage
            index = stages.index(stage) + 1
            unit.next_stage = stages[index] if index < len(stages) else None
            if unit.next_stage is None:
                unit.status = "completed"
        if save_unit:
            save_unit(request_id, unit, published)
        if unit.status == "failed":
            break
    return UnitPipelineResult(unit, published, started_at, datetime.now(UTC).isoformat())


def _apply(inputs: UnitGenerationInput, update: dict[str, object]) -> None:
    for key, value in update.items():
        setattr(inputs.unit, key, value)


def _generate_spec(inputs: UnitGenerationInput) -> None:
    if inputs.unit.unit_spec is None:
        _apply(inputs, generate_unit_spec(inputs))
    _apply(inputs, validate_unit_spec(inputs))
    route = route_after_unit_spec_validation(inputs)
    if route == "repair":
        _apply(inputs, repair_unit_spec(inputs))
        _apply(inputs, validate_unit_spec(inputs))
        route = route_after_unit_spec_validation(inputs)
    if route == "fallback":
        _apply(inputs, fallback_unit_spec(inputs))
        _apply(inputs, validate_unit_spec(inputs))
    if not inputs.unit.spec_validation_report.passed:
        raise ValueError("; ".join(report_errors(inputs.unit.spec_validation_report)))


def _generate_elements(inputs: UnitGenerationInput, save_unit: Callable | None) -> None:
    unit = inputs.unit
    if not unit.element_requests:
        _apply(inputs, collect_unit_required_elements(inputs))
    for key, request in unit.element_requests.items():
        if key in unit.elements and unit.elements[key].status == "completed":
            continue
        request = request.model_copy(update={"render_hints": {
            **request.render_hints, "asset_id": f"{request.element_id}_a{unit.attempt}",
        }})
        generator = generate_image_element if request.type == "image" else generate_mindmap_element
        element = generator({"element_request": request})["current_unit_elements"][0]
        unit.elements[key] = element
        failed = element.status == "failed" or bool(element.metadata.get("fallback"))
        unit.element_status[key] = ElementStatus(
            element_id=key, type=request.type, status="failed" if failed else element.status,
            retry_count=element.retry_count, error=str(element.metadata.get("reason")) if failed else None,
        )
        if save_unit:
            save_unit(inputs.request_id, unit)
    _apply(inputs, validate_unit(inputs))
    if not unit.unit_validation_report.passed:
        raise ValueError("; ".join(report_errors(unit.unit_validation_report)))


def _render(inputs: UnitGenerationInput) -> None:
    unit = inputs.unit
    action = render_unit
    while True:
        try:
            _apply(inputs, action(inputs))
            unit.render_validation_report = ValidationReport()
            return
        except Exception as exc:
            unit.render_validation_report = report_from_messages([str(exc)])
            if not isinstance(unit.unit_spec, InteractiveHtmlSectionSpec) or action == fallback_render_unit:
                raise
            if _is_render_transport_error_message(str(exc)):
                key = f"render_unit_transport:{unit.unit_id}"
                unit.retry_counts[key] = unit.retry_counts.get(key, 0) + 1
                if unit.retry_counts[key] <= MAX_RENDER_TRANSPORT_RETRIES:
                    action = render_unit
                    continue
            else:
                key = f"render_unit_repair:{unit.unit_id}"
                if unit.retry_counts.get(key, 0) < 1:
                    unit.retry_counts[key] = unit.retry_counts.get(key, 0) + 1
                    action = repair_render_unit
                    continue
            if inputs.context.normalized_request.get("allow_fallback", False):
                action = fallback_render_unit
            else:
                raise
