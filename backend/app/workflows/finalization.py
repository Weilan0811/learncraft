from app.core.task import TaskStatus
from app.schemas.state import ContentGenerationState, WorkflowError
from app.workflows.nodes.assembler_node import assemble_content_spec
from app.workflows.nodes.finalizer_node import finalize_task
from app.workflows.nodes.renderer_node import interactive_html_renderer, lecture_renderer, slide_renderer
from app.workflows.nodes.validator_node import validate_content


def finalize_units(state: ContentGenerationState) -> dict[str, object]:
    required = state.context.outline.units
    if any(unit.id not in state.unit_states or state.unit_states[unit.id].status != "completed" for unit in required):
        return finalize_task(state)
    candidate = state.model_copy(deep=False)
    candidate.task_errors = []
    candidate = candidate.model_copy(update=assemble_content_spec(candidate))
    candidate = candidate.model_copy(update=validate_content(candidate))
    if candidate.content_validation_report.passed:
        renderer = {"lecture": lecture_renderer, "slide_deck": slide_renderer, "interactive_html": interactive_html_renderer}[
            state.context.request.content_type
        ]
        try:
            candidate = candidate.model_copy(update=renderer(candidate))
        except Exception as exc:
            candidate.task_errors = [WorkflowError(stage="final_render", code=type(exc).__name__, message=str(exc))]
    update = {
        "content_validation_report": candidate.content_validation_report,
        "task_errors": candidate.task_errors,
        **finalize_task(candidate),
    }
    if update["status"] == TaskStatus.completed:
        update.update(content_spec=candidate.content_spec, render_model=candidate.render_model)
    return update
