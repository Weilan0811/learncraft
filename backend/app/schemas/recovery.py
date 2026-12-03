from typing import Literal

from pydantic import Field

from app.schemas.base import SchemaModel
from app.schemas.state import GenerationOperation, UnitStage, WorkflowError, ValidationIssue


class UnitExecutionView(SchemaModel):
    unit_id: str
    title: str
    order: int
    status: str
    attempt: int | None = None
    completed_stage: UnitStage | None = None
    next_stage: UnitStage | None = None
    errors: list[WorkflowError] = Field(default_factory=list)
    validation_issues: list[ValidationIssue] = Field(default_factory=list)
    published_attempt: int | None = None
    previous_content_available: bool = False
    showing_previous_content: bool = False
    can_retry: bool = False
    can_regenerate: bool = False
    retry_blocked_reason: str | None = None
    regenerate_blocked_reason: str | None = None


class UnitExecutionsResponse(SchemaModel):
    task_id: str
    units: list[UnitExecutionView] = Field(default_factory=list)
    can_finalize: bool = False
    finalization_blocked_reason: str | None = None


class UnitRecoveryResponse(SchemaModel):
    task_id: str
    operation: GenerationOperation
    execution_attempt: int
    target_unit_ids: list[str] = Field(default_factory=list)
    status: Literal["accepted"] = "accepted"
