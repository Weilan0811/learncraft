import pytest

from app.schemas.outline import Outline, OutlineUnit
from app.schemas.request import ContentGenerationRequest
from app.schemas.specs import LectureSection, TextBlock
from app.schemas.state import ContentGenerationState, GenerationContext, UnitExecutionState
from app.services.task_repository import SQLModelTaskRepository
from app.workflows.parallel_units import generate_units_parallel


@pytest.mark.parametrize("concurrency", [1, 2])
def test_render_recovery_queue_preserves_order_and_isolates_failure(tmp_path, concurrency):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'queue.db').as_posix()}")
    request = ContentGenerationRequest(content_type="lecture", topic="数据库事务", user_prompt="解释原子性和一致性")
    task = repository.create_task(request)
    outline = Outline(id="outline", content_type="lecture", title=request.topic, units=[
        OutlineUnit(id=f"unit_{order}", order=order, unit_type="section", title=f"事务场景 {order}",
                    goal="理解完整保存", core_message="事务内的数据一起提交")
        for order in range(1, 7)
    ])
    units = {unit.id: UnitExecutionState(
        unit_id=unit.id, order=unit.order, completed_stage="elements", next_stage="render",
        unit_spec=LectureSection(
            id=f"lecture_{unit.id}", outline_unit_id=unit.id, order=unit.order,
            title=unit.title, summary=unit.core_message, learning_goal=unit.goal,
            blocks=[TextBlock(id=f"text_{unit.id}", title="转账", content="转出和转入在同一事务中提交，失败时撤销这笔转账。")],
        ),
    ) for unit in outline.units}
    # 缺少正文的实际无效输入应独立失败，其余章节继续渲染与保存。
    units["unit_2"].unit_spec = None
    state = ContentGenerationState(request_id=task.task_id, context=GenerationContext(request=request, outline=outline),
                                   unit_states=units, target_unit_ids=list(units), status="running")
    try:
        update = generate_units_parallel(state, concurrency=concurrency, config={"configurable": {
            "persist_unit_execution": repository.save_unit_execution,
            "persist_unit_snapshot": repository.save_unit_snapshot,
        }})
        restored = repository.get_unit_executions(task.task_id)
        assert restored["unit_2"].status == "failed"
        assert restored["unit_2"].next_stage == "render"
        assert all(unit.status == "completed" for key, unit in restored.items() if key != "unit_2")
        assert [section.id for section in update["partial_render_model"].sections] == [
            f"lecture_unit_{order}" for order in [1, 3, 4, 5, 6]
        ]
        timeline = sorted((event.created_at, 1 if event.type == "unit_started" else -1)
                          for event in update["stream_events"])
        active = maximum = 0
        for _, change in timeline:
            active += change
            maximum = max(maximum, active)
        assert active == 0
        assert maximum <= concurrency
        if concurrency > 1:
            assert maximum > 1
            starts = {event.unit_id: event.created_at for event in update["stream_events"] if event.type == "unit_started"}
            finishes = {event.unit_id: event.created_at for event in update["stream_events"] if event.type != "unit_started"}
            assert any(starts[key] < finishes[earlier]
                       for key in list(units)[concurrency:] for earlier in list(units)[:concurrency])
        assert not any(unit.retrieval_record.get("model_calls") for unit in restored.values())
    finally:
        repository.engine.dispose()


def test_empty_recovery_queue_has_no_events():
    state = ContentGenerationState(request_id="empty", context=GenerationContext(
        request=ContentGenerationRequest(content_type="lecture", topic="事务", user_prompt="解释事务"),
    ))
    assert generate_units_parallel(state, concurrency=1)["stream_events"] == []
