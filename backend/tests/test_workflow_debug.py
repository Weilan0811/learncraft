import json

from app.core.debug_artifacts import WorkflowDebugArtifacts
from tests.generated_examples import generated_state


def test_step_summary_retains_failure_location_without_repeating_full_content(tmp_path):
    state = generated_state("lecture")
    writer = WorkflowDebugArtifacts(state.request_id)
    writer.output_dir, writer.steps_dir = tmp_path, tmp_path / "steps"
    path = writer.write_step("generate_units_parallel", {"unit_states": state.unit_states,
                             "published_units": state.published_units, "context": state.context})
    step = json.loads(open(path, encoding="utf-8").read())
    for unit in step["output"]["unit_states"].values():
        assert unit["status"] == "completed"
        assert "unit_spec" not in unit
        assert "completed_stage" in unit
    assert "request" not in step["output"]["context"]


def test_terminal_debug_snapshot_retains_full_recovery_state(tmp_path):
    state = generated_state("interactive_html")
    writer = WorkflowDebugArtifacts(state.request_id)
    writer.output_dir, writer.steps_dir = tmp_path, tmp_path / "steps"
    writer.write_state_artifacts(state.model_dump(mode="python"))
    assert json.loads((tmp_path / "final_state.json").read_text(encoding="utf-8"))["unit_states"]
    assert json.loads((tmp_path / "content_spec.json").read_text(encoding="utf-8"))["sections"]
