from app.schemas.outline import Outline, OutlineUnit
from app.schemas.render import LectureRenderModel, LectureRenderSection
from app.schemas.request import ContentGenerationRequest
from app.schemas.specs import LectureSection, LectureSpec, TextBlock
from app.schemas.state import (
    ContentGenerationState, GenerationContext, PublishedUnit, RenderUnitSnapshot,
    UnitExecutionState, WorkflowError,
)
from app.workflows.finalization import finalize_units
from app.workflows.nodes.finalizer_node import fail_task
from app.renderers.lecture_renderer import LectureRenderer


def chapter_state():
    request = ContentGenerationRequest(content_type="lecture", topic="事务", user_prompt="解释完整提交")
    outline = Outline(id="outline", content_type="lecture", title="事务", units=[
        OutlineUnit(id="unit_1", order=1, unit_type="section", title="原子性", goal="完整提交", core_message="一起提交或撤销"),
    ])
    section = LectureSection(id="lecture_unit_1", outline_unit_id="unit_1", order=1, title="原子性", summary="一起提交", blocks=[
        TextBlock(id="intro", title="转账", content="转出和转入在同一事务中提交。"),
    ])
    render_section = LectureRenderer().render_unit(section, [])
    snapshot = RenderUnitSnapshot(unit_id="unit_1", order=1, content_type="lecture", status="rendered",
                                  render_fragment=render_section.model_dump(mode="json"))
    return ContentGenerationState(
        request_id="task_outcome", context=GenerationContext(request=request, outline=outline),
        unit_states={"unit_1": UnitExecutionState(unit_id="unit_1", order=1, status="completed", next_stage=None,
                                                 completed_stage="publish", unit_spec=section, render_snapshot=snapshot)},
        published_units={"unit_1": PublishedUnit(unit_id="unit_1", order=1, published_attempt=1,
                                                 unit_spec=section, render_snapshot=snapshot)},
    )


def test_failed_regeneration_keeps_last_published_chapter():
    state = chapter_state()
    state.unit_states["unit_1"].status = "failed"
    state.unit_states["unit_1"].attempt = 2
    result = finalize_units(state)
    assert result["status"] == "partial_failed"
    assert result["stream_events"][-1].type == "task_partial_failed"
    assert result["progress"].failed_units == 1
    assert state.published_units["unit_1"].published_attempt == 1


def test_invalid_candidate_keeps_previous_complete_artifacts():
    state = chapter_state()
    state.content_spec = LectureSpec(id="previous", title="上次成功内容")
    state.render_model = LectureRenderModel(title="上次成功内容", sections=[])
    state.published_units.clear()
    result = finalize_units(state)
    assert result["status"] == "failed"
    assert not result["content_validation_report"].passed
    assert "content_spec" not in result
    assert "render_model" not in result
    assert state.content_spec.id == "previous"


def test_valid_finalization_clears_resolved_errors():
    state = chapter_state()
    state.task_errors = [WorkflowError(stage="content", code="validation_failed", message="上次未完成")]
    result = finalize_units(state)
    assert result["status"] == "completed"
    assert not result["task_errors"]
    assert result["render_model"].sections[0].id == "lecture_unit_1"
    assert result["content_spec"].sections[0].outline_unit_id == "unit_1"


def test_outline_failure_remains_task_failure():
    state = chapter_state()
    state.unit_states.clear()
    state.task_errors = [WorkflowError(stage="outline", code="validation_failed", message="大纲未通过校验")]
    result = fail_task(state)
    assert result["status"] == "failed"
    assert result["stream_events"][-1].type == "task_failed"
