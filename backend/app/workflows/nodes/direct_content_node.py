from datetime import UTC, datetime
from uuid import uuid4

from app.generators.podcast_generator import PodcastGenerator
from app.generators.social_post_generator import SocialPostGenerator
from app.renderers.podcast_renderer import PodcastRenderer
from app.renderers.social_post_renderer import SocialPostRenderer, to_wechat_claw_article
from app.schemas.specs import PodcastSpec, SocialPostSpec
from app.schemas.state import ContentGenerationState, TaskStreamEvent, WorkflowError
from app.validators.podcast_validator import PodcastValidator
from app.validators.social_post_validator import SocialPostValidator
from app.workflows.nodes.helpers import build_progress, ensure_monotonic_progress, report_from_issues, report_from_messages, task_validation_errors


def generate_direct_content(state: ContentGenerationState) -> dict[str, object]:
    if state.context.request.content_type not in {"social_post", "podcast_script"}:
        raise ValueError(f"Unsupported direct content type: {state.context.request.content_type}")
    try:
        spec = PodcastGenerator().generate(state) if state.context.request.content_type == "podcast_script" else SocialPostGenerator().generate(state)
    except Exception as exc:
        error = str(exc)
        return {
            "task_errors": [*state.task_errors, WorkflowError(stage="generate_direct_content", code=type(exc).__name__, message=error)],
            "content_validation_report": report_from_messages([error]),
            "current_node": "generate_direct_content",
            "progress": ensure_monotonic_progress(
                state.progress,
                build_progress(stage="generating_direct_content", current_node="generate_direct_content"),
            ),
        }
    event = TaskStreamEvent(
        event_id=f"event_{uuid4().hex[:12]}",
        task_id=state.request_id,
        type="direct_spec_ready",
        payload=_direct_spec_payload(spec),
        created_at=datetime.now(UTC).isoformat(),
    )
    return {
        "content_spec": spec,
        "stream_events": [*state.stream_events, event],
        "current_node": "generate_direct_content",
        "progress": _direct_progress(state, "generating_direct_content", "generate_direct_content", spec=spec),
    }


def validate_direct_content(state: ContentGenerationState) -> dict[str, object]:
    if isinstance(state.content_spec, PodcastSpec):
        report = PodcastValidator().validate_pre_render(state.content_spec)
        return {
            "content_spec": state.content_spec.model_copy(update={"validation_report": report}),
            "content_validation_report": report_from_issues(report.issues),
            "task_errors": task_validation_errors(state, "direct_validation", report_from_issues(report.issues)),
            "current_node": "validate_direct_content",
            "progress": ensure_monotonic_progress(state.progress, build_progress(stage="validating_direct_content", current_node="validate_direct_content")),
        }
    if not isinstance(state.content_spec, SocialPostSpec):
        return {"content_validation_report": report_from_messages([error.message for error in state.task_errors]),
                "current_node": "validate_direct_content"}
    validator = SocialPostValidator()
    available_chunk_ids = {chunk.id for chunk in state.context.planning_chunks}
    pre_report = validator.validate_pre_assets(state.content_spec, available_chunk_ids=available_chunk_ids)
    article_json = to_wechat_claw_article(state.content_spec)
    spec = state.content_spec.model_copy(update={"article_json": article_json, "validation_report": pre_report})
    final_report = validator.validate_final(spec)
    return {
        "content_spec": spec.model_copy(update={"validation_report": final_report if final_report.issues else pre_report}),
        "content_validation_report": report_from_issues(final_report.issues),
        "task_errors": task_validation_errors(state, "direct_validation", report_from_issues(final_report.issues)),
        "current_node": "validate_direct_content",
        "progress": ensure_monotonic_progress(state.progress, build_progress(stage="validating_direct_content", current_node="validate_direct_content")),
    }


def route_after_direct_validation(state: ContentGenerationState) -> str:
    report = state.content_validation_report
    return "pass" if report is not None and report.passed else "fail"


