import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args()
    load_dotenv(args.env_file)
    root = args.workspace.resolve()
    os.environ["CONTENT_GENERATOR_KB_PROVIDER"] = "external"
    from app.services.task_repository import SQLModelTaskRepository
    from app.services.task_recovery import recover_interrupted_tasks
    from app.core.config import get_settings

    source = SQLModelTaskRepository(database_url=f"sqlite:///{(root / 'tasks.db').as_posix()}")
    source_tasks, _ = source.list_tasks(content_type="interactive_html", status="completed")
    state = source.load_state(source_tasks[0].task_id)
    source.engine.dispose()
    isolated = root / "interruption"
    isolated.mkdir(exist_ok=True)
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(isolated / 'tasks.db').as_posix()}")
    task = repository.create_task(state.context.request)
    state.request_id = task.task_id
    repository.save_state(task.task_id, state, changed_unit_ids=state.unit_states)
    unit_id = next(iter(state.unit_states))
    next_attempt = state.unit_states[unit_id].attempt + 1
    old_render = state.render_model.model_dump_json()
    command = [sys.executable, str(Path(__file__).with_name("verify_saved_recovery_live.py")),
               "--env-file", str(args.env_file.resolve()), "--workspace", str(isolated),
               "--task-id", task.task_id, "--unit-id", unit_id]
    child = subprocess.Popen([*command, "--operation", "unit_regeneration"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    try:
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            unit = repository.get_unit_executions(task.task_id)[unit_id]
            if unit.attempt == next_attempt and unit.next_stage == "render" and unit.status == "running":
                break
            assert child.poll() is None, "子进程未到达渲染阶段便退出"
            time.sleep(0.2)
        else:
            raise AssertionError("等待真实正文生成超过验收时限")
        child.terminate()
        child.wait(timeout=30)
        recover_interrupted_tasks(repository)
        interrupted = repository.load_state(task.task_id)
        unit = interrupted.unit_states[unit_id]
        assert interrupted.status == "interrupted" and unit.status == "interrupted"
        assert unit.completed_stage == "elements" and unit.next_stage == "render"
        saved_spec = unit.unit_spec.model_dump_json()
        count_spec_calls = lambda value: sum(call["node"] == "spec" for call in value.retrieval_record.get("model_calls", []))
        spec_calls_before = count_spec_calls(unit)
        assert spec_calls_before > 0
        print(f"process interrupted after persisted spec: {task.task_id}", flush=True)
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            environment = dict(os.environ)
            provider = get_settings().text_provider.upper()
            environment[f"CONTENT_GENERATOR_{provider}_BASE_URL"] = f"http://127.0.0.1:{reserved.getsockname()[1]}"
            failed = subprocess.run(command, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=120)
            assert failed.returncode != 0
        after_failure = repository.load_state(task.task_id)
        assert after_failure.status == "partial_failed"
        assert after_failure.unit_states[unit_id].next_stage == "render"
        assert after_failure.unit_states[unit_id].unit_spec.model_dump_json() == saved_spec
        assert after_failure.render_model.model_dump_json() == old_render
        print("actual connection refusal preserved spec and previous preview", flush=True)
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", timeout=240)
        assert completed.returncode == 0, completed.stdout + completed.stderr
        restored = repository.load_state(task.task_id)
        assert restored.status == "completed"
        assert restored.unit_states[unit_id].unit_spec.model_dump_json() == saved_spec
        assert count_spec_calls(restored.unit_states[unit_id]) == spec_calls_before
        evidence = {"task_id": task.task_id, "status": restored.status, "spec_calls_before": spec_calls_before,
                    "spec_calls_after": count_spec_calls(restored.unit_states[unit_id]),
                    "published_attempt": restored.published_units[unit_id].published_attempt}
        (root / "interruption-verification.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(evidence, ensure_ascii=False), flush=True)
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait(timeout=30)
        repository.engine.dispose()


if __name__ == "__main__":
    main()
