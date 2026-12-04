import importlib.util
import json
from pathlib import Path

from fastapi.testclient import TestClient
from app.main import app
from app.api.content_generation import task_service
from tests.generated_examples import persist_generated_task


def test_script_saves_each_unit_text_payload_under_task_folder(tmp_path):
    script = Path(__file__).parents[1] / "scripts" / "test_unit_text_endpoint.py"
    spec = importlib.util.spec_from_file_location("unit_text_endpoint", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    task_id, state = persist_generated_task(task_service.repository, "interactive_html")
    result = module.export_unit_text_payloads(TestClient(app), task_id, tmp_path)
    assert len(result) == len(state.unit_states)
    for path in result:
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert path.parent == tmp_path / task_id
        assert payload["task_id"] == task_id
        assert payload["full_text"]
