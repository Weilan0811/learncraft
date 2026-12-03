import pytest

from app.schemas.state import UnitGenerationInput
from app.workflows.nodes.mindmap_element_node import validate_mindmap_markdown
from app.workflows.nodes.validator_node import validate_outline, validate_unit_spec, validate_unit
from tests.generated_examples import generated_state


@pytest.mark.parametrize("kind", ["lecture", "slide_deck", "interactive_html"])
def test_real_planning_and_unit_outputs_pass_production_validators(kind):
    state = generated_state(kind)
    assert validate_outline(state)["outline_validation_report"].passed
    for unit in state.unit_states.values():
        inputs = UnitGenerationInput(request_id=state.request_id, context=state.context, unit=unit)
        assert validate_unit_spec(inputs)["spec_validation_report"].passed
        assert validate_unit(inputs)["unit_validation_report"].passed


def test_mindmap_validation_accepts_hierarchy_and_rejects_html():
    assert not validate_mindmap_markdown("# 事务\n## 原子性\n## 一致性\n## 隔离性")
    assert validate_mindmap_markdown("<h1>事务</h1>")
