import logging
from time import time

from sqlalchemy import select, update

from src.config.resources import engine
from src.constants.job_state import JobState
from src.domain import scenario
from src.models.cases import cases
from src.models.runs import runs
from src.services.audit import record
from src.utils.serial import content_digest

logger = logging.getLogger(__name__)


def claim_one():
    """领取一个排队批次并标记为回放中。领取事务独立提交，回放期间不持有行锁，
    这样排队和回放中的批次都能被撤回即时作废。"""
    with engine.begin() as db:
        statement = (
            select(runs).where(runs.c.status == JobState.QUEUED).order_by(runs.c.id)
            .limit(1).with_for_update(skip_locked=True)
        )
        task = db.execute(statement).mappings().first()
        if task is None:
            return None
        payload = db.scalar(select(cases.c.payload).where(cases.c.id == task["case_id"]))
        db.execute(update(runs).where(
            runs.c.id == task["id"], runs.c.status == JobState.QUEUED
        ).values(status=JobState.RUNNING))
        return {"id": task["id"], "parameter": task["parameter"], "payload": payload}


def service_one():
    task = claim_one()
    if task is None:
        return False
    # 回放运行在独立事务里，不长期占用批次行锁；撤回可在回放期间插入并先办成。
    with engine.begin() as db:
        try:
            result = scenario.run(task["payload"], task["parameter"], db)
            output = {"status": JobState.DONE, "result": result, "digest": content_digest(result)}
        except Exception as exc:
            # Let the failed database transaction roll back before persisting the error.
            raise JobFailure(task["id"], exc) from exc
        # 状态守卫：批次若已被撤回，回放结果一律不落库，不会既作废又出回执。
        changed = db.execute(update(runs).where(
            runs.c.id == task["id"], runs.c.status == JobState.RUNNING
        ).values(**output, finished_at=int(time()))).rowcount
        if changed:
            record(db, str(output["status"]), "worker", "run", task["id"])
        else:
            logger.info("Run %s was revoked during replay; discarding replay output", task["id"])
    return True


class JobFailure(Exception):
    def __init__(self, run_id, cause):
        super().__init__(str(cause))
        self.run_id = run_id
        self.cause = cause


def fail(job_failure):
    with engine.begin() as db:
        run_id = job_failure.run_id
        statement = select(runs.c.status).where(runs.c.id == run_id).with_for_update()
        if db.scalar(statement) != JobState.RUNNING:
            # 已撤回或已被其他流程终结的批次不写失败状态。
            return
        cause = job_failure.cause
        if isinstance(cause, (ValueError, TypeError, KeyError, OverflowError)):
            reason = str(cause) or "输入资料或批次参数不符合要求"
        else:
            reason = "处理失败，请检查 worker 日志"
        updated = db.execute(update(runs).where(
            runs.c.id == run_id, runs.c.status == JobState.RUNNING
        ).values(status=JobState.FAILED, failure=reason[:320], finished_at=int(time()))).rowcount
        if updated:
            record(db, JobState.FAILED, "worker", "run", run_id)
