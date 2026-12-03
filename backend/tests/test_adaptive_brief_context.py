import json
from functools import partial
from html import escape
from pathlib import Path

import pytest
from sqlmodel import Session

from app.core.task import TaskStatus
from app.exporters.html_exporter import HTMLExporter
from app.models import ContentGenerationArtifact
from app.schemas.export import ExportRequest
from app.schemas.learning import CreateSessionRequest, LearningEventPayload, SubmitEventRequest
from app.schemas.outline import Outline
from app.schemas.request import ContentGenerationRequest
from app.schemas.specs.interactive_html import InteractiveHtmlSectionSpec
from app.schemas.state import GenerationContext, ContentGenerationState, RenderUnitSnapshot, UnitExecutionState, PublishedUnit
from app.services.adaptive_brief_service import AdaptiveBriefService, load_lesson_context
from app.services.artifact_repository import ArtifactRepository
from app.services.learning_repository import SQLModelLearningRepository
from app.services.learning_service import LearningService
from app.services.storage_service import LocalStorageService
from app.services.task_repository import SQLModelTaskRepository
from app.workflows.nodes.assembler_node import assemble_content_spec
from app.workflows.nodes.renderer_node import interactive_html_renderer
from app.workflows.nodes.unit_renderer_node import _build_partial_render_model


@pytest.fixture
def saved_lesson(tmp_path):
    snapshot = json.loads(
        (Path(__file__).parent / "fixtures" / "interactive_learning_snapshot.json").read_text(encoding="utf-8")
    )
    database_url = f"sqlite:///{tmp_path / 'tasks.db'}"
    repository = SQLModelTaskRepository(database_url)
    repository.create_task(ContentGenerationRequest.model_validate(snapshot["request"]), task_id=snapshot["task_id"])
    with Session(repository.engine) as session:
        artifacts = ArtifactRepository(session)
        artifacts.upsert_artifact(snapshot["task_id"], "content_spec", snapshot["spec"])
        artifacts.upsert_artifact(snapshot["task_id"], "final_render", snapshot["final_render"])
        session.commit()
    yield snapshot, repository, database_url
    repository.engine.dispose()


@pytest.fixture
def lesson_state(saved_lesson):
    snapshot, _, _ = saved_lesson
    request = ContentGenerationRequest.model_validate(snapshot["request"])
    section = InteractiveHtmlSectionSpec.model_validate(snapshot["spec"]["sections"][0])
    unit = RenderUnitSnapshot(
        unit_id=section.section_id, order=1, content_type=request.content_type, status="rendered",
        render_fragment=snapshot["final_render"]["render_model"]["sections"][0],
    )
    return ContentGenerationState(
        request_id=snapshot["task_id"], status=TaskStatus.completed,
        context=GenerationContext(request=request, normalized_request=request.generation_options.model_dump(mode="json"), outline=Outline.model_validate(snapshot["outline"])),
        unit_states={section.section_id: UnitExecutionState(unit_id=section.section_id, order=1, unit_spec=section,
                                                          render_snapshot=unit, status="completed", completed_stage="publish", next_stage=None)},
        published_units={section.section_id: PublishedUnit(unit_id=section.section_id, order=1, published_attempt=1, unit_spec=section, render_snapshot=unit)},
    )


def test_partial_answers_survive_final_render_restart_and_export(saved_lesson, lesson_state, tmp_path) -> None:
    snapshot, repository, database_url = saved_lesson
    state = lesson_state
    state.partial_render_model = _build_partial_render_model(state, {key: published.render_snapshot for key, published in state.published_units.items()})
    repository.save_unit_snapshot(state.request_id, state)
    partial_id = state.partial_render_model.lesson_id
    learning = LearningService(SQLModelLearningRepository(repository.engine))
    session = learning.create_session(partial_id, CreateSessionRequest())
    section = next(iter(state.published_units.values())).unit_spec
    interaction = section.interaction_specs[0]
    answer = next(option for option in interaction.options if option.is_correct is False)
    learning.submit_event(partial_id, session.session_id, SubmitEventRequest(
        section_id=section.section_id, interaction_id=interaction.interaction_id,
        event_type=interaction.event_type,
        payload=LearningEventPayload(selected_option_ids=[answer.id], is_correct=answer.is_correct),
    ))

    state.content_spec = assemble_content_spec(state)["content_spec"]
    state.render_model = interactive_html_renderer(state)["render_model"]
    repository.save_state(state.request_id, state, changed_unit_ids=state.unit_states)
    repository.engine.dispose()

    restarted = SQLModelTaskRepository(database_url)
    try:
        learning = LearningService(SQLModelLearningRepository(restarted.engine))
        final_id = state.render_model.lesson_id
        assert partial_id == final_id == snapshot["spec"]["lesson_id"]
        assert learning.get_session_state(final_id, session.session_id).total_events == 1
        assert learning.build_summary(final_id, session.session_id).total_answered == 1
        second_session = learning.create_session(final_id, CreateSessionRequest())
        assert second_session.session_id != session.session_id
        assert learning.get_session_state(final_id, second_session.session_id).total_events == 0

        storage = LocalStorageService(storage_root=tmp_path / "exports")
        result = HTMLExporter(storage_service=storage, learning_service=learning).export(
            state.request_id, state.render_model,
            ExportRequest(export_type="html", export_options={"session_id": session.session_id}),
            content_spec=state.content_spec,
        )
        assert result.status == "success"
        html = storage.read_bytes(result.metadata["asset_id"]).decode("utf-8")
        assert session.session_id in html
        assert f"<strong>学生回答：</strong>{escape(answer.text)}" in html
    finally:
        restarted.engine.dispose()


