from enum import StrEnum


class TaskStatus(StrEnum):
    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"
    partial_failed = "partial_failed"
    interrupted = "interrupted"


TERMINAL_TASK_STATUSES = {TaskStatus.completed, TaskStatus.failed, TaskStatus.partial_failed, TaskStatus.interrupted}
