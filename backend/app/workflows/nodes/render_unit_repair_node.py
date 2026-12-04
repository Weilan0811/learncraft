from app.renderers.interactive_html_composer import InteractiveHtmlComposer
from app.schemas.state import UnitGenerationInput
from app.workflows.nodes.helpers import report_errors
from app.workflows.nodes.unit_renderer_node import build_render_unit_update, get_or_build_style_guide, render_unit


def repair_render_unit(state: UnitGenerationInput) -> dict[str, object]:
    return render_unit(state, repair_context={"errors": report_errors(state.unit.render_validation_report)})


def fallback_render_unit(state: UnitGenerationInput) -> dict[str, object]:
    rendered = InteractiveHtmlComposer().fallback_unit(state.unit.unit_spec, get_or_build_style_guide(state))
    return build_render_unit_update(state, rendered.model_dump(mode="json"))
