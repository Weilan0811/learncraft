from sqlmodel import Session

from app.services.artifact_repository import ArtifactRepository
from app.services.task_repository import SQLModelTaskRepository
from test_generation_outcomes import chapter_state


def test_unchanged_artifact_preserves_version_and_timestamp(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'versions.db').as_posix()}")
    state = chapter_state()
    task = repository.create_task(state.context.request)
    try:
        with Session(repository.engine) as session:
            record = ArtifactRepository(session).upsert_artifact(task.task_id, "context_test", {"value": "相同内容"})
            session.commit()
        original = repository.get_latest_artifact(task.task_id, "context_test")
        with Session(repository.engine) as session:
            ArtifactRepository(session).upsert_artifact(task.task_id, "context_test", {"value": "相同内容"})
            session.commit()
        unchanged = repository.get_latest_artifact(task.task_id, "context_test")
        assert unchanged.version == original.version
        assert unchanged.updated_at == original.updated_at
        with Session(repository.engine) as session:
            ArtifactRepository(session).upsert_artifact(task.task_id, "context_test", {"value": "更新内容"})
            session.commit()
        assert repository.get_latest_artifact(task.task_id, "context_test").version == original.version + 1
    finally:
        repository.engine.dispose()


def test_task_summary_does_not_overwrite_saved_unit_stages(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'stages.db').as_posix()}")
    state = chapter_state()
    task = repository.create_task(state.context.request)
    state.request_id = task.task_id
    try:
        repository.save_state(task.task_id, state, changed_unit_ids=state.unit_states)
        unit = repository.get_unit_executions(task.task_id)["unit_1"]
        unit.status, unit.next_stage = "failed", "render"
        repository.save_unit_execution(task.task_id, unit)
        before = repository.get_latest_artifact(task.task_id, "unit_state", "unit_1")
        repository.save_state(task.task_id, state)
        after = repository.get_latest_artifact(task.task_id, "unit_state", "unit_1")
        assert after.version == before.version
        assert after.updated_at == before.updated_at
        repository.engine.dispose()
        reopened = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'stages.db').as_posix()}")
        assert reopened.get_unit_executions(task.task_id)["unit_1"].next_stage == "render"
        assert reopened.get_unit_executions(task.task_id)["unit_1"].status == "failed"
        reopened.engine.dispose()
    finally:
        repository.engine.dispose()
