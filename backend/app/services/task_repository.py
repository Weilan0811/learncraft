from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from pydantic import TypeAdapter
from sqlalchemy import func, inspect, update
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import ensure_sqlite_parent_directory, get_settings
from app.core.task import TaskStatus, TERMINAL_TASK_STATUSES
from app.models import ContentGenerationArtifact, ContentGenerationReference, ContentGenerationTask, KnowledgeChunkCache
from app.models.content_generation_asset import ContentGenerationAsset
from app.schemas.export import ExportFile
from app.schemas.request import ContentGenerationRequest
from app.schemas.render import RenderModel
from app.schemas.specs import ContentSpec
from app.schemas.task import KnowledgeBaseStatus, TaskResult
from app.schemas.state import ContentGenerationState, GenerationContext, PublishedUnit, TaskExecution, UnitExecutionState
from app.services.artifact_repository import ArtifactRepository
from app.services.asset_repository import AssetRepository, collect_unit_assets, sync_assets_from_state
from app.workflows.nodes.helpers import build_progress


def now_utc() -> datetime:
    return datetime.now(UTC)


def claim_task_mutation(session: Session, task_id: str, *, status: TaskStatus | None = None) -> bool:
    retrying = select(ContentGenerationAsset.asset_id).where(
        ContentGenerationAsset.task_id == task_id, ContentGenerationAsset.status == "retrying"
    ).exists()
    values = {"updated_at": now_utc()}
    if status is not None:
        values["status"] = status.value
    result = session.execute(update(ContentGenerationTask).where(
        ContentGenerationTask.task_id == task_id,
        ContentGenerationTask.status.in_([item.value for item in TERMINAL_TASK_STATUSES]),
        ~retrying,
    ).values(**values))
    return bool(result.rowcount)


