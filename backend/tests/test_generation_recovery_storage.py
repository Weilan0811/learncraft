import pytest

from app.schemas.request import AttachmentDoc, ContentGenerationRequest, GenerationOptions
from app.schemas.state import (
    GenerationContext,
    TaskExecution,
    UnitExecutionState,
    ValidationIssue,
    ValidationReport,
    WorkflowError,
)
from app.services.task_repository import SQLModelTaskRepository


@pytest.mark.parametrize("content_type", ["lecture", "slide_deck", "interactive_html", "social_post", "podcast_script"])
def test_context_survives_database_reopen(tmp_path, content_type):
    database_url = f"sqlite:///{(tmp_path / 'recovery.db').as_posix()}"
    repository = SQLModelTaskRepository(database_url=database_url)
    request = ContentGenerationRequest(
        content_type=content_type, topic="学习状态保存", user_prompt="解释数据库如何保存执行进度",
        system_prompt="使用中文", kb_mode="materials_only",
        attachments=[AttachmentDoc(filename="notes.md", content="事务成功后才能发布结果。")],
        generation_options=GenerationOptions(allow_fallback=False),
        generation_options_fields_set=["allow_fallback"],
    )
    task = repository.create_task(request)
    context = GenerationContext(request=request, normalized_request={"allow_fallback": False, "language": "zh-CN"})
    repository.save_generation_context(task.task_id, context)
    repository.engine.dispose()

    reopened = SQLModelTaskRepository(database_url=database_url)
    assert reopened.get_generation_context(task.task_id) == context
    reopened.engine.dispose()


def test_failed_stage_and_warning_survive_database_reopen(tmp_path):
    database_url = f"sqlite:///{(tmp_path / 'stages.db').as_posix()}"
    repository = SQLModelTaskRepository(database_url=database_url)
    task = repository.create_task(ContentGenerationRequest(content_type="lecture", topic="状态保存", user_prompt="解释恢复"))
    warning = ValidationReport(issues=[ValidationIssue(
        severity="warning", path="sections[0].citations", message="引用资料为空", suggestion="补充相关资料",
    )])
    failure = WorkflowError(stage="render", code="render_failed", message="渲染结果未通过校验")
    unit = UnitExecutionState(
        unit_id="unit_1", order=1, status="failed", completed_stage="elements", next_stage="render",
        spec_validation_report=warning, errors=[failure], retry_counts={"render_repair": 1},
    )
    execution = TaskExecution(target_unit_ids=["unit_1"], content_validation_report=warning)
    repository.save_unit_execution(task.task_id, unit)
    repository.save_task_execution(task.task_id, execution)
    repository.engine.dispose()

    reopened = SQLModelTaskRepository(database_url=database_url)
    restored = reopened.get_unit_executions(task.task_id)["unit_1"]
    assert restored == unit
    assert restored.spec_validation_report.passed
    assert reopened.get_task_execution(task.task_id) == execution
    reopened.engine.dispose()
