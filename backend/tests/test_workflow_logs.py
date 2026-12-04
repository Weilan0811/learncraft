import json
from uuid import uuid4

from app.core.logging import append_workflow_log, task_log_file_path
from app.schemas.state import WorkflowLogEntry
from tests.generated_examples import generated_state


def test_structured_logs_are_written_as_json_lines():
    task_id = f"quality_log_{uuid4().hex[:12]}"
    entries = append_workflow_log([], task_id=task_id, content_type="lecture", event="unit_failed",
                                 message="章节渲染未通过校验", node="render", unit_id="unit_1",
                                 detail={"next_stage": "render", "attempt": 2})
    path = task_log_file_path(task_id)
    try:
        persisted = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        assert WorkflowLogEntry.model_validate(persisted).unit_id == "unit_1"
        assert persisted == entries[0]
    finally:
        path.unlink()


def test_real_unit_records_preserve_provider_usage_and_retrieval_status():
    state = generated_state("lecture")
    for unit in state.unit_states.values():
        assert unit.retrieval_record["status"]["state"] == "disabled"
        assert unit.retrieval_record["model_calls"]
        assert all(call["unit_id"] == unit.unit_id for call in unit.retrieval_record["model_calls"])
