import pytest

from app.services.task_repository import SQLModelTaskRepository
from app.services.task_service import PersistentTaskService
from app.services.task_event_store import TaskEventStore
from tests.generated_examples import persist_generated_task


@pytest.mark.parametrize("kind", ["lecture", "slide_deck", "interactive_html"])
def test_persisted_units_and_partial_previews_survive_service_restart(tmp_path, kind):
    database_url = f"sqlite:///{(tmp_path / 'streaming.db').as_posix()}"
    repository = SQLModelTaskRepository(database_url=database_url)
    task_id, state = persist_generated_task(repository, kind)
    store = TaskEventStore(tmp_path / "events")
    store.save_events(task_id, state.stream_events)
    repository.engine.dispose()
    restarted = SQLModelTaskRepository(database_url=database_url)
    service = PersistentTaskService(repository=restarted, event_store=store)
    try:
        assert len(service.get_units(task_id).units) == len(state.context.outline.units)
        assert service.get_partial_preview(task_id).render_model == state.partial_render_model
        assert any(event.type == "unit_render_ready" for event in service.get_events(task_id).events)
        for unit_id, published in state.published_units.items():
            preview = service.get_unit_preview(task_id, unit_id)
            assert preview.unit_id == unit_id
            assert preview.render_fragment == published.render_snapshot.render_fragment
            assert preview.status == published.render_snapshot.status
    finally:
        restarted.engine.dispose()
