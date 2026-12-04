import pytest
from sqlmodel import Session

from app.core.asset import AssetStatus
from app.services import resource_retry_service as resources
from app.services.asset_repository import AssetRegistration, AssetRepository
from app.services.task_repository import SQLModelTaskRepository
from tests.generated_examples import persist_generated_task


def failed_resource(repository, task_id, *, metadata=None):
    with Session(repository.engine) as session:
        asset = AssetRepository(session).list_assets(task_id)[0]
        asset.status = AssetStatus.missing.value
        asset.error_message = "文件已移除"
        if metadata is not None:
            asset.metadata_json = metadata
        session.add(asset)
        session.commit()
        return asset.asset_id


@pytest.mark.parametrize("kind", ["lecture", "social_post", "podcast_script"])
def test_retry_claim_preserves_previous_preview_and_rejects_duplicate(tmp_path, kind):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{tmp_path / 'retry.db'}")
    task_id, before = persist_generated_task(repository, kind)
    resource_id = failed_resource(repository, task_id)
    accepted = resources.submit_retry(repository, task_id, resource_id)
    assert accepted.task_id == task_id
    listing = resources.list_failed_resources(repository, task_id)
    assert listing.resources[0].status == "retrying"
    assert not listing.resources[0].retryable
    assert repository.load_state(task_id).render_model == before.render_model
    with pytest.raises(resources.RetryConflict):
        resources.submit_retry(repository, task_id, resource_id)
    repository.engine.dispose()


def test_retry_without_generation_parameters_is_blocked(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{tmp_path / 'legacy.db'}")
    task_id, _ = persist_generated_task(repository)
    resource_id = failed_resource(repository, task_id, metadata={"base_asset_id": "legacy_image"})
    item = resources.list_failed_resources(repository, task_id).resources[0]
    assert not item.retryable
    assert "缺少生成描述" in item.retry_blocked_reason
    with pytest.raises(resources.RetryNotAllowed):
        resources.submit_retry(repository, task_id, resource_id)
    with pytest.raises(resources.ResourceNotFound):
        resources.submit_retry(repository, task_id, "unknown")
    assert resources.list_failed_resources(repository, "unknown") is None
    repository.engine.dispose()


def test_retry_with_invalid_image_instruction_records_failure_without_changing_preview(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{tmp_path / 'failure.db'}")
    task_id, before = persist_generated_task(repository)
    resource_id = failed_resource(repository, task_id)
    resources.submit_retry(repository, task_id, resource_id)
    # 请求提交后生成参数损坏，实际图片服务会拒绝空白描述。
    with Session(repository.engine) as session:
        asset = AssetRepository(session).get(task_id, resource_id)
        asset.metadata_json = {**asset.metadata_json, "description": " "}
        session.add(asset)
        session.commit()
    resources.execute_retry(repository, task_id, resource_id)
    item = resources.list_failed_resources(repository, task_id).resources[0]
    assert item.status == "failed"
    assert item.retry_count == 1
    assert item.error_message
    assert repository.load_state(task_id).render_model == before.render_model
    repository.engine.dispose()


def test_historical_attempt_cannot_be_retried(tmp_path):
    repository = SQLModelTaskRepository(database_url=f"sqlite:///{tmp_path / 'history.db'}")
    task_id, state = persist_generated_task(repository)
    unit_id = next(iter(state.unit_states))
    with Session(repository.engine) as session:
        AssetRepository(session).upsert(task_id, AssetRegistration(
            asset_id="obsolete", asset_type="image", uri="", status="failed", unit_id=unit_id,
            metadata={"unit_attempt": 0, "base_asset_id": "obsolete", "description": "旧章节图片"}))
        session.commit()
    with pytest.raises(resources.RetryConflict):
        resources.submit_retry(repository, task_id, "obsolete")
    repository.engine.dispose()
