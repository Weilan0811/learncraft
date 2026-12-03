from pathlib import Path

from app.core.config import Settings
from app.services.task_repository import SQLModelTaskRepository
from app.services.task_service import PersistentTaskService
from app.workflows.nodes.helpers import build_progress, ensure_monotonic_progress
from tests.generated_examples import persist_generated_task


def sqlite_url(tmp_path: Path) -> str:
    return f"sqlite:///{(tmp_path / 'tasks.db').as_posix()}"


def test_settings_build_platform_mysql_database_url_from_db_env(monkeypatch) -> None:
    monkeypatch.delenv("CONTENT_GENERATOR_DATABASE_URL", raising=False)
    monkeypatch.setenv("DB_HOST", "mysql.internal")
    monkeypatch.setenv("DB_PORT", "3307")
    monkeypatch.setenv("DB_USERNAME", "future")
    monkeypatch.setenv("DB_PASSWORD", "secret")
    monkeypatch.setenv("DB_DATABASE", "future_learning")

    settings = Settings(_env_file=None)

    assert settings.DATABASE_URL == "mysql+pymysql://future:secret@mysql.internal:3307/future_learning"


def test_task_and_preview_survive_repository_restart(tmp_path):
    repository = SQLModelTaskRepository(database_url=sqlite_url(tmp_path))
    task_id, state = persist_generated_task(repository)
    repository.engine.dispose()
    reopened = SQLModelTaskRepository(database_url=sqlite_url(tmp_path))
    try:
        service = PersistentTaskService(repository=reopened)
        assert service.get_task(task_id).status == "completed"
        assert service.get_preview(task_id).render_model == state.render_model
        assert reopened.load_state(task_id).context == state.context
    finally:
        reopened.engine.dispose()


def test_resource_registration_is_scoped_to_each_task(tmp_path):
    from sqlmodel import Session
    from app.services.asset_repository import AssetRepository
    repository = SQLModelTaskRepository(database_url=sqlite_url(tmp_path))
    try:
        first, _ = persist_generated_task(repository)
        second, _ = persist_generated_task(repository)
        with Session(repository.engine) as session:
            assets = AssetRepository(session)
            first_ids = {asset.asset_id for asset in assets.list_assets(first)}
            second_ids = {asset.asset_id for asset in assets.list_assets(second)}
            assert first_ids and second_ids and first_ids.isdisjoint(second_ids)
    finally:
        repository.engine.dispose()


def test_progress_is_monotonic_within_one_execution():
    previous = build_progress("unit_completed", "generate_units_parallel", completed_units=1, total_units=2)
    previous.execution_attempt = 3
    current = ensure_monotonic_progress(previous, build_progress("retrieving_unit", "retrieve_for_unit"))
    assert current.percent >= previous.percent
    assert current.execution_attempt == 3
