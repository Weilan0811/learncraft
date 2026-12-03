import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter, ValidationError

from app.schemas.render import RenderModel
from app.schemas.request import ContentGenerationRequest, GenerationOptions
from app.schemas.specs import ContentSpec
from app.schemas.state import ContentGenerationState, GenerationContext, UnitExecutionState, PublishedUnit, RenderUnitSnapshot
from app.services.task_repository import SQLModelTaskRepository
from app.workflows.parallel_units import process_unit_pipeline
from app.workflows.nodes.renderer_node import lecture_renderer, slide_renderer, interactive_html_renderer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("artifacts", type=Path)
    args = parser.parse_args()
    found = {}
    # 读取已有生成产物，重新保存到独立数据库，不修改原任务。
    for path in args.artifacts.glob("*/final_state.json"):
        raw = json.loads(path.read_text(encoding="utf-8"))
        kind = raw.get("content_type")
        if kind in found or not raw.get("content_spec") or not raw.get("render_model"):
            continue
        try:
            request_payload = dict(raw["raw_request"])
            # 历史验证资料含已删除的素材开关，只读取当前公开请求支持的参数。
            request_payload["generation_options"] = {
                key: value for key, value in request_payload.get("generation_options", {}).items()
                if key in GenerationOptions.model_fields
            }
            request = ContentGenerationRequest.model_validate(request_payload)
            spec = TypeAdapter(ContentSpec).validate_python(raw["content_spec"])
            render = TypeAdapter(RenderModel).validate_python(raw["render_model"])
        except ValidationError:
            continue
        found[kind] = (raw, request, spec, render, path.parent.name)
        if len(found) == 5:
            break
    assert set(found) == {"lecture", "slide_deck", "interactive_html", "social_post", "podcast_script"}, set(found)
    with TemporaryDirectory(prefix="quality-recovery-") as directory:
        database_url = f"sqlite:///{(Path(directory) / 'recovery.db').as_posix()}"
        for kind, (raw, request, spec, render, original_id) in found.items():
            repository = SQLModelTaskRepository(database_url=database_url)
            task = repository.create_task(request)
            context = GenerationContext(
                request=request, normalized_request=raw["normalized_request"],
                outline=raw.get("outline"), planning_chunks=raw.get("planning_chunks", []),
                style_guide=raw.get("style_guide"),
            )
            state = ContentGenerationState(
                request_id=task.task_id, context=context, content_spec=spec, render_model=render,
                status="completed",
            )
            repository.save_state(task.task_id, state)
            repository.engine.dispose()
            reopened = SQLModelTaskRepository(database_url=database_url)
            restored = reopened.load_state(task.task_id)
            assert restored.context == state.context
            assert type(restored.content_spec) is type(spec)
            assert type(restored.render_model) is type(render)
            assert restored.content_spec == spec
            assert restored.render_model == render
            if kind in {"lecture", "slide_deck", "interactive_html"}:
                state.published_units = {}
                for item in context.outline.units:
                    saved = raw["unit_results"][item.id]
                    snapshot = RenderUnitSnapshot.model_validate(raw["render_units"][item.id])
                    snapshot.order = item.order
                    state.published_units[item.id] = PublishedUnit(
                        unit_id=item.id, order=item.order, published_attempt=1, unit_spec=saved["unit_spec"],
                        elements=saved["elements"], render_snapshot=snapshot,
                    )
                renderer = {"lecture": lecture_renderer, "slide_deck": slide_renderer, "interactive_html": interactive_html_renderer}[kind]
                assembled = renderer(state)["render_model"]
                fragments = assembled.pages if kind == "slide_deck" else assembled.sections
                expected = [state.published_units[item.id].render_snapshot.render_fragment
                            for item in sorted(context.outline.units, key=lambda item: item.order)]
                if kind == "interactive_html":
                    assert [item.html_fragment for item in fragments] == [item["html_fragment"] for item in expected]
                    assert [item.css_fragment for item in fragments] == [item["css_fragment"] for item in expected]
                else:
                    assert [item.model_dump(mode="json") for item in fragments] == expected
                print(f"{kind}: published fragments preserved in outline order", flush=True)
            if kind == "lecture":
                section = spec.sections[0]
                unit = UnitExecutionState(
                    unit_id=section.outline_unit_id, order=section.order, unit_spec=section,
                    completed_stage="elements", next_stage="render", status="interrupted",
                )
                reopened.save_unit_execution(task.task_id, unit)
                reopened.engine.dispose()
                reopened = SQLModelTaskRepository(database_url=database_url)
                saved = reopened.get_unit_executions(task.task_id)[unit.unit_id]
                result = process_unit_pipeline(task.task_id, context, saved, reopened.save_unit_execution)
                assert result.unit.status == "completed", result.unit.errors
                assert result.unit.unit_spec == section
                assert not result.unit.retrieval_record.get("model_calls")
                assert reopened.get_published_units(task.task_id)[unit.unit_id] == result.published
            reopened.engine.dispose()
            print(f"{kind}: database roundtrip passed; source={original_id}")


if __name__ == "__main__":
    main()
