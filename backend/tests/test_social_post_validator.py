from app.renderers.social_post_renderer import to_wechat_claw_article
from app.validators.social_post_validator import SocialPostValidator
from app.workflows.nodes.direct_content_node import validate_direct_content
from tests.generated_examples import generated_state


def test_real_social_output_passes_structure_and_render_validation():
    state = generated_state("social_post")
    assert SocialPostValidator().validate_pre_assets(state.content_spec, available_chunk_ids=set()).ok
    assert SocialPostValidator().validate_final(state.content_spec, html=state.render_model.html).ok
    assert validate_direct_content(state)["content_validation_report"].passed


def test_duplicate_slots_and_invalid_target_are_rejected():
    spec = generated_state("social_post").content_spec
    spec.image_slots.append(spec.image_slots[0].model_copy(update={"target_path": "sections[99].image"}))
    report = SocialPostValidator().validate_pre_assets(spec, available_chunk_ids=set())
    assert not report.ok
    assert any("unique" in issue.message for issue in report.issues)
    assert any("target_path" in issue.message for issue in report.issues)


def test_missing_required_cover_is_reported_once():
    state = generated_state("social_post")
    spec = state.content_spec
    cover = next(slot for slot in spec.image_slots if slot.slot_id == "cover")
    cover.required = True
    spec.image_assets = [asset for asset in spec.image_assets if asset.slot_id != "cover"]
    result = validate_direct_content(state)
    issues = result["content_validation_report"].issues
    assert sum("required image slot cover" in issue.message for issue in issues) == 1
