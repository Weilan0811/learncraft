from app.schemas.observability import GenerationMetric
from tests.generated_examples import generated_state


def test_real_metrics_preserve_node_duration_and_provider_usage():
    state = generated_state("lecture")
    assert state.metrics
    assert all(metric.duration_ms >= 0 for metric in state.metrics if metric.duration_ms is not None)
    calls = [GenerationMetric.model_validate(call) for unit in state.unit_states.values()
             for call in unit.retrieval_record["model_calls"]]
    assert any(call.total_tokens and call.total_tokens > 0 for call in calls)
    assert all(call.provider and call.model for call in calls)
    assert all(GenerationMetric.model_validate_json(call.model_dump_json()) == call for call in calls)
