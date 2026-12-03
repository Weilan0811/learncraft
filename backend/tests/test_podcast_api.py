from app.api.content_generation import task_service
from tests.test_api import client
from tests.generated_examples import persist_generated_task


def test_podcast_script_and_markdown_export_use_saved_real_output():
    task_id, state = persist_generated_task(task_service.repository, "podcast_script")
    base = f"/api/content-generation/tasks/{task_id}"
    preview = client.get(f"{base}/preview").json()["render_model"]
    assert preview["audio_manifest_url"] and preview["final_audio_url"]
    assert [segment["voice"] for segment in preview["segments"]] == [segment.voice for segment in state.render_model.segments]
    response = client.post(f"{base}/export", json={"export_type": "markdown"})
    assert response.status_code == 200 and response.json()["status"] == "success"
    download = client.get(response.json()["file_url"])
    assert download.status_code == 200 and "Person1" in download.text
