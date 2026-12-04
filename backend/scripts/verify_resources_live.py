import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args()
    load_dotenv(args.env_file)
    root = args.workspace.resolve()
    os.environ["CONTENT_GENERATOR_KB_PROVIDER"] = "external"
    for key, path in {"STORAGE_ROOT": root / "storage", "DEBUG_ROOT": root / "debug", "LOG_ROOT": root / "logs"}.items():
        os.environ[f"CONTENT_GENERATOR_{key}"] = str(path)
    from sqlmodel import Session
    from app.services.task_repository import SQLModelTaskRepository
    from app.services.asset_repository import AssetRepository
    from app.services.storage_service import LocalStorageService
    from app.services import resource_retry_service as resources

    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(root / 'tasks.db').as_posix()}")
    storage = LocalStorageService()
    evidence = []
    try:
        tasks, _ = repository.list_tasks(page_size=100)
        for kind in ["lecture", "social_post", "podcast_script"]:
            task = next(task for task in tasks if task.content_type == kind and task.status == "completed")
            before = repository.load_state(task.task_id)
            with Session(repository.engine) as session:
                asset = AssetRepository(session).list_assets(task.task_id)[0]
                resource_id, old_url = asset.asset_id, asset.uri
                file_id = old_url.split("/api/assets/", 1)[1].split("/", 1)[0]
                old_path = storage.get_file_path(file_id)
                old_content = old_path.read_bytes()
                held = old_path.with_suffix(old_path.suffix + ".quality-hold")
                old_path.rename(held)
                asset.status, asset.error_message = "missing", "验收：素材文件暂时移出存储路径"
                session.add(asset)
                session.commit()
            try:
                assert resources.list_failed_resources(repository, task.task_id).resources
                response = resources.submit_retry(repository, task.task_id, resource_id)
                print(f"retry started {kind} {task.task_id} {response.resource_id}", flush=True)
                resources.execute_retry(repository, task.task_id, resource_id)
                after = repository.load_state(task.task_id)
                with Session(repository.engine) as session:
                    updated = AssetRepository(session).get(task.task_id, resource_id)
                    assert updated.status == "generated", updated.error_message
                    assert updated.uri != old_url
                    current_id = updated.uri.split("/api/assets/", 1)[1].split("/", 1)[0]
                    assert storage.get_file_path(current_id).is_file()
                    assert storage.read_bytes(current_id)
                assert after.status == "completed", [error.message for error in after.task_errors]
                assert not resources.list_failed_resources(repository, task.task_id).resources
                if kind == "lecture":
                    assert after.content_spec == before.content_spec
                if kind == "podcast_script":
                    assert after.render_model.final_audio_url and after.render_model.audio_manifest_url
                evidence.append({"content_type": kind, "task_id": task.task_id, "resource_id": resource_id,
                                 "execution_attempt": after.execution_attempt, "status": after.status})
                print(json.dumps(evidence[-1], ensure_ascii=False), flush=True)
            finally:
                held.rename(old_path)
                assert old_path.read_bytes() == old_content
        (root / "resource-verification.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
    finally:
        repository.engine.dispose()


if __name__ == "__main__":
    main()
