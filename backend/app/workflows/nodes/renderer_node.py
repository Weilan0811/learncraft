from app.schemas.specs import LectureSpec, SlideDeckSpec
from app.schemas.state import ContentGenerationState
from app.workflows.nodes.helpers import build_progress, ensure_monotonic_progress
from app.workflows.nodes.unit_renderer_node import _build_partial_render_model


def lecture_renderer(state: ContentGenerationState) -> dict[str, object]:
    if not isinstance(state.content_spec, LectureSpec):
        raise ValueError("LectureSpec is required for lecture rendering")
    render_model = _build_partial_render_model(state, {key: unit.render_snapshot for key, unit in state.published_units.items()})
    return {
        "render_model": render_model,
        "current_node": "lecture_renderer",
        "progress": ensure_monotonic_progress(state.progress, build_progress(stage="rendering", current_node="lecture_renderer")),
    }


def slide_renderer(state: ContentGenerationState) -> dict[str, object]:
    if not isinstance(state.content_spec, SlideDeckSpec):
        raise ValueError("SlideDeckSpec is required for slide rendering")
    render_model = _build_partial_render_model(state, {key: unit.render_snapshot for key, unit in state.published_units.items()})
    return {
        "render_model": render_model,
        "current_node": "slide_renderer",
        "progress": ensure_monotonic_progress(state.progress, build_progress(stage="rendering", current_node="slide_renderer")),
    }


def interactive_html_renderer(state: ContentGenerationState) -> dict[str, object]:
    render_model = _build_partial_render_model(state, {key: unit.render_snapshot for key, unit in state.published_units.items()})
    return {
        "render_model": render_model,
        "current_node": "interactive_html_renderer",
        "progress": ensure_monotonic_progress(state.progress, build_progress(stage="rendering", current_node="interactive_html_renderer")),
    }


__all__ = ["lecture_renderer", "slide_renderer", "interactive_html_renderer"]
