import pytest

from app.schemas.state import ContentGenerationState
from app.workflows.parallel_units import process_unit_pipeline
from tests.generated_examples import generated_state


@pytest.mark.parametrize("kind", ["lecture", "slide_deck", "interactive_html", "social_post", "podcast_script"])
def test_real_generation_examples_preserve_complete_state(kind):
    state = generated_state(kind)
    assert state.status == "completed"
    assert state.content_spec is not None and state.render_model is not None
    assert state.content_validation_report.passed
    assert ContentGenerationState.model_validate_json(state.model_dump_json()) == state
    if state.context.outline:
        assert set(state.unit_states) == {unit.id for unit in state.context.outline.units}
        assert set(state.published_units) == set(state.unit_states)
        assert all(unit.status == "completed" for unit in state.unit_states.values())
    else:
        assert not state.unit_states and not state.published_units


@pytest.mark.parametrize("kind", ["lecture", "slide_deck", "interactive_html"])
def test_saved_render_can_publish_without_regenerating_text_or_materials(kind):
    state = generated_state(kind)
    unit = next(iter(state.unit_states.values())).model_copy(deep=True)
    original = unit.model_copy(deep=True)
    unit.status, unit.next_stage, unit.completed_stage = "interrupted", "publish", "render"
    result = process_unit_pipeline(state.request_id, state.context, unit)
    assert result.unit.status == "completed"
    assert result.published.unit_spec == original.unit_spec
    assert result.published.elements == original.elements
    assert result.published.render_snapshot == original.render_snapshot
    assert result.unit.retrieval_record == original.retrieval_record


def test_interactive_publication_identifies_regenerated_units_without_changing_lesson_id():
    from app.workflows.nodes.unit_renderer_node import _build_partial_render_model
    state = generated_state("interactive_html")
    snapshots = {key: published.render_snapshot for key, published in state.published_units.items()}
    initial = _build_partial_render_model(state, snapshots)
    assert initial.meta["regenerated_units"] == {}
    target = next(iter(state.published_units))
    state.published_units[target].published_attempt = 2
    updated = _build_partial_render_model(state, snapshots)
    assert updated.meta["regenerated_units"] == {target: 2}
    assert updated.lesson_id == initial.lesson_id


def test_failed_chapter_update_blocks_export_and_keeps_previous_preview(tmp_path):
    from app.schemas.export import ExportRequest
    from app.services.task_repository import SQLModelTaskRepository
    from app.services.task_service import PersistentTaskService
    from tests.generated_examples import persist_generated_task
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{tmp_path / 'export.db'}")
    task_id, state = persist_generated_task(repository)
    repository.update_task(task_id, status="partial_failed")
    service = PersistentTaskService(repository=repository)
    assert service.get_preview(task_id).render_model == state.render_model
    result = service.export_task(task_id, ExportRequest(export_type="html"))
    assert result.status == "failed" and "章节修改" in result.metadata["error"]
    repository.engine.dispose()