class SQLModelTaskRepository:
    def __init__(self, database_url: str | None = None, echo: bool | None = None, create_tables: bool | None = None) -> None:
        settings = get_settings()
        resolved_url = database_url or settings.DATABASE_URL
        ensure_sqlite_parent_directory(resolved_url)
        self.engine = create_engine(
            resolved_url,
            echo=settings.db_log_echo if echo is None else echo,
            future=True,
        )
        if create_tables is None:
            create_tables = resolved_url.startswith("sqlite")
        if create_tables:
            if self.engine.dialect.name == "sqlite":
                self._initialize_sqlite_schema()
            else:
                SQLModel.metadata.create_all(self.engine)

    def create_task(
        self,
        request: ContentGenerationRequest,
        task_id: str | None = None,
        platform_context: dict[str, str | None] | None = None,
    ) -> ContentGenerationTask:
        platform_context = platform_context or {}
        task = ContentGenerationTask(
            task_id=task_id or f"task_{uuid4().hex[:12]}",
            platform_log_id=platform_context.get("platform_log_id"),
            platform_user_id=platform_context.get("platform_user_id"),
            platform_session_id=platform_context.get("platform_session_id"),
            content_type=request.content_type,
            topic=request.topic,
            status=TaskStatus.queued,
            progress=build_progress(stage="queued", current_node=None).model_dump(mode="json"),
            request_payload=request.model_dump(mode="json"),
        )
        with Session(self.engine) as session:
            session.add(task)
            session.commit()
            session.refresh(task)
            return self._detach(session, task)

    def get_task(self, task_id: str) -> ContentGenerationTask | None:
        with Session(self.engine) as session:
            task = session.get(ContentGenerationTask, task_id)
            return self._detach(session, task)

    def list_tasks(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        content_type: str | None = None,
        status: str | None = None,
    ) -> tuple[list[ContentGenerationTask], int]:
        filters = []
        if content_type:
            filters.append(ContentGenerationTask.content_type == content_type)
        if status:
            filters.append(ContentGenerationTask.status == status)
        with Session(self.engine) as session:
            count_statement = select(func.count()).select_from(ContentGenerationTask)
            if filters:
                count_statement = count_statement.where(*filters)
            total = int(session.exec(count_statement).one())
            statement = select(ContentGenerationTask)
            if filters:
                statement = statement.where(*filters)
            statement = (
                statement.order_by(
                    ContentGenerationTask.created_at.desc(),
                    ContentGenerationTask.task_id.desc(),
                )
                .offset(max(page - 1, 0) * page_size)
                .limit(page_size)
            )
            rows = list(session.exec(statement).all())
            return [self._detach(session, row) for row in rows], total

    def mark_running(self, task_id: str) -> ContentGenerationTask | None:
        return self.update_task(
            task_id,
            status=TaskStatus.running,
            progress=build_progress(stage="running", current_node="run_task").model_dump(mode="json"),
            started_at=now_utc(),
        )

    def save_state(self, task_id: str, state: ContentGenerationState, *, changed_unit_ids: Iterable[str] = ()) -> ContentGenerationTask | None:
        progress = state.progress.model_dump(mode="json")
        if state.current_node:
            progress["current_node"] = state.current_node
        self._apply_retrieval_status(progress, state)

        outline = state.context.outline.model_dump(mode="json") if state.context.outline else None
        publish_full = state.context.request.content_type in {"social_post", "podcast_script"} or state.status == TaskStatus.completed
        render_model = state.render_model.model_dump(mode="json") if publish_full and state.render_model else None
        content_spec = state.content_spec.model_dump(mode="json") if publish_full and state.content_spec else None

        with Session(self.engine) as session:
            task_row = session.get(ContentGenerationTask, task_id)
            if task_row is None:
                return None

            artifacts = ArtifactRepository(session)
            if state.status == TaskStatus.completed and task_row.status != TaskStatus.completed:
                artifacts.upsert_artifact(task_id, "export_manifest", {"files": []})
                progress["export_files"] = []
            if outline:
                artifacts.upsert_artifact(task_id, "outline", outline)
            if content_spec:
                artifacts.upsert_artifact(task_id, "content_spec", content_spec)
            if render_model:
                artifacts.upsert_artifact(
                    task_id,
                    "final_render",
                    {"content_type": task_row.content_type, "render_model": render_model},
                )
            self._save_unit_artifacts(artifacts, task_id, state, changed_unit_ids)
            artifacts.append_references(task_id, "planning", state.context.planning_chunks)
            progress["resource_summary"] = sync_assets_from_state(session, task_id, state)

            task_row.status = str(state.status)
            task_row.progress = progress
            unresolved = [*state.task_errors, *[error for unit in state.unit_states.values() for error in unit.errors]]
            task_row.error_message = unresolved[-1].message if unresolved else None
            if state.status in TERMINAL_TASK_STATUSES:
                task_row.completed_at = now_utc()
            task_row.updated_at = now_utc()
            session.add(task_row)
            session.commit()
            session.refresh(task_row)
            return self._detach(session, task_row)

    def save_generation_context(self, task_id: str, context: GenerationContext) -> None:
        with Session(self.engine) as session:
            ArtifactRepository(session).upsert_artifact(
                task_id, "generation_context", context.model_dump(mode="json", exclude_computed_fields=True)
            )
            session.commit()

    def save_task_execution(self, task_id: str, execution: TaskExecution) -> None:
        with Session(self.engine) as session:
            ArtifactRepository(session).upsert_artifact(
                task_id, "task_execution", execution.model_dump(mode="json", exclude_computed_fields=True)
            )
            session.commit()

    def save_unit_execution(self, task_id: str, unit: UnitExecutionState, published: PublishedUnit | None = None) -> None:
        with Session(self.engine) as session:
            artifacts = ArtifactRepository(session)
            artifacts.upsert_artifact(
                task_id, "unit_state", unit.model_dump(mode="json", exclude_computed_fields=True), unit_id=unit.unit_id
            )
            artifacts.append_references(task_id, "unit_spec", unit.retrieval_context, unit_id=unit.unit_id)
            artifacts.upsert_artifact(task_id, "retrieval_record", unit.retrieval_record, unit_id=unit.unit_id)
            if published is not None:
                artifacts.upsert_artifact(task_id, "published_unit", published.model_dump(mode="json"), unit_id=unit.unit_id)
                artifacts.upsert_artifact(task_id, "unit_spec", published.unit_spec.model_dump(mode="json"), unit_id=unit.unit_id)
                artifacts.upsert_artifact(task_id, "unit_render", published.render_snapshot.model_dump(mode="json"), unit_id=unit.unit_id)
            task = session.get(ContentGenerationTask, task_id)
            assets = AssetRepository(session)
            for registration in collect_unit_assets(task_id, task.content_type, unit):
                assets.upsert(task_id, registration)
            session.commit()

    def get_generation_context(self, task_id: str) -> GenerationContext | None:
        artifact = self.get_latest_artifact(task_id, "generation_context")
        return GenerationContext.model_validate(artifact.payload) if artifact else None

    def get_task_execution(self, task_id: str) -> TaskExecution | None:
        artifact = self.get_latest_artifact(task_id, "task_execution")
        return TaskExecution.model_validate(artifact.payload) if artifact else None

    def get_unit_executions(self, task_id: str) -> dict[str, UnitExecutionState]:
        return {
            row.unit_id: UnitExecutionState.model_validate(row.payload)
            for row in self.list_artifacts(task_id, artifact_type="unit_state")
        }

    def get_published_units(self, task_id: str) -> dict[str, PublishedUnit]:
        return {
            row.unit_id: PublishedUnit.model_validate(row.payload)
            for row in self.list_artifacts(task_id, artifact_type="published_unit")
        }

    def load_state(self, task_id: str) -> ContentGenerationState | None:
        task = self.get_task(task_id)
        context = self.get_generation_context(task_id)
        if task is None or context is None:
            return None
        execution = self.get_task_execution(task_id) or TaskExecution()
        artifacts = {row.artifact_type: row.payload for row in self.list_artifacts(task_id) if row.unit_id is None}
        progress_fields = ContentGenerationState.model_fields["progress"].annotation.model_fields
        return ContentGenerationState(
            request_id=task_id, context=context, **execution.model_dump(mode="python"),
            status=TaskStatus(task.status), unit_states=self.get_unit_executions(task_id),
            published_units=self.get_published_units(task_id),
            content_spec=TypeAdapter(ContentSpec).validate_python(artifacts["content_spec"]) if "content_spec" in artifacts else None,
            render_model=TypeAdapter(RenderModel).validate_python(artifacts["final_render"]["render_model"]) if "final_render" in artifacts else None,
            partial_render_model=TypeAdapter(RenderModel).validate_python(artifacts["partial_render"]) if "partial_render" in artifacts else None,
            progress={key: value for key, value in (task.progress or {}).items() if key in progress_fields},
        )

    def save_unit_snapshot(self, task_id: str, state: ContentGenerationState) -> ContentGenerationTask | None:
        with Session(self.engine) as session:
            task_row = session.get(ContentGenerationTask, task_id)
            if task_row is None:
                return None

            progress = state.progress.model_dump(mode="json")
            if state.current_node:
                progress["current_node"] = state.current_node
            self._apply_retrieval_status(progress, state)

            artifacts = ArtifactRepository(session)
            if state.partial_render_model:
                artifacts.upsert_artifact(task_id, "partial_render", state.partial_render_model.model_dump(mode="json"))
            progress["resource_summary"] = sync_assets_from_state(session, task_id, state)
            task_row.progress = progress
            task_row.error_message = state.task_errors[-1].message if state.task_errors else None
            task_row.updated_at = now_utc()

            session.add(task_row)
            session.commit()
            session.refresh(task_row)
            return self._detach(session, task_row)

    @staticmethod
    def _save_unit_artifacts(artifacts: ArtifactRepository, task_id: str, state: ContentGenerationState, changed_unit_ids: Iterable[str]) -> None:
        artifacts.upsert_artifact(task_id, "generation_context", state.context.model_dump(mode="json"))
        execution = TaskExecution(**{key: getattr(state, key) for key in TaskExecution.model_fields})
        artifacts.upsert_artifact(task_id, "task_execution", execution.model_dump(mode="json"))
        if state.context.planning_query_plan:
            artifacts.upsert_artifact(task_id, "retrieval_plan", state.context.planning_query_plan)
        if state.context.planning_retrieval_record:
            artifacts.upsert_artifact(task_id, "retrieval_record", state.context.planning_retrieval_record)
        if state.partial_render_model:
            artifacts.upsert_artifact(task_id, "partial_render", state.partial_render_model.model_dump(mode="json"))
        for unit_id in changed_unit_ids:
            unit = state.unit_states[unit_id]
            artifacts.upsert_artifact(task_id, "unit_state", unit.model_dump(mode="json"), unit_id=unit_id)
            artifacts.upsert_artifact(task_id, "retrieval_record", unit.retrieval_record, unit_id=unit_id)
            published = state.published_units.get(unit_id)
            if published:
                artifacts.upsert_artifact(task_id, "published_unit", published.model_dump(mode="json"), unit_id=unit_id)
                artifacts.upsert_artifact(task_id, "unit_spec", published.unit_spec.model_dump(mode="json"), unit_id=unit_id)
                artifacts.upsert_artifact(task_id, "unit_render", published.render_snapshot.model_dump(mode="json"), unit_id=unit_id)

    def append_references(
        self,
        task_id: str,
        chunks: list[object],
        *,
        unit_id: str | None = None,
    ) -> list[ContentGenerationReference]:
        with Session(self.engine) as session:
            records = ArtifactRepository(session).append_references(task_id, "reference", chunks, unit_id=unit_id)
            session.commit()
            for record in records:
                session.refresh(record)
                session.expunge(record)
            return records

    def update_export_files(
        self,
        task_id: str,
        export_files: list[ExportFile],
        *,
        render_model: RenderModel | None = None,
    ) -> ContentGenerationTask | None:
        payload = {"files": [file.model_dump(mode="json") for file in export_files]}
        with Session(self.engine) as session:
            task = session.get(ContentGenerationTask, task_id)
            if task is None:
                return None
            artifacts = ArtifactRepository(session)
            artifacts.upsert_artifact(task_id, "export_manifest", payload)
            if render_model is not None:
                render_payload = render_model.model_dump(mode="json")
                artifacts.upsert_artifact(
                    task_id, "final_render", {"content_type": task.content_type, "render_model": render_payload},
                )
                artifacts.upsert_artifact(task_id, "partial_render", render_payload)
            progress = dict(task.progress or {})
            progress["export_files"] = payload["files"]
            task.progress = progress
            task.updated_at = now_utc()
            session.add(task)
            session.commit()
            session.refresh(task)
            return self._detach(session, task)

    def update_task(self, task_id: str, **updates: object) -> ContentGenerationTask | None:
        with Session(self.engine) as session:
            task = session.get(ContentGenerationTask, task_id)
            if task is None:
                return None
            progress = dict(task.progress or {})
            for key, value in updates.items():
                if value is None:
                    continue
                if key == "current_node":
                    progress["current_node"] = value
                elif key == "progress" and isinstance(value, dict):
                    progress = dict(value)
                elif key == "errors":
                    errors = [str(item) for item in value] if isinstance(value, list) else [str(value)]
                    task.error_message = errors[-1] if errors else None
                elif key == "render_units" and isinstance(value, dict):
                    artifacts = ArtifactRepository(session)
                    for unit_id, snapshot in value.items():
                        if isinstance(snapshot, dict):
                            artifacts.upsert_artifact(task_id, "unit_render", snapshot, unit_id=str(unit_id))
                elif hasattr(task, key):
                    setattr(task, key, value)
            if progress:
                task.progress = progress
            task.updated_at = now_utc()
            session.add(task)
            session.commit()
            session.refresh(task)
            return self._detach(session, task)

    def list_artifacts(self, task_id: str, *, artifact_type: str | None = None) -> list[ContentGenerationArtifact]:
        with Session(self.engine) as session:
            statement = select(ContentGenerationArtifact).where(ContentGenerationArtifact.task_id == task_id)
            if artifact_type:
                statement = statement.where(ContentGenerationArtifact.artifact_type == artifact_type)
            rows = session.exec(statement).all()
            for row in rows:
                session.expunge(row)
            return list(rows)

    def get_artifact(self, task_id: str, artifact_id: str) -> ContentGenerationArtifact | None:
        with Session(self.engine) as session:
            artifact = session.exec(
                select(ContentGenerationArtifact)
                .where(ContentGenerationArtifact.task_id == task_id)
                .where(ContentGenerationArtifact.artifact_id == artifact_id)
            ).first()
            if artifact is not None:
                session.expunge(artifact)
            return artifact

    def list_references(
        self,
        task_id: str,
        *,
        stage: str | None = None,
        unit_id: str | None = None,
    ) -> list[ContentGenerationReference]:
        del stage
        with Session(self.engine) as session:
            statement = select(ContentGenerationReference).where(ContentGenerationReference.task_id == task_id)
            if unit_id is not None:
                statement = statement.where(ContentGenerationReference.unit_id == unit_id)
            statement = statement.order_by(ContentGenerationReference.unit_id, ContentGenerationReference.rank, ContentGenerationReference.created_at)
            rows = session.exec(statement).all()
            for row in rows:
                session.expunge(row)
            return list(rows)

    def get_reference_text(self, chunk_id: str) -> str:
        with Session(self.engine) as session:
            cache = session.get(KnowledgeChunkCache, chunk_id)
            return cache.text if cache else ""

    def list_cached_chunks(self) -> list[KnowledgeChunkCache]:
        with Session(self.engine) as session:
            rows = session.exec(select(KnowledgeChunkCache)).all()
            for row in rows:
                session.expunge(row)
            return list(rows)

    def list_events(self, task_id: str) -> list[object]:
        del task_id
        return []

    def list_metrics(self, task_id: str) -> list[object]:
        del task_id
        return []

    def get_latest_artifact(self, task_id: str, artifact_type: str, unit_id: str | None = None) -> ContentGenerationArtifact | None:
        with Session(self.engine) as session:
            artifact = ArtifactRepository(session).get_latest_artifact(task_id, artifact_type, unit_id)
            if artifact is not None:
                session.expunge(artifact)
            return artifact

    def _initialize_sqlite_schema(self) -> None:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).resolve().parents[2] / "alembic"))
        with self.engine.begin() as connection:
            config.attributes["connection"] = connection
            inspector = inspect(connection)
            revision = MigrationContext.configure(connection).get_current_revision()
            # 旧的自动建表流程没有版本记录；五表结构对应 0006。
            if revision is None and inspector.has_table("knowledge_chunk_cache"):
                command.stamp(config, "20260630_0006")
            command.upgrade(config, "head")

    @staticmethod
    def _apply_retrieval_status(progress: dict[str, Any], state: ContentGenerationState) -> None:
        status = state.context.retrieval_status
        progress["knowledge_base"] = {
            "used": status.state == "ok" and status.chunk_count > 0,
            "status": status.state,
            "chunk_count": status.chunk_count,
            "message": status.message,
        }

    def to_task_result(self, task: ContentGenerationTask) -> TaskResult:
        progress = dict(task.progress or {})
        execution = self.get_task_execution(task.task_id)
        export_files = [ExportFile.model_validate(file) for file in progress.get("export_files", []) if isinstance(file, dict)]
        knowledge_payload = progress.get("knowledge_base")
        knowledge_base = (
            KnowledgeBaseStatus.model_validate(knowledge_payload)
            if isinstance(knowledge_payload, dict)
            else None
        )
        return TaskResult(
            task_id=task.task_id,
            status=TaskStatus(task.status),
            content_type=task.content_type,
            preview_url=f"/api/content-generation/tasks/{task.task_id}/preview" if task.status == TaskStatus.completed else None,
            export_files=export_files,
            errors=[task.error_message] if task.error_message else [],
            validation_report=(execution.content_validation_report or execution.outline_validation_report) if execution else None,
            current_node=str(progress.get("current_node")) if progress.get("current_node") else None,
            progress=progress,
            knowledge_base=knowledge_base,
            created_at=task.created_at,
            updated_at=task.updated_at,
        )

    @staticmethod
    def _detach(session: Session, task: ContentGenerationTask | None) -> ContentGenerationTask | None:
        if task is not None:
            session.expunge(task)
        return task


def collect_asset_ids_from_state(state: ContentGenerationState) -> list[str]:
    ids: list[str] = []
    for element in [item for unit in state.unit_states.values() for item in unit.elements.values()]:
        if element.type in {"image", "audio_file"}:
            ids.append(element.id)
    if state.render_model and getattr(state.render_model, "audio_assets", None):
        ids.extend([element.id for element in state.render_model.audio_assets])
    return sorted(set(ids))


def collect_asset_ids_from_render_model_urls(urls: Iterable[str]) -> list[str]:
    ids: list[str] = []
    for url in urls:
        marker = "/api/assets/"
        if marker not in url:
            continue
        remainder = url.split(marker, 1)[1]
        asset_id = remainder.split("/", 1)[0]
        if asset_id:
            ids.append(asset_id)
    return sorted(set(ids))
