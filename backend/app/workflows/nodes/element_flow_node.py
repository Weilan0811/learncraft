from app.schemas.specs import ElementRequest
from app.schemas.state import UnitGenerationInput, ElementStatus
from app.workflows.nodes.helpers import SUPPORTED_WORKFLOW_ELEMENTS, current_outline_unit


def collect_unit_required_elements(state: UnitGenerationInput) -> dict[str, object]:
    unit = current_outline_unit(state)
    unit_spec = state.unit.unit_spec
    layout = getattr(unit_spec, "layout", None) or "image_text"
    requests: list[ElementRequest] = []
    if unit_spec is not None:
        for required in getattr(unit_spec, "required_elements", []):
            requests.append(
                ElementRequest(
                    element_id=required.element_id,
                    type=required.type,
                    title=required.title,
                    purpose=required.purpose,
                    instruction=required.instruction,
                    source_content_type=state.context.request.content_type,
                    source_unit_id=required.source_unit_id,
                    source_outline_unit_id=required.source_outline_unit_id,
                    source_chunk_ids=required.source_chunk_ids,
                    context={
                        "unit_title": unit.title,
                        "core_message": unit.core_message,
                        "key_points": unit.key_points,
                        "layout": layout,
                    },
                    constraints={
                        "language": (state.context.normalized_request or {}).get("language", "zh-CN"),
                        "style": required.style or (state.context.normalized_request or {}).get("style", "educational"),
                        "aspect_ratio": required.aspect_ratio or "16:9",
                    },
                    render_hints={"usage": "unit_content"},
                    priority=required.priority,
                )
            )
    element_status = dict(state.unit.element_status)
    for request in requests:
        element_status[request.element_id] = ElementStatus(element_id=request.element_id, type=request.type)
    return {
        "element_requests": {request.element_id: request for request in requests},
        "element_status": element_status,
    }


__all__ = ["collect_unit_required_elements"]
