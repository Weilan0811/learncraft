from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlmodel import Session

from app.schemas.request import ContentGenerationRequest
from app.schemas.state import TaskExecution, ValidationReport
from app.services.task_event_store import TaskEventStore
from app.services.task_repository import SQLModelTaskRepository, claim_task_mutation
from app.services.unit_recovery_service import RecoveryConflict, get_executions, submit_operation
from app.services.task_recovery import recover_interrupted_tasks
from test_generation_outcomes import chapter_state


def prepare_task(repository):
    state = chapter_state()
    task = repository.create_task(state.context.request)
    state.request_id = task.task_id
    state.status = "partial_failed"
    state.outline_validation_report = ValidationReport()
    unit = state.unit_states["unit_1"]
    unit.status, unit.next_stage, unit.completed_stage = "failed", "render", "elements"
    unit.unit_spec = state.published_units["unit_1"].unit_spec
    repository.save_state(task.task_id, state, changed_unit_ids=state.unit_states)
    return task.task_id


def test_claim_allows_only_one_task_operation(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'claim.db').as_posix()}")
    events = TaskEventStore(tmp_path / "events")
    task_id = prepare_task(repository)

    def submit():
        try:
            return submit_operation(repository, events, task_id, "unit_retry", "unit_1").status
        except RecoveryConflict:
            return "conflict"

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(lambda _: submit(), range(2)))
        assert sorted(outcomes) == ["accepted", "conflict"]
        state = repository.load_state(task_id)
        assert state.execution_attempt == 2
        assert state.unit_states["unit_1"].attempt == 2
        assert state.unit_states["unit_1"].next_stage == "render"
        assert state.progress.percent == 0
        with Session(repository.engine) as session:
            assert not claim_task_mutation(session, task_id)
        recover_interrupted_tasks(repository)
        restored = repository.load_state(task_id)
        assert restored.status == "interrupted"
        assert restored.unit_states["unit_1"].status == "interrupted"
        assert get_executions(repository, task_id).units[0].can_retry
    finally:
        repository.engine.dispose()


def test_direct_types_reject_chapter_operations(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'direct.db').as_posix()}")
    try:
        for content_type in ["social_post", "podcast_script"]:
            task = repository.create_task(ContentGenerationRequest(content_type=content_type, topic="事务", user_prompt="解释事务"))
            repository.update_task(task.task_id, status="completed")
            with pytest.raises(RecoveryConflict, match="该内容类型"):
                submit_operation(repository, TaskEventStore(tmp_path / "events"), task.task_id, "unit_regeneration", "unit_1")
            assert repository.get_task(task.task_id).status == "completed"
    finally:
        repository.engine.dispose()
