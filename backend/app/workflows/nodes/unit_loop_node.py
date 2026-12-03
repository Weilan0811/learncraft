from app.content_types.registry import get_content_type_profile
from app.schemas.specs.interactive_html_style import DEFAULT_INTERACTIVE_HTML_STYLE_GUIDE
from app.schemas.state import ContentGenerationState, UnitExecutionState
from app.workflows.nodes.helpers import build_progress


def route_content_type(state: ContentGenerationState) -> dict[str, object]:
    return {"current_node": "route_content_type"}


def route_content_type_choice(state: ContentGenerationState) -> str:
    return get_content_type_profile(state.context.request.content_type).content_type


def initialize_section_units(state: ContentGenerationState) -> dict[str, object]:
    return _initialize_units(state, "initialize_section_units")


def initialize_slide_units(state: ContentGenerationState) -> dict[str, object]:
    return _initialize_units(state, "initialize_slide_units")


def initialize_interactive_html_units(state: ContentGenerationState) -> dict[str, object]:
    result = _initialize_units(state, "initialize_interactive_html_units")
    result["context"] = state.context.model_copy(update={"style_guide": DEFAULT_INTERACTIVE_HTML_STYLE_GUIDE.model_dump()})
    return result


def _initialize_units(state: ContentGenerationState, current_node: str) -> dict[str, object]:
    units = state.context.outline.units
    return {
        "target_unit_ids": [unit.id for unit in units],
        "unit_states": {unit.id: UnitExecutionState(unit_id=unit.id, order=unit.order) for unit in units},
        "current_node": current_node,
        "progress": build_progress("initializing_units", current_node, completed_units=0, total_units=len(units)),
    }
