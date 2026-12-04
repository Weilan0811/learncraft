from sqlmodel import Session
import pytest

from app.schemas.elements import ImageElement
from app.schemas.specs import ElementReferenceBlock, ElementRequest
from app.services.asset_repository import AssetRepository
from app.services.resource_retry_service import ImageRetryResult, _apply_success, _complete_resource_operation, list_failed_resources, submit_retry
from app.services.storage_service import LocalStorageService
from app.services.task_repository import SQLModelTaskRepository
from app.workflows.finalization import finalize_units
from app.renderers.lecture_renderer import LectureRenderer
from test_generation_outcomes import chapter_state


@pytest.mark.parametrize("draft_attempt", [1, 2])
def test_image_update_persists_draft_published_and_preview_together(tmp_path, draft_attempt):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'resource.db').as_posix()}")
    storage = LocalStorageService(storage_root=tmp_path / "assets")
    state = chapter_state()
    task = repository.create_task(state.context.request)
    state.request_id, state.status = task.task_id, "completed"
    unit = state.unit_states["unit_1"]
    published = state.published_units["unit_1"]
    request = ElementRequest(element_id="transaction_image", type="image", title="转账事务", purpose="解释原子性",
                             instruction="展示转出和转入在同一事务内提交", source_content_type="lecture",
                             source_unit_id="lecture_unit_1", source_outline_unit_id="unit_1")
    old = storage.save_bytes("old_placeholder", "old.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><text>Unavailable</text></svg>', "image/svg+xml", "image")
    element = ImageElement(id=request.element_id, title=request.title, prompt=request.instruction,
                           asset_url=old.url, alt_text="转账事务", metadata={"fallback": True, "reason": "图片生成失败"})
    published.unit_spec.blocks.append(ElementReferenceBlock(id="visual", title="原子性示意", element_id=element.id))
    unit.unit_spec = published.unit_spec
    unit.elements = {element.id: element}
    unit.element_requests = {element.id: request}
    published.elements = {element.id: element}
    published.render_snapshot.render_fragment = LectureRenderer().render_unit(published.unit_spec, [element]).model_dump(mode="json")
    state = state.model_copy(update=finalize_units(state))
    repository.save_state(task.task_id, state, changed_unit_ids=state.unit_states)
    repository.update_task(task.task_id, progress={"export_files": [{"type": "html", "url": old.url}]})
    from app.services.artifact_repository import ArtifactRepository
    with Session(repository.engine) as session:
        ArtifactRepository(session).upsert_artifact(task.task_id, "export_manifest", {"files": [old.url]})
        session.commit()
    if draft_attempt == 2:
        draft = storage.save_bytes("new_draft", "draft.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><circle r="10"/></svg>', "image/svg+xml", "image")
        unit = state.unit_states["unit_1"]
        unit.attempt, unit.status, unit.next_stage = 2, "failed", "render"
        unit.elements = {element.id: element.model_copy(update={"asset_url": draft.url, "metadata": {"fallback": False}})}
        state.status = "partial_failed"
        repository.save_state(task.task_id, state, changed_unit_ids=state.unit_states)
    resource = list_failed_resources(repository, task.task_id).resources[0]
    submit_retry(repository, task.task_id, resource.resource_id)
    new = storage.save_bytes("transaction_retry", "transaction.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><rect width="100" height="50"/></svg>', "image/svg+xml", "image")
    try:
        with Session(repository.engine) as session:
            metadata = dict(AssetRepository(session).get(task.task_id, resource.resource_id).metadata_json)
        assert _apply_success(repository, task.task_id, resource.resource_id, 1, "image", metadata,
                              ImageRetryResult(asset_id=new.asset_id, url=new.url, format="svg"))
        _complete_resource_operation(repository, task.task_id, metadata)
        repository.engine.dispose()
        repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'resource.db').as_posix()}")
        restored = repository.load_state(task.task_id)
        assert restored.status == ("completed" if draft_attempt == 1 else "partial_failed")
        assert restored.unit_states["unit_1"].elements[element.id].asset_url == (new.url if draft_attempt == 1 else draft.url)
        assert restored.published_units["unit_1"].elements[element.id].asset_url == new.url
        assert restored.render_model.sections[0].render_blocks[-1].asset_url == new.url
        assert not list_failed_resources(repository, task.task_id).resources
        assert not repository.get_task(task.task_id).progress.get("export_files")
        manifest = repository.get_latest_artifact(task.task_id, "export_manifest")
        assert manifest is None or manifest.payload == {"files": []}
        assert storage.read_bytes(old.asset_id) != storage.read_bytes(new.asset_id)
    finally:
        repository.engine.dispose()


def test_old_attempt_assets_leave_current_list_after_publish(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{(tmp_path / 'attempts.db').as_posix()}")
    from app.services.asset_repository import AssetRegistration

    state = chapter_state()
    task = repository.create_task(state.context.request)
    state.request_id = task.task_id
    state.unit_states["unit_1"].attempt = 2
    state.published_units["unit_1"].published_attempt = 2
    repository.save_state(task.task_id, state, changed_unit_ids=state.unit_states)
    try:
        with Session(repository.engine) as session:
            assets = AssetRepository(session)
            assets.upsert(task.task_id, AssetRegistration(asset_id="old_failure", asset_type="image", uri="", status="failed",
                                                         unit_id="unit_1", metadata={"unit_attempt": 1}))
            assets.upsert(task.task_id, AssetRegistration(asset_id="current_image", asset_type="image", uri="/api/assets/current/download", status="generated",
                                                         unit_id="unit_1", metadata={"unit_attempt": 2}))
            session.commit()
            assert [asset.asset_id for asset in assets.list_assets(task.task_id)] == ["current_image"]
            assert assets.summary(task.task_id) == {"total": 1, "failed": 0, "retrying": 0}
    finally:
        repository.engine.dispose()
