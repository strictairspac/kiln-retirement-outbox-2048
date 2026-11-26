from time import time

from fastapi import HTTPException
from sqlalchemy import insert, select, update

from src.constants.job_state import JobState, REVOCABLE_STATES
from src.domain.scenario import CONFIG
from src.models.cases import cases
from src.models.runs import runs
from . import audit, cases as case_service


def query():
    return select(runs, cases.c.title.label("case_title")).join(cases, cases.c.id == runs.c.case_id)


def get(db, run_id):
    run = db.execute(query().where(runs.c.id == run_id)).mappings().first()
    if run is None:
        raise HTTPException(404, "执行批次不存在")
    return dict(run)


def list_entries(db):
    return [dict(row) for row in db.execute(query().order_by(runs.c.id.desc()).limit(100)).mappings()]


def enqueue(db, case_id, parameter, actor):
    if parameter > CONFIG["max_parameter"]:
        raise HTTPException(422, f"参数不能超过 {CONFIG['max_parameter']}")
    case_service.get(db, case_id)
    # 撤回后旧入口作废：同一资料下出现过撤回批次，就不再接收新批次。
    revoked = db.scalar(
        select(runs.c.id).where(runs.c.case_id == case_id, runs.c.status == JobState.REVOKED).limit(1)
    )
    if revoked is not None:
        raise HTTPException(409, "该资料已有撤回作废的批次，旧入口不能再提交新批次")
    change = db.execute(insert(runs).values(
        case_id=case_id, status=JobState.QUEUED, parameter=parameter, actor=actor, created_at=int(time())
    ))
    run_id = change.inserted_primary_key[0]
    audit.record(db, "enqueue", actor, "run", run_id)
    return get(db, run_id)


def revoke(db, run_id, actor):
    # 行锁把撤回与 worker 完成、复核签核串行化，先办成者为准。
    run = db.execute(select(runs).where(runs.c.id == run_id).with_for_update()).mappings().first()
    if run is None:
        raise HTTPException(404, "执行批次不存在")
    # 撤回重试直接返回现状，不新增撤回记录。
    if run["status"] == JobState.REVOKED:
        return get(db, run_id)
    if run["status"] not in REVOCABLE_STATES:
        if run["status"] == JobState.DONE:
            raise HTTPException(409, "批次已出具回执，不能撤回")
        if run["status"] == JobState.FAILED:
            raise HTTPException(409, "批次已失败，不能撤回")
        raise HTTPException(409, "当前批次状态不能撤回")
    db.execute(update(runs).where(runs.c.id == run_id).values(
        status=JobState.REVOKED, revoked_at=int(time()), revoked_by=actor, finished_at=int(time())
    ))
    audit.record(db, "revoke", actor, "run", run_id)
    return get(db, run_id)
