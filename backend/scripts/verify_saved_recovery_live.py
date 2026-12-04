import argparse
import json
import os
from pathlib import Path

from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--unit-id", required=True)
    parser.add_argument("--operation", choices=["unit_retry", "unit_regeneration"], default="unit_retry")
    args = parser.parse_args()
    load_dotenv(args.env_file)
    root = args.workspace.resolve()
    os.environ["CONTENT_GENERATOR_KB_PROVIDER"] = "external"
    for key, path in {"STORAGE_ROOT": root / "storage", "DEBUG_ROOT": root / "debug", "LOG_ROOT": root / "logs"}.items():
        os.environ[f"CONTENT_GENERATOR_{key}"] = str(path)
    from app.services.task_repository import SQLModelTaskRepository
    from app.services.task_event_store import TaskEventStore
    from app.services.unit_recovery_service import submit_operation, execute_operation

    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(root / 'tasks.db').as_posix()}")
    events = TaskEventStore(root / "logs")
    try:
        accepted = submit_operation(repository, events, args.task_id, args.operation, args.unit_id)
        print(accepted.model_dump_json(), flush=True)
        execute_operation(repository, events, args.task_id)
        state = repository.load_state(args.task_id)
        print(json.dumps({"task_id": state.request_id, "status": state.status,
                          "errors": [error.message for unit in state.unit_states.values() for error in unit.errors]}, ensure_ascii=False), flush=True)
        assert state.status == "completed"
    finally:
        repository.engine.dispose()


if __name__ == "__main__":
    main()
