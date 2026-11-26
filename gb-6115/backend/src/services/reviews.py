from time import time

from fastapi import HTTPException
from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError

from src.constants.job_state import JobState
from src.models.reviews import reviews
from src.models.runs import runs
from . import audit


def get(db, run_id):
    row = db.execute(select(reviews).where(reviews.c.run_id == run_id)).mappings().first()
    return dict(row) if row else None


def sign(db, run_id, data, actor):
    # 与撤回抢同一把行锁，确保同一批次不会既作废又出回执。
    status = db.scalar(select(runs.c.status).where(runs.c.id == run_id).with_for_update())
    if status is None:
        raise HTTPException(404, "执行批次不存在")
    if status == JobState.REVOKED:
        raise HTTPException(409, "批次已撤回作废，不能出具回执")
    if status != JobState.DONE:
        raise HTTPException(409, "批次执行成功后才能签核")
    try:
        db.execute(insert(reviews).values(run_id=run_id, note=data.note, actor=actor, created_at=int(time())))
    except IntegrityError as exc:
        raise HTTPException(409, "该批次已经签核") from exc
    audit.record(db, "review", actor, "run", run_id)
    return get(db, run_id)