def test_load_lesson_context_reads_saved_spec(saved_lesson) -> None:
    snapshot, repository, _ = saved_lesson
    spec = snapshot["spec"]
    section = spec["sections"][0]

    context = load_lesson_context(spec["lesson_id"], repository=repository)

    assert context.title == spec["title"]
    assert context.difficulty == spec["meta"]["difficulty"]
    assert context.section_titles == {section["section_id"]: section["title"]}
    assert context.concept_map == {
        interaction["interaction_id"]: interaction["target_concepts"]
        for interaction in section["interaction_specs"] if interaction["target_concepts"]
    }


def test_adaptive_brief_restores_original_request_after_restart(saved_lesson) -> None:
    snapshot, repository, database_url = saved_lesson
    lesson_id = snapshot["spec"]["lesson_id"]
    section = snapshot["spec"]["sections"][0]
    interaction = section["interaction_specs"][0]
    learning = LearningService(SQLModelLearningRepository(repository.engine))
    session = learning.create_session(lesson_id, CreateSessionRequest())
    learning.submit_event(
        lesson_id, session.session_id,
        SubmitEventRequest(
            section_id=section["section_id"],
            interaction_id=interaction["interaction_id"],
            event_type=interaction["event_type"],
            payload=LearningEventPayload(),
        ),
    )
    repository.engine.dispose()

    restarted = SQLModelTaskRepository(database_url)
    try:
        service = AdaptiveBriefService(
            LearningService(SQLModelLearningRepository(restarted.engine)),
            partial(load_lesson_context, repository=restarted),
        )
        brief = service.build(lesson_id, session.session_id)

        assert brief.evidence.total_answered == 1
        assert brief.model_dump(mode="json")["source_request"] == snapshot["request"]
    finally:
        restarted.engine.dispose()


@pytest.mark.parametrize("spec_state", ["missing", "invalid"])
def test_load_lesson_context_falls_back_to_saved_final_render(saved_lesson, spec_state) -> None:
    snapshot, repository, _ = saved_lesson
    artifact = repository.get_latest_artifact(snapshot["task_id"], "content_spec")
    with Session(repository.engine) as session:
        stored = session.get(ContentGenerationArtifact, artifact.artifact_id)
        if spec_state == "missing":
            session.delete(stored)
        else:
            stored.payload = {key: value for key, value in stored.payload.items() if key != "title"}
            session.add(stored)
        session.commit()

    render = snapshot["final_render"]["render_model"]
    section = render["sections"][0]
    context = load_lesson_context(f"partial_lesson_{snapshot['task_id']}", repository=repository)

    assert context.title == render["title"]
    assert context.section_titles == {section["section_id"]: section["title"]}
    assert context.concept_map == {
        interaction["interaction_id"]: interaction["target_concepts"]
        for interaction in section["interaction_manifest"] if interaction["target_concepts"]
    }
    assert context.source_request.model_dump(mode="json") == snapshot["request"]


