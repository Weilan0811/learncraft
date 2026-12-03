from app.content_types.registry import get_content_type_profile
from app.schemas.specs import InteractiveHtmlSectionSpec, InteractiveHtmlSpec, LectureSection, LectureSpec, SlideDeckSpec, SlideSpecPage
from app.schemas.specs.interactive_html import InteractiveHtmlMeta
from app.schemas.state import ContentGenerationState
from app.workflows.nodes.helpers import build_progress, ensure_monotonic_progress


def assemble_content_spec(state: ContentGenerationState) -> dict[str, object]:
    if state.context.outline is None:
        raise ValueError("outline is missing")
    ordered_results = [state.published_units[unit.id] for unit in sorted(state.context.outline.units, key=lambda unit: unit.order) if unit.id in state.published_units]
    profile = get_content_type_profile(state.context.request.content_type)
    if profile.content_type == "slide_deck":
        slides = [result.unit_spec for result in ordered_results if isinstance(result.unit_spec, SlideSpecPage)]
        content_spec = SlideDeckSpec(
            id=f"deck_{state.request_id}",
            title=state.context.outline.title,
            metadata={"language": (state.context.normalized_request or {}).get("language", "zh-CN"), "outline_id": state.context.outline.id,
                      **(state.context.style_guide or {})},
            slides=slides,
        )
    elif profile.content_type == "interactive_html":
        sections = [result.unit_spec for result in ordered_results if isinstance(result.unit_spec, InteractiveHtmlSectionSpec)]
        content_spec = InteractiveHtmlSpec(
            lesson_id=f"lesson_{state.request_id}",
            title=state.context.outline.title,
            meta=InteractiveHtmlMeta(
                language=(state.context.normalized_request or {}).get("language", "zh-CN"),
                audience=state.context.outline.audience or "general",
                difficulty=(state.context.normalized_request or {}).get("difficulty", "introductory"),
            ),
            sections=sections,
        )
    else:
        sections = [result.unit_spec for result in ordered_results if isinstance(result.unit_spec, LectureSection)]
        content_spec = LectureSpec(
            id=f"lecture_{state.request_id}",
            title=state.context.outline.title,
            metadata={"language": (state.context.normalized_request or {}).get("language", "zh-CN"), "outline_id": state.context.outline.id},
            objectives=state.context.outline.learning_objectives,
            sections=sections,
        )
    return {
        "content_spec": content_spec,
        "current_node": "assemble_content_spec",
        "progress": ensure_monotonic_progress(
            state.progress,
            build_progress(
                stage="assembling_content",
                current_node="assemble_content_spec",
                completed_units=len(ordered_results),
                total_units=len(state.context.outline.units),
            ),
        ),
    }


__all__ = ["assemble_content_spec"]
