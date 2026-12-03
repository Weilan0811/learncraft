from app.generators.unit_specs import (
    build_interactive_html_unit_spec_fallback,
    build_lecture_unit_spec_fallback,
    build_slide_unit_spec_fallback,
    repair_unit_spec_with_llm,
)
from app.schemas.state import UnitGenerationInput
from app.workflows.nodes.helpers import report_errors, report_from_messages, current_outline_unit


def repair_unit_spec(state: UnitGenerationInput) -> dict[str, object]:
    unit = current_outline_unit(state)
    retry_key = f"unit_spec_repair:{unit.id}"
    retry_counts = dict(state.unit.retry_counts)
    retry_counts[retry_key] = retry_counts.get(retry_key, 0) + 1
    validation_errors = _current_spec_errors(state)

    try:
        repaired_spec = repair_unit_spec_with_llm(
            state,
            unit,
            [chunk.id for chunk in state.unit.retrieval_context] or unit.source_chunk_ids,
            validation_errors,
        )
        return {
            "unit_spec": repaired_spec,
            "spec_validation_report": None,
            "retry_counts": retry_counts,
        }
    except Exception as exc:
        return {
            "spec_validation_report": report_from_messages([f"unit_spec repair failed: {exc}"]),
            "retry_counts": retry_counts,
        }


def fallback_unit_spec(state: UnitGenerationInput) -> dict[str, object]:
    unit = current_outline_unit(state)
    chunk_ids = [chunk.id for chunk in state.unit.retrieval_context] or unit.source_chunk_ids
    if state.context.request.content_type == "slide_deck":
        fallback_spec = build_slide_unit_spec_fallback(state, unit, chunk_ids)
    elif state.context.request.content_type == "interactive_html":
        fallback_spec = build_interactive_html_unit_spec_fallback(state, unit, chunk_ids)
    else:
        fallback_spec = build_lecture_unit_spec_fallback(state, unit, chunk_ids)

    return {
        "unit_spec": fallback_spec,
        "spec_validation_report": None,
    }


def _current_spec_errors(state: UnitGenerationInput) -> list[str]:
    if not state.unit.spec_validation_report:
        return []
    return [str(error) for error in report_errors(state.unit.spec_validation_report)]


def _without_current_spec_errors(state: UnitGenerationInput) -> list[str]:
    return []


__all__ = ["repair_unit_spec", "fallback_unit_spec"]