@pytest.mark.parametrize("task_status", ["running", "failed"])
@pytest.mark.parametrize("final_state", ["missing", "invalid"])
def test_partial_render_supplies_context_and_weak_concepts(saved_lesson, lesson_state, task_status, final_state) -> None:
    snapshot, repository, _ = saved_lesson
    state = lesson_state
    state.status = TaskStatus(task_status)
    state.partial_render_model = _build_partial_render_model(state, {key: published.render_snapshot for key, published in state.published_units.items()})
    repository.save_state(state.request_id, state, changed_unit_ids=state.unit_states)
    spec_artifact = repository.get_latest_artifact(state.request_id, "content_spec")
    final_artifact = repository.get_latest_artifact(state.request_id, "final_render")
    with Session(repository.engine) as session:
        session.delete(session.get(ContentGenerationArtifact, spec_artifact.artifact_id))
        final = session.get(ContentGenerationArtifact, final_artifact.artifact_id)
        if final_state == "missing":
            session.delete(final)
        else:
            payload = final.payload.copy()
            payload["render_model"] = {
                key: value for key, value in payload["render_model"].items() if key != "lesson_id"
            }
            final.payload = payload
            session.add(final)
        session.commit()

    lesson_id = state.partial_render_model.lesson_id
    section = next(iter(state.published_units.values())).unit_spec
    interaction = section.interaction_specs[0]
    answer = next(option for option in interaction.options if option.is_correct is False)
    learning = LearningService(SQLModelLearningRepository(repository.engine))
    session = learning.create_session(lesson_id, CreateSessionRequest())
    learning.submit_event(lesson_id, session.session_id, SubmitEventRequest(
        section_id=section.section_id, interaction_id=interaction.interaction_id,
        event_type=interaction.event_type,
        payload=LearningEventPayload(selected_option_ids=[answer.id], is_correct=answer.is_correct),
    ))
    context = load_lesson_context(lesson_id, repository=repository)
    brief = AdaptiveBriefService(learning, partial(load_lesson_context, repository=repository)).build(
        lesson_id, session.session_id,
    )

    assert context.title == state.partial_render_model.title
    assert context.section_titles == {section.section_id: section.title}
    assert context.concept_map[interaction.interaction_id] == interaction.target_concepts
    assert set(brief.weak_concepts) == set(interaction.target_concepts)
    assert brief.review_sections == [section.section_id]
    assert section.title in brief.focus_prompt
    assert brief.source_request.model_dump(mode="json") == snapshot["request"]


@pytest.mark.parametrize("difficulty", ["intermediate", "advanced"])
def test_assembly_preserves_requested_difficulty(lesson_state, difficulty) -> None:
    state = lesson_state
    state.context.normalized_request["difficulty"] = difficulty

    spec = assemble_content_spec(state)["content_spec"]

    assert spec.meta.difficulty == difficulty


@pytest.mark.parametrize("original", ["intermediate", "advanced"])
@pytest.mark.parametrize("outcomes,override,expected", [
    ([True, True, False], None, None),
    ([None], None, None),
    ([True], None, "advanced"),
    ([False], None, "introductory"),
    ([False], "advanced", "advanced"),
])
def test_brief_difficulty_uses_saved_request_with_historical_spec(saved_lesson, original, outcomes, override, expected) -> None:
    snapshot, repository, _ = saved_lesson
    request = ContentGenerationRequest.model_validate(snapshot["request"])
    request.generation_options.difficulty = original
    repository.update_task(snapshot["task_id"], request_payload=request.model_dump(mode="json"))
    assert repository.get_latest_artifact(snapshot["task_id"], "content_spec").payload["meta"]["difficulty"] == "introductory"
    lesson_id = snapshot["spec"]["lesson_id"]
    section = InteractiveHtmlSectionSpec.model_validate(snapshot["spec"]["sections"][0])
    interaction = section.interaction_specs[0]
    learning = LearningService(SQLModelLearningRepository(repository.engine))
    session = learning.create_session(lesson_id, CreateSessionRequest())
    for correctness in outcomes:
        if correctness is None:
            payload = LearningEventPayload()
        else:
            answer = next(option for option in interaction.options if option.is_correct is correctness)
            payload = LearningEventPayload(selected_option_ids=[answer.id], is_correct=correctness)
        learning.submit_event(lesson_id, session.session_id, SubmitEventRequest(
            section_id=section.section_id, interaction_id=interaction.interaction_id,
            event_type=interaction.event_type, payload=payload,
        ))

    context = load_lesson_context(lesson_id, repository=repository)
    brief = AdaptiveBriefService(learning, partial(load_lesson_context, repository=repository)).build(
        lesson_id, session.session_id, difficulty=override,
    )

    assert context.difficulty == original
    assert brief.source_request.generation_options.difficulty == original
    assert brief.suggested_difficulty == (expected or original)
    if outcomes == [True, True, False]:
        assert brief.evidence.accuracy == 0.667
