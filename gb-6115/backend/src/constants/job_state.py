from enum import StrEnum


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    REVOKED = "revoked"


# 撤回可以在排队或回放进行中立即生效；进入终态后不再受理。
REVOCABLE_STATES = (JobState.QUEUED, JobState.RUNNING)
