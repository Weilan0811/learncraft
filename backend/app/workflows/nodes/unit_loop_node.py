from app.schemas.specs.interactive_html_style import DEFAULT_INTERACTIVE_HTML_STYLE_GUIDE
from app.schemas.state import ContentGenerationState, UnitExecutionState
from app.workflows.nodes.helpers import build_progress
from app.renderers.slide_renderer import DEFAULT_SLIDE_THEME


def initialize_units(state: ContentGenerationState) -> dict[str, object]:
    units = state.context.outline.units
    result = {
        "target_unit_ids": [unit.id for unit in units],
        "unit_states": {unit.id: UnitExecutionState(unit_id=unit.id, order=unit.order) for unit in units},
        "current_node": "initialize_units",
        "progress": build_progress("initializing_units", "initialize_units", completed_units=0, total_units=len(units)),
    }
    if state.context.request.content_type == "interactive_html":
        result["context"] = state.context.model_copy(update={"style_guide": DEFAULT_INTERACTIVE_HTML_STYLE_GUIDE.model_dump()})
    elif state.context.request.content_type == "slide_deck":
        result["context"] = state.context.model_copy(update={"style_guide": {"theme": DEFAULT_SLIDE_THEME}})
    return result
