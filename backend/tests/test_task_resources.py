import pytest
from sqlmodel import Session

from app.services.asset_repository import AssetRepository, collect_state_assets
from app.services.task_repository import SQLModelTaskRepository
from tests.generated_examples import generated_state, persist_generated_task


@pytest.mark.parametrize("kind", ["lecture", "slide_deck", "social_post", "podcast_script"])
def test_real_outputs_register_resources_with_replay_parameters(tmp_path, kind):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'resources.db').as_posix()}")
    try:
        task_id, state = persist_generated_task(repository, kind)
        with Session(repository.engine) as session:
            rows = AssetRepository(session).list_assets(task_id)
            assert rows
            assert all(row.status == "generated" for row in rows)
            assert all(row.metadata_json.get("description") or row.metadata_json.get("text") for row in rows)
            assert AssetRepository(session).summary(task_id)["failed"] == 0
    finally:
        repository.engine.dispose()


def test_materials_are_saved_before_unpublished_unit_finishes(tmp_path):
    state = generated_state("lecture")
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'draft.db').as_posix()}")
    task = repository.create_task(state.context.request)
    unit = next(iter(state.unit_states.values()))
    unit.status, unit.next_stage, unit.completed_stage = "interrupted", "render", "elements"
    try:
        repository.save_unit_execution(task.task_id, unit)
        assert not repository.get_published_units(task.task_id)
        with Session(repository.engine) as session:
            assert AssetRepository(session).list_assets(task.task_id)
    finally:
        repository.engine.dispose()


def test_registered_resources_keep_distinct_task_ids():
    state = generated_state("lecture")
    first = {asset.asset_id for asset in collect_state_assets("first", state)}
    second = {asset.asset_id for asset in collect_state_assets("second", state)}
    assert first and first.isdisjoint(second)
