import pytest
from pydantic import ValidationError

from app.content_types.base import fixed_element_flags
from app.content_types.registry import get_content_type_profile
from app.core.config import get_settings
from app.schemas.request import ContentGenerationRequest, GenerationOptions
from app.schemas.state import GenerationContext, ContentGenerationState
from app.workflows.nodes.normalize_request_node import normalize_request


@pytest.mark.parametrize(
    ("content_type", "expect_images"),
    [
        ("lecture", True),
        ("slide_deck", True),
        ("social_post", True),
        ("podcast_script", False),
        ("interactive_html", False),
    ],
)
def test_fixed_element_flags_follow_content_type(content_type: str, expect_images: bool) -> None:
    flags = fixed_element_flags(get_content_type_profile(content_type).element_policy)

    assert flags == {
        "include_images": expect_images,
        "include_charts": False,
        "include_mindmap": False,
    }


def test_normalize_request_applies_fixed_element_policy() -> None:
    state = ContentGenerationState(request_id="task_legacy_options", context=GenerationContext(request=ContentGenerationRequest(content_type="lecture", topic="固定多模态", user_prompt="生成测试内容")))

    normalized = normalize_request(state)["context"].normalized_request

    assert normalized["include_images"] is True
    assert normalized["include_charts"] is False
    assert normalized["include_mindmap"] is False


def test_lecture_fixed_policy_keeps_one_image_per_section():
    from tests.generated_examples import generated_state
    state = generated_state("lecture")
    for section in state.content_spec.sections:
        assert len([item for item in section.required_elements if item.type == "image"]) == 1
    assert {element.type for unit in state.published_units.values() for element in unit.elements.values()} == {"image"}


def test_multimodal_switch_fields_are_removed_from_request_schema() -> None:
    for field in ("include_images", "include_charts", "include_mindmap"):
        with pytest.raises(ValidationError):
            GenerationOptions(**{field: True})
