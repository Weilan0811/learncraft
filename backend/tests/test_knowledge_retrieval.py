import pytest

from app.schemas.state import UnitGenerationInput
from app.services.rag_service import get_rag_service
from app.services.task_repository import SQLModelTaskRepository
from app.services.task_service import PersistentTaskService
from app.workflows.nodes.retriever_node import retrieve_for_planning, retrieve_for_unit
from tests.generated_examples import generated_state, persist_generated_task


def test_disabled_retrieval_keeps_planning_and_unit_context_empty():
    state = generated_state("lecture")
    result = get_rag_service().retrieve(state.context.request, stage="planning")
    assert result.chunks == [] and result.status.state == "disabled"
    planning = retrieve_for_planning(state)
    assert planning["context"].planning_chunks == []
    unit = next(iter(state.unit_states.values()))
    update = retrieve_for_unit(UnitGenerationInput(request_id=state.request_id, context=state.context, unit=unit))
    assert update["retrieval_context"] == []
    assert update["retrieval_record"]["status"]["state"] == "disabled"


@pytest.mark.parametrize("kind", ["lecture", "slide_deck", "interactive_html", "social_post", "podcast_script"])
def test_real_generation_examples_complete_without_invented_references(kind):
    state = generated_state(kind)
    assert state.context.retrieval_status.state == "disabled"
    assert not state.context.planning_chunks
    if kind == "social_post":
        assert all(not section.citation_refs for section in state.content_spec.draft.sections)
        assert all(not section.evidence_refs for section in state.content_spec.outline.sections)


def test_task_and_preview_expose_actual_knowledge_status(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'knowledge.db').as_posix()}")
    try:
        task_id, state = persist_generated_task(repository)
        service = PersistentTaskService(repository=repository)
        assert service.get_task(task_id).knowledge_base.status == "disabled"
        assert service.get_preview(task_id).knowledge_base.status == "disabled"
    finally:
        repository.engine.dispose()
