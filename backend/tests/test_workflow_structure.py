import pytest

from app.schemas.outline import Outline, OutlineUnit
from app.schemas.request import ContentGenerationRequest
from app.schemas.state import ContentGenerationState, GenerationContext
from app.workflows.content_generation_graph import build_content_generation_graph
from app.workflows.nodes.generation_mode_node import route_generation_mode_choice
from app.workflows.nodes.unit_loop_node import initialize_units


def test_graph_has_no_unreachable_workflow_nodes():
    graph = build_content_generation_graph().get_graph()
    reached = {"__start__"}
    while True:
        following = reached | {edge.target for edge in graph.edges if edge.source in reached}
        if following == reached:
            break
        reached = following
    assert reached == set(graph.nodes)
    assert "__end__" in reached


@pytest.mark.parametrize("content_type", ["lecture", "slide_deck", "interactive_html", "social_post", "podcast_script"])
def test_registered_content_types_route_to_their_generation_mode(content_type):
    state = ContentGenerationState(request_id="route", context=GenerationContext(
        request=ContentGenerationRequest(content_type=content_type, topic="事务", user_prompt="解释事务"),
    ))
    assert route_generation_mode_choice(state) == ("direct" if content_type in {"social_post", "podcast_script"} else "unit_loop")


@pytest.mark.parametrize("content_type,unit_type", [("lecture", "section"), ("slide_deck", "slide"), ("interactive_html", "interactive_section")])
def test_common_initializer_preserves_outline_and_interactive_style(content_type, unit_type):
    outline = Outline(id="outline", content_type=content_type, title="事务", units=[
        OutlineUnit(id="unit_1", order=1, unit_type=unit_type, title="原子性", goal="完整提交", core_message="一起提交"),
    ])
    state = ContentGenerationState(request_id="initialize", context=GenerationContext(
        request=ContentGenerationRequest(content_type=content_type, topic="事务", user_prompt="解释事务"), outline=outline,
    ))
    update = initialize_units(state)
    assert update["target_unit_ids"] == ["unit_1"]
    assert update["unit_states"]["unit_1"].next_stage == "retrieval"
    if content_type == "interactive_html":
        assert update["context"].style_guide
    assert state.context.outline == outline
