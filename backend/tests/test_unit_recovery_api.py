from fastapi.testclient import TestClient

from app.api.content_generation import task_service
from app.main import app
from app.schemas.request import ContentGenerationRequest
from test_unit_recovery import prepare_task


def test_actual_routes_accept_resume_and_reject_invalid_targets():
    client = TestClient(app)
    repository = task_service.repository
    task_id = prepare_task(repository)
    base = f"/api/content-generation/tasks/{task_id}"
    assert client.get(f"{base}/unit-executions").json()["units"][0]["can_retry"]
    assert client.post(f"{base}/units/unknown/retry").status_code == 404
    response = client.post(f"{base}/units/unit_1/retry")
    assert response.status_code == 202, response.text
    assert response.json()["task_id"] == task_id
    assert repository.get_task(task_id).status == "completed"
    assert client.post(f"{base}/finalize/retry").status_code == 202
    assert repository.get_task(task_id).status == "completed"
    assert client.post(f"{base}/units/unit_1/retry").status_code == 409
    repository.update_task(task_id, status="running")
    assert client.post(f"{base}/units/unit_1/regenerate").status_code == 409
    repository.update_task(task_id, status="completed")
    assert client.get("/api/content-generation/tasks/unknown/unit-executions").status_code == 404


def test_direct_content_has_no_chapter_actions_over_http():
    client = TestClient(app)
    for content_type in ["social_post", "podcast_script"]:
        task = task_service.repository.create_task(ContentGenerationRequest(content_type=content_type, topic="事务", user_prompt="解释事务"))
        task_service.repository.update_task(task.task_id, status="completed")
        base = f"/api/content-generation/tasks/{task.task_id}"
        assert client.get(f"{base}/unit-executions").json()["units"] == []
        assert client.post(f"{base}/units/unit_1/regenerate").status_code == 409
        assert client.post(f"{base}/finalize/retry").status_code == 409
