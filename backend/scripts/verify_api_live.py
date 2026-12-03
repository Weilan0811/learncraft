import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--base-url")
    args = parser.parse_args()
    load_dotenv(args.env_file)
    root = args.workspace.resolve()
    os.environ["CONTENT_GENERATOR_KB_PROVIDER"] = "external"
    for key, path in {"STORAGE_ROOT": root / "storage", "DEBUG_ROOT": root / "debug", "LOG_ROOT": root / "logs"}.items():
        os.environ[f"CONTENT_GENERATOR_{key}"] = str(path)
    os.environ["CONTENT_GENERATOR_DATABASE_URL"] = f"sqlite:///{(root / 'tasks.db').as_posix()}"
    from fastapi.testclient import TestClient
    from app.main import app
    from app.api.content_generation import task_service
    from app.content_types.registry import get_content_type_profile
    from app.models.content_generation_task import ContentGenerationTask
    from sqlmodel import Session, select

    import httpx
    client = httpx.Client(base_url=args.base_url, timeout=600, trust_env=False) if args.base_url else TestClient(app)
    repository = task_service.repository
    evidence = {}
    try:
        print("creating slide_deck through actual HTTP route", flush=True)
        response = client.post("/api/content-generation/tasks", json={
            "content_type": "slide_deck", "topic": "数据库事务入门",
            "user_prompt": "为初学者制作一页幻灯片，通过转账解释事务的原子性。",
            "generation_options": {"slide_count": 1, "output_depth": "brief", "allow_fallback": False}})
        assert response.status_code == 201, response.text
        new_id = response.json()["task_id"]
        if args.base_url:
            import time
            deadline = time.monotonic() + 600
            while repository.get_task(new_id).status in {"queued", "running"} and time.monotonic() < deadline:
                time.sleep(1)
        assert repository.get_task(new_id).status == "completed", repository.get_task(new_id).error_message
        evidence["http_creation"] = new_id
        with Session(repository.engine) as session:
            tasks = session.exec(select(ContentGenerationTask).where(ContentGenerationTask.status == "completed")).all()
            by_type = {task.content_type: task.task_id for task in tasks}
        task_id = by_type["lecture"]
        before = repository.load_state(task_id)
        target = next(iter(before.published_units))
        base = f"/api/content-generation/tasks/{task_id}"
        print(f"regenerating only {target} in {task_id}", flush=True)
        response = client.post(f"{base}/units/{target}/regenerate")
        assert response.status_code == 202, response.text
        if args.base_url:
            deadline = time.monotonic() + 600
            while repository.get_task(task_id).status in {"queued", "running"} and time.monotonic() < deadline:
                time.sleep(1)
        after = repository.load_state(task_id)
        assert after.status == "completed", repository.get_task(task_id).error_message
        assert after.published_units[target].published_attempt == before.published_units[target].published_attempt + 1
        for unit_id in before.published_units.keys() - {target}:
            assert after.published_units[unit_id] == before.published_units[unit_id]
            assert after.unit_states[unit_id] == before.unit_states[unit_id]
        metrics_before = [metric.model_dump(mode="json") for metric in after.metrics]
        response = client.post(f"{base}/finalize/retry")
        assert response.status_code == 202, response.text
        if args.base_url:
            deadline = time.monotonic() + 60
            while repository.get_task(task_id).status in {"queued", "running"} and time.monotonic() < deadline:
                time.sleep(1)
        assert repository.load_state(task_id).status == "completed"
        assert [metric.model_dump(mode="json") for metric in repository.load_state(task_id).metrics] == metrics_before
        evidence["unit_regeneration"] = {"task_id": task_id, "unit_id": target, "unchanged_units": len(before.published_units) - 1,
                                         "published_attempt": after.published_units[target].published_attempt}
        evidence["finalization_retry"] = {"task_id": task_id, "additional_model_calls": 0}
        evidence["exports"] = []
        for kind, task_id in by_type.items():
            state = repository.load_state(task_id)
            options = {}
            if kind == "interactive_html":
                lesson_id = state.render_model.lesson_id
                session = client.post(f"/api/interactive-lessons/{lesson_id}/sessions", json={})
                assert session.status_code == 200, session.text
                options["session_id"] = session.json()["session_id"]
            for export_type in get_content_type_profile(kind).exporter_types:
                response = client.post(f"/api/content-generation/tasks/{task_id}/export",
                                       json={"export_type": export_type, "export_options": options})
                assert response.status_code == 200, response.text
                payload = response.json()
                assert payload["status"] == "success", payload
                download = client.get(payload["file_url"])
                assert download.status_code == 200 and download.content, payload
                evidence["exports"].append({"content_type": kind, "export_type": export_type, "bytes": len(download.content)})
                print(f"exported {kind} {export_type}: {len(download.content)} bytes", flush=True)
        (root / "api-verification.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        client.close()
        repository.engine.dispose()


if __name__ == "__main__":
    main()
