from datetime import UTC, datetime

from app.core.debug_artifacts import WorkflowDebugArtifacts
from app.renderers.interactive_html_composer import InteractiveHtmlComposer
from app.renderers.interactive_html_explanation_composer import ExplanationHtmlRenderError
from app.renderers.interactive_html_renderer import InteractiveHtmlRenderer
from app.renderers.lecture_renderer import LectureRenderer
from app.renderers.slide_renderer import SlideRenderer
from app.schemas.render import (
    InteractiveHtmlRenderModel,
    InteractiveHtmlRenderedUnit,
    LectureRenderModel,
    LectureRenderSection,
    SlidePageModel,
    SlideRenderModel,
)
from app.schemas.specs import InteractiveHtmlSectionSpec, InteractiveHtmlSpec, LectureSection, LectureSpec, SlideDeckSpec, SlideSpecPage
from app.schemas.specs.interactive_html import InteractiveHtmlMeta
from app.schemas.specs.interactive_html_style import DEFAULT_INTERACTIVE_HTML_STYLE_GUIDE, InteractiveHtmlCourseStyleGuide
from app.schemas.state import ContentGenerationState, RenderUnitSnapshot, UnitGenerationInput


def render_unit(state: UnitGenerationInput, repair_context: dict | None = None) -> dict[str, object]:
    spec = state.unit.unit_spec
    elements = list(state.unit.elements.values())
    if isinstance(spec, LectureSection):
        fragment = LectureRenderer().render_unit(spec, elements).model_dump(mode="json")
    elif isinstance(spec, InteractiveHtmlSectionSpec):
        try:
            fragment = InteractiveHtmlComposer().compose_unit(
                spec, get_or_build_style_guide(state), state.unit.retrieval_context or None, repair_context,
            ).model_dump(mode="json")
        except ExplanationHtmlRenderError as exc:
            failed = exc.rendered.model_dump(mode="json")
            state.unit.render_snapshot = RenderUnitSnapshot(
                unit_id=state.unit.unit_id, order=state.unit.order, content_type="interactive_html",
                status="failed", render_fragment=failed, updated_at=datetime.now(UTC).isoformat(),
                errors=[str(exc)],
            )
            WorkflowDebugArtifacts(state.request_id).write_render_failure(
                state.unit.unit_id, state.unit.attempt, failed, exc.issues,
            )
            raise
    elif isinstance(spec, SlideSpecPage):
        deck = SlideDeckSpec(id=f"deck_{state.request_id}", title=state.context.outline.title,
                             metadata={"language": state.context.normalized_request.get("language", "zh-CN"),
                                       **(state.context.style_guide or {})}, slides=[spec])
        fragment = SlideRenderer().render_unit(spec, elements, deck).model_dump(mode="json")
    else:
        raise ValueError("章节正文尚未生成")
    return build_render_unit_update(state, fragment)


def build_render_unit_update(state: UnitGenerationInput, fragment: dict[str, object]) -> dict[str, object]:
    return {"render_snapshot": RenderUnitSnapshot(
        unit_id=state.unit.unit_id, order=state.unit.order,
        content_type=state.context.request.content_type, status="rendered",
        render_fragment=fragment, updated_at=datetime.now(UTC).isoformat(),
    )}


def get_or_build_style_guide(state) -> InteractiveHtmlCourseStyleGuide:
    if state.context.style_guide:
        return InteractiveHtmlCourseStyleGuide.model_validate(state.context.style_guide)
    return DEFAULT_INTERACTIVE_HTML_STYLE_GUIDE


def _build_partial_render_model(state: ContentGenerationState, render_units: dict[str, RenderUnitSnapshot]):
    ordered = sorted(render_units.values(), key=lambda snapshot: snapshot.order)
    if state.context.request.content_type == "slide_deck":
        pages = [SlidePageModel.model_validate(snapshot.render_fragment) for snapshot in ordered if snapshot.status == "rendered"]
        spec = SlideDeckSpec(id=f"deck_{state.request_id}", title=state.context.outline.title,
                             metadata=state.context.style_guide or {}, slides=[])
        return SlideRenderer().assemble(spec, pages)
    if state.context.request.content_type == "interactive_html":
        rendered_units = [
            InteractiveHtmlRenderedUnit.model_validate(snapshot.render_fragment)
            for snapshot in ordered
            if snapshot.status == "rendered"
        ]
        style_guide = get_or_build_style_guide(state)
        return InteractiveHtmlRenderer().assemble(
            lesson_id=f"lesson_{state.request_id}",
            title=state.context.outline.title if state.context.outline else state.context.request.topic,
            rendered_units=rendered_units,
            style_guide=style_guide,
            meta={"regenerated_units": {key: published.published_attempt
                                        for key, published in state.published_units.items()
                                        if published.published_attempt > 1}},
        )
    sections = [LectureRenderSection.model_validate(snapshot.render_fragment) for snapshot in ordered if snapshot.status == "rendered"]
    spec = LectureSpec(
        id=f"partial_lecture_{state.request_id}",
        title=state.context.outline.title if state.context.outline else state.context.request.topic,
        objectives=state.context.outline.learning_objectives if state.context.outline else [],
        sections=[],
    )
    return LectureRenderer().assemble(spec, sections)
