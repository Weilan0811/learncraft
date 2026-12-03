from pathlib import Path

from app.schemas.state import ContentGenerationState


EXAMPLE_ROOT = Path(__file__).parent / "fixtures" / "quality_generated"


def generated_state(content_type: str) -> ContentGenerationState:
    return ContentGenerationState.model_validate_json((EXAMPLE_ROOT / f"{content_type}.json").read_text(encoding="utf-8"))


def persist_generated_task(repository, content_type="lecture", platform_context=None):
    state = generated_state(content_type)
    task = repository.create_task(state.context.request, platform_context=platform_context)
    state.request_id = task.task_id
    state.stream_events = [event.model_copy(update={"task_id": task.task_id}) for event in state.stream_events]
    repository.save_state(task.task_id, state, changed_unit_ids=state.unit_states)
    return task.task_id, state
