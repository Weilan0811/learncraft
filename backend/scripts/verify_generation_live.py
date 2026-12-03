import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import load_dotenv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, required=True)
    parser.add_argument("--types", nargs="+", default=["lecture"])
    parser.add_argument("--kb-provider", choices=["external", "local"], default="external")
    args = parser.parse_args()
    load_dotenv(args.env_file)
    os.environ["CONTENT_GENERATOR_KB_PROVIDER"] = args.kb_provider
    with TemporaryDirectory(prefix="quality-live-") as directory:
        root = Path(directory)
        os.environ["CONTENT_GENERATOR_STORAGE_ROOT"] = str(root / "storage")
        os.environ["CONTENT_GENERATOR_DEBUG_ROOT"] = str(root / "debug")
        os.environ["CONTENT_GENERATOR_LOG_ROOT"] = str(root / "logs")
        from app.core.config import get_settings
        from app.schemas.request import ContentGenerationRequest, GenerationOptions
        from app.services.task_repository import SQLModelTaskRepository
        from app.services.task_service import PersistentTaskService

        assert get_settings().provider_mode == "real", "验收需要配置真实服务"
        repository = SQLModelTaskRepository(database_url=f"sqlite:///{(root / 'tasks.db').as_posix()}")
        service = PersistentTaskService(repository=repository)
        try:
            for kind in args.types:
                request = ContentGenerationRequest(
                    content_type=kind, topic="数据库事务入门",
                    user_prompt="为初学者讲解事务如何避免保存一半的数据，给出一个转账例子。按该内容类型生成完整内容。篇幅简洁，讲义或幻灯片只需一个章节或一页；播客控制在一分钟以内。",
                    generation_options=GenerationOptions(section_count=1, slide_count=1, output_depth="brief", allow_fallback=False),
                )
                result = service.create_task(request)
                print(f"started {kind} {result.task_id}", flush=True)
                service.run_task(result.task_id)
                state = repository.load_state(result.task_id)
                print(json.dumps({"type": kind, "task_id": result.task_id, "status": state.status,
                                  "error_message": repository.get_task(result.task_id).error_message,
                                  "node": state.progress.current_node,
                                  "task_errors": [error.message for error in state.task_errors],
                                  "units": {key: {"status": unit.status, "stage": unit.next_stage,
                                                  "errors": [error.message for error in unit.errors]}
                                            for key, unit in state.unit_states.items()}}, ensure_ascii=False), flush=True)
                assert state.status == "completed"
                assert state.render_model is not None
                assert service.get_preview(result.task_id) is not None
        finally:
            repository.engine.dispose()


if __name__ == "__main__":
    main()