def render_direct_content(state: ContentGenerationState) -> dict[str, object]:
    if isinstance(state.content_spec, PodcastSpec):
        render_model = PodcastRenderer().render(state.content_spec)
        report = PodcastValidator().validate_final_render(render_model)
        segment_events = [
            TaskStreamEvent(
                event_id=f"event_{uuid4().hex[:12]}",
                task_id=state.request_id,
                type="audio_segment_ready",
                unit_id=segment.segment_id,
                payload={
                    "segment_id": segment.segment_id,
                    "speaker": segment.speaker,
                    "voice": segment.voice,
                    "audio_url": segment.audio_url,
                    "status": segment.status,
                    "retry_count": segment.retry_count,
                },
                created_at=datetime.now(UTC).isoformat(),
            )
            for segment in render_model.segments
        ]
        event = TaskStreamEvent(
            event_id=f"event_{uuid4().hex[:12]}",
            task_id=state.request_id,
            type="direct_render_ready",
            payload={
                "title": render_model.title,
                "audio_segment_count": len(render_model.segments),
                "final_audio_url": render_model.final_audio_url,
            },
            created_at=datetime.now(UTC).isoformat(),
        )
        return {
            "render_model": render_model,
            "partial_render_model": render_model,
            "content_validation_report": report_from_issues(report.issues),
            "task_errors": task_validation_errors(state, "direct_render", report_from_issues(report.issues)),
            "stream_events": [*state.stream_events, *segment_events, event],
            "current_node": "render_direct_content",
            "progress": _direct_progress(state, "rendering", "render_direct_content", rendered=render_model),
        }
    if not isinstance(state.content_spec, SocialPostSpec):
        raise ValueError("SocialPostSpec is required for direct rendering")
    render_model = SocialPostRenderer().render(state.content_spec)
    validator = SocialPostValidator()
    final_report = validator.validate_final(
        state.content_spec.model_copy(update={"article_json": render_model.article_json}),
        html=render_model.html,
    )
    event = TaskStreamEvent(
        event_id=f"event_{uuid4().hex[:12]}",
        task_id=state.request_id,
        type="direct_render_ready",
        payload={"title": render_model.title, "template": render_model.template},
        created_at=datetime.now(UTC).isoformat(),
    )
    return {
        "render_model": render_model,
        "partial_render_model": render_model,
        "content_validation_report": report_from_issues(final_report.issues),
        "task_errors": task_validation_errors(state, "direct_render", report_from_issues(final_report.issues)),
        "stream_events": [*state.stream_events, event],
        "current_node": "render_direct_content",
        "progress": _direct_progress(state, "rendering", "render_direct_content", rendered=render_model),
    }




def _direct_spec_payload(spec: SocialPostSpec | PodcastSpec) -> dict[str, object]:
    if isinstance(spec, PodcastSpec):
        return {
            "title": spec.title,
            "segment_count": len(spec.segments),
            "voices": {"Person1": spec.voice_config.person1_voice, "Person2": spec.voice_config.person2_voice},
        }
    return {"title": spec.title, "image_slots": len(spec.image_slots)}


def _direct_progress(state, stage, node, spec=None, rendered=None):
    progress = ensure_monotonic_progress(state.progress, build_progress(stage, node))
    spec = spec or state.content_spec
    if isinstance(spec, SocialPostSpec):
        progress.total_resources = len(spec.image_assets)
        progress.completed_resources = sum(asset.status in {"generated", "uploaded"} for asset in spec.image_assets)
    elif isinstance(spec, PodcastSpec):
        progress.total_resources = len(spec.segments)
        progress.completed_resources = sum(segment.status == "generated" for segment in rendered.segments) if rendered else 0
    return progress




__all__ = [
    "generate_direct_content",
    "validate_direct_content",
    "route_after_direct_validation",
    "render_direct_content",
]
