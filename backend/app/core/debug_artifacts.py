import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from app.core.config import get_settings


class WorkflowDebugArtifacts:
    def __init__(self, task_id: str) -> None:
        self.task_id = task_id
        self.output_dir = Path(get_settings().debug_root) / task_id
        self.steps_dir = self.output_dir / "steps"
        self.trace: list[dict[str, Any]] = []

    def write_step(self, node: str, output: dict[str, object]) -> str:
        summary = dict(output)
        for key in ["content_spec", "render_model", "partial_render_model"]:
            if key in summary:
                summary[key] = {"available": summary[key] is not None}
        if "context" in summary:
            context = summary["context"]
            summary["context"] = {"content_type": context.request.content_type,
                                  "outline_units": len(context.outline.units) if context.outline else 0,
                                  "retrieval_status": context.retrieval_status.model_dump(mode="json")}
        if "unit_states" in summary:
            summary["unit_states"] = {key: unit.model_dump(include={
                "unit_id", "status", "attempt", "completed_stage", "next_stage", "errors", "retry_counts",
            }) for key, unit in summary["unit_states"].items()}
        if "published_units" in summary:
            summary["published_units"] = {key: unit.model_dump(include={"unit_id", "order", "published_attempt"})
                                          for key, unit in summary["published_units"].items()}
        step = {"step": len(self.trace) + 1, "node": node, "output": _jsonable(summary)}
        self.trace.append(step)
        path = self.steps_dir / f"{step['step']:02d}_{node}.json"
        _write_json(path, step)
        _write_json(self.output_dir / "trace.json", self.trace)
        return str(path)

    def write_state_artifacts(self, state: dict[str, object]) -> None:
        _write_json(self.output_dir / "final_state.json", state)
        if state.get("content_spec") is not None:
            _write_json(self.output_dir / "content_spec.json", state["content_spec"])
        if state.get("render_model") is not None:
            _write_json(self.output_dir / "render_model.json", state["render_model"])
        elements = [element for unit in state.get("unit_states", {}).values() for element in unit["elements"].values()]
        _write_json(self.output_dir / "elements.json", elements)

    def write_render_failure(self, unit_id: str, attempt: int, rendered: dict, issues: list[dict]) -> None:
        _write_json(self.output_dir / "render_failures" / f"{uuid4().hex}.json", {
            "unit_id": unit_id, "attempt": attempt, "rendered": rendered, "issues": issues,
        })


def _write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_jsonable(value), ensure_ascii=False, indent=2), encoding="utf-8")


def _jsonable(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    return value
