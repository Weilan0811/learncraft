import pytest
from fastapi.testclient import TestClient

from app.api.content_generation import task_service
from app.main import app
from tests.generated_examples import persist_generated_task


client = TestClient(app)


def wait_for_completed_task(task_id):
    response = client.get(f"/api/content-generation/tasks/{task_id}")
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    return response.json()


def test_health_check_returns_service_status():
    assert client.get("/health").json()["status"] == "ok"


@pytest.mark.parametrize("kind", ["lecture", "slide_deck", "interactive_html", "social_post", "podcast_script"])
def test_real_saved_outputs_are_available_through_actual_task_routes(kind):
    task_id, state = persist_generated_task(task_service.repository, kind,
        platform_context={"platform_log_id": "quality_log", "platform_user_id": "quality_user", "platform_session_id": "quality_session"})
    task_service.event_store.save_events(task_id, state.stream_events)
    base = f"/api/content-generation/tasks/{task_id}"
    task = wait_for_completed_task(task_id)
    assert task["content_type"] == kind
    assert task["progress"]["percent"] == 100
    assert client.get(f"{base}/preview").json()["render_model"] == state.render_model.model_dump(mode="json")
    assert client.get(f"{base}/preview/partial").status_code == 200
    assert client.get(f"{base}/events").json()["events"]
    artifacts = client.get(f"{base}/artifacts").json()["artifacts"]
    assert {"generation_context", "task_execution", "content_spec", "final_render"} <= {row["artifact_type"] for row in artifacts}
    assert client.get(f"{base}/artifacts/{artifacts[0]['id']}").status_code == 200
    assert client.get(f"{base}/references").json()["chunks"] == []
    assert client.get(f"{base}/metrics").json()["metrics"] == []
    assert task_service.repository.get_task(task_id).platform_user_id == "quality_user"
    if state.context.outline:
        assert len(client.get(f"{base}/units").json()["units"]) == len(state.context.outline.units)
        unit_id = state.context.outline.units[0].id
        assert client.get(f"{base}/units/{unit_id}/preview").status_code == 200
        assert client.get(f"{base}/units/{unit_id}/references").status_code == 200


def test_unknown_task_and_invalid_request_are_rejected():
    assert client.get("/api/content-generation/tasks/missing").status_code == 404
    assert client.post("/api/content-generation/tasks", json={"content_type": "lecture"}).status_code == 422
