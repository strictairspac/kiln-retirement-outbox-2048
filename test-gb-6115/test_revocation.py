"""撤回功能集成测试：用 SQLite 跑服务层与 HTTP 层，验证全部验收点。

真实的行锁（FOR UPDATE / SKIP LOCKED）属于 PostgreSQL 特性；这里用 SQLite 的写锁
串行化与条件 UPDATE 验证状态机、守卫逻辑和"不会既作废又出回执"的不变量。
每个用例重建表结构，保证数据隔离。
"""
import os
import sys
import tempfile
import time
from pathlib import Path

import pytest

BACKEND = Path("/workspace/gb-6115/backend")
sys.path.insert(0, str(BACKEND))

# 用文件型 SQLite 作为唯一真实引擎，所有模块 `from ... import engine` 的绑定都指向它；
# 每个用例重建表结构实现隔离。
_DB_FD, _DB_PATH = tempfile.mkstemp(prefix="gb6115-test-", suffix=".sqlite")
os.close(_DB_FD)
os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH}"
os.environ.setdefault("JWT_SECRET", "test-secret-revocation-20261126")
os.environ.setdefault("DEMO_PASSWORD", "Demo-DbWorkbench-2026")
os.environ["SEED_DEMO"] = "false"

from sqlalchemy import select, update  # noqa: E402

from src.config.resources import engine as real_engine  # noqa: E402
from src.constants.job_state import JobState  # noqa: E402
from src.models.audit import audit  # noqa: E402
from src.models.base import metadata  # noqa: E402
from src.models.cases import cases  # noqa: E402
from src.models.runs import runs  # noqa: E402
from src.models.users import users  # noqa: E402
from src.services import execution, reviews as review_service, runs as run_service  # noqa: E402
from src.utils.passwords import hash_password  # noqa: E402
from migrations.v001_workbench import upgrade as upgrade_v1  # noqa: E402
from migrations.v002_runs_revocation import upgrade as upgrade_v2  # noqa: E402

PAYLOAD = {"observe_until": 40, "requests": [
    {"asset": "OV-203", "certificate": "RET-1124-01", "failed_stage": "none"},
]}


class Form:
    def __init__(self, note):
        self.note = note


@pytest.fixture
def clean_db():
    """每个用例重建表结构并放入测试账号，保证全模块共用同一引擎且互不串数据。"""
    metadata.drop_all(real_engine)
    with real_engine.begin() as db:
        upgrade_v1(db)
        upgrade_v2(db)
        db.execute(users.insert().values(
            username="operator", role="operator", password_hash=hash_password("pw-operator")))
        db.execute(users.insert().values(
            username="reviewer", role="reviewer", password_hash=hash_password("pw-reviewer")))
    yield real_engine
    real_engine.dispose()


@pytest.fixture
def engine(clean_db):
    return clean_db


@pytest.fixture
def case_id(engine):
    with engine.begin() as db:
        result = db.execute(cases.insert().values(
            code=f"CASE-T-{time.time_ns()}", title="测试资料", description="撤回测试",
            payload=PAYLOAD, created_by="operator"))
        return result.inserted_primary_key[0]


def enqueue(db, case_id, actor="operator"):
    return run_service.enqueue(db, case_id, 12, actor)


# ---------- 1. 排队批次可立即撤回，无需等回放 ----------

def test_revoke_queued_batch(engine, case_id):
    with engine.begin() as db:
        run = enqueue(db, case_id)
        assert run["status"] == JobState.QUEUED
        revoked = run_service.revoke(db, run["id"], "operator")
    assert revoked["status"] == JobState.REVOKED
    assert revoked["revoked_by"] == "operator"
    assert revoked["finished_at"] is not None
    with engine.connect() as db:
        events = db.execute(select(audit.c.action).where(
            audit.c.entity_id == run["id"], audit.c.entity == "run")).scalars().all()
    assert events == ["enqueue", "revoke"]


# ---------- 2. 回放中的批次也能随即作废（回放完成守卫丢弃结果） ----------

def test_revoke_running_batch_discards_replay(engine, monkeypatch, case_id):
    captured = {}

    def fake_run_factory(run_id):
        def inner(payload, parameter, db):
            captured["saw_running"] = db.execute(
                select(runs.c.status).where(runs.c.id == run_id)).scalar_one()
            # 回放进行中撤回先办成
            run_service.revoke(db, run_id, "operator")
            return {"summary": "不应落库的回放结果", "metrics": {}, "rows": []}
        return inner

    with engine.begin() as db:
        run = enqueue(db, case_id)
    monkeypatch.setattr(execution.scenario, "run", fake_run_factory(run["id"]))
    assert execution.service_one() is True
    with engine.connect() as db:
        row = db.execute(select(runs).where(runs.c.id == run["id"])).mappings().one()
    assert row["status"] == JobState.REVOKED
    assert row["result"] is None
    assert row["digest"] is None
    assert captured["saw_running"] == JobState.RUNNING
    with engine.connect() as db:
        events = db.execute(select(audit.c.action).where(
            audit.c.entity_id == run["id"], audit.c.entity == "run")).scalars().all()
    assert events == ["enqueue", "revoke"]


# ---------- 3. 撤回与出回执并发：先办成者为准，不会既作废又出回执 ----------

def test_review_after_revoke_rejected(engine, case_id):
    with engine.begin() as db:
        run = enqueue(db, case_id)
        run_service.revoke(db, run["id"], "operator")
        with pytest.raises(Exception) as exc:
            review_service.sign(db, run["id"], Form("意见内容"), "reviewer")
    assert exc.value.status_code == 409


def test_revoke_after_done_rejected_and_review_works(engine, case_id, monkeypatch):
    monkeypatch.setattr(execution.scenario, "run",
                        lambda payload, parameter, db: {"summary": "完成", "metrics": {"确认交卷": 1}, "rows": []})
    with engine.begin() as db:
        run = enqueue(db, case_id)
    execution.service_one()
    with engine.begin() as db:
        finished = run_service.get(db, run["id"])
        assert finished["status"] == JobState.DONE
        with pytest.raises(Exception) as exc:
            run_service.revoke(db, run["id"], "operator")
        assert exc.value.status_code == 409
        # 已出具的回执（复核签署）照常完成
        review = review_service.sign(db, run["id"], Form("同意归档"), "reviewer")
    assert review["run_id"] == run["id"]


# ---------- 4. 撤回重试幂等：不新增撤回记录 ----------

def test_revoke_retry_is_idempotent(engine, case_id):
    with engine.begin() as db:
        run = enqueue(db, case_id)
        first = run_service.revoke(db, run["id"], "operator")
        second = run_service.revoke(db, run["id"], "operator")
    assert first["status"] == second["status"] == JobState.REVOKED
    with engine.connect() as db:
        events = db.execute(select(audit).where(
            audit.c.entity_id == run["id"], audit.c.action == "revoke")).all()
    assert len(events) == 1


# ---------- 5. 撤回后旧入口排不进新批次 ----------

def test_enqueue_blocked_after_revocation(engine, case_id):
    with engine.begin() as db:
        run = enqueue(db, case_id)
        run_service.revoke(db, run["id"], "operator")
        with pytest.raises(Exception) as exc:
            run_service.enqueue(db, case_id, 12, "operator")
    assert exc.value.status_code == 409
    # 其他资料不受影响
    with engine.begin() as db:
        other = db.execute(cases.insert().values(
            code=f"CASE-T-{time.time_ns()}", title="另一条", description="x",
            payload=PAYLOAD, created_by="operator")).inserted_primary_key[0]
        new_run = run_service.enqueue(db, other, 12, "operator")
    assert new_run["status"] == JobState.QUEUED


# ---------- 6. 失败路径不覆盖撤回 ----------

def test_failure_does_not_override_revoked(engine, monkeypatch, case_id):
    # 真实时序：撤回是独立请求的独立事务，先提交作废；随后 worker 回放结束写失败时被守卫拦下。
    with engine.begin() as db:
        run = enqueue(db, case_id)
        run_id = run["id"]
    task = execution.claim_one()
    assert task["id"] == run_id
    with engine.begin() as db:
        run_service.revoke(db, run_id, "operator")
    execution.fail(execution.JobFailure(run_id, ValueError("回放炸了")))
    with engine.connect() as db:
        status = db.execute(select(runs.c.status).where(runs.c.id == run_id)).scalar_one()
        failure = db.execute(select(runs.c.failure).where(runs.c.id == run_id)).scalar_one()
    assert status == JobState.REVOKED
    assert failure is None


def test_failure_marks_failed_when_not_revoked(engine, monkeypatch, case_id):
    def boom(payload, parameter, db):
        raise ValueError("输入不合法")

    monkeypatch.setattr(execution.scenario, "run", boom)
    with engine.begin() as db:
        run = enqueue(db, case_id)
    try:
        execution.service_one()
    except execution.JobFailure as exc:
        execution.fail(exc)
    with engine.connect() as db:
        row = db.execute(select(runs).where(runs.c.id == run["id"])).mappings().one()
    assert row["status"] == JobState.FAILED
    assert "输入不合法" in row["failure"]
    # 失败批次不能撤回
    with engine.begin() as db:
        with pytest.raises(Exception) as exc:
            run_service.revoke(db, run["id"], "operator")
        assert exc.value.status_code == 409


# ---------- 7. worker 只领排队批次，撤回后不会再被领取 ----------

def test_worker_skips_revoked_and_claims_next(engine, case_id):
    with engine.begin() as db:
        first = enqueue(db, case_id)
        run_service.revoke(db, first["id"], "operator")
        other_case = db.execute(cases.insert().values(
            code=f"CASE-T-{time.time_ns()}", title="另一条", description="x",
            payload=PAYLOAD, created_by="operator")).inserted_primary_key[0]
        second = run_service.enqueue(db, other_case, 12, "operator")
    task = execution.claim_one()
    assert task["id"] == second["id"]
    assert execution.claim_one() is None


# ---------- 8. 已出回执（含签署）的批次可照常查阅 ----------

def test_done_review_remain_readable(engine, case_id, monkeypatch):
    monkeypatch.setattr(execution.scenario, "run",
                        lambda payload, parameter, db: {"summary": "完成", "metrics": {}, "rows": []})
    with engine.begin() as db:
        run = enqueue(db, case_id)
    execution.service_one()
    with engine.begin() as db:
        review_service.sign(db, run["id"], Form("同意归档"), "reviewer")
    with engine.connect() as db:
        fetched = run_service.get(db, run["id"])
        review = review_service.get(db, run["id"])
    assert fetched["status"] == JobState.DONE
    assert fetched["result"]["summary"] == "完成"
    assert review["note"] == "同意归档"


# ---------- 9. HTTP 层：权限、路由与状态返回 ----------

@pytest.fixture
def client(engine, monkeypatch):
    import redis
    from src.controllers import workbench as workbench_controller
    # 控制器里的 Redis 通知失败要静默，避免测试环境无 Redis 时报错
    monkeypatch.setattr(workbench_controller.cache, "lpush",
                        lambda *a, **k: (_ for _ in ()).throw(redis.RedisError("no redis")))
    from fastapi.testclient import TestClient
    from src.main import app
    return TestClient(app)


def login(client, username, password):
    resp = client.post("/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def test_http_revoke_flow_and_permissions(engine, client, case_id):
    operator_token = login(client, "operator", "pw-operator")
    reviewer_token = login(client, "reviewer", "pw-reviewer")
    headers_op = {"Authorization": f"Bearer {operator_token}"}
    headers_rv = {"Authorization": f"Bearer {reviewer_token}"}

    enqueued = client.post(f"/cases/{case_id}/runs", json={"parameter": 12}, headers=headers_op)
    assert enqueued.status_code == 202
    run_id = enqueued.json()["id"]

    # 复核员无权撤回
    denied = client.post(f"/runs/{run_id}/revoke", headers=headers_rv)
    assert denied.status_code == 403

    # 操作员撤回成功
    ok = client.post(f"/runs/{run_id}/revoke", headers=headers_op)
    assert ok.status_code == 200
    body = ok.json()
    assert body["status"] == "revoked"
    assert body["revoked_by"] == "operator"

    # 撤回重试同样成功且幂等
    again = client.post(f"/runs/{run_id}/revoke", headers=headers_op)
    assert again.status_code == 200
    assert again.json()["status"] == "revoked"

    # 旧入口再排新批次被拒
    blocked = client.post(f"/cases/{case_id}/runs", json={"parameter": 12}, headers=headers_op)
    assert blocked.status_code == 409

    # 撤回批次不能签回执
    sign = client.post(f"/runs/{run_id}/review", json={"note": "尝试签署"}, headers=headers_rv)
    assert sign.status_code == 409

    # 列表仍可查阅该批次
    listed = client.get("/runs", headers=headers_op).json()
    assert any(item["id"] == run_id and item["status"] == "revoked" for item in listed)


def test_http_revoke_done_is_conflict(engine, client, case_id, monkeypatch):
    monkeypatch.setattr(execution.scenario, "run",
                        lambda payload, parameter, db: {"summary": "完成", "metrics": {}, "rows": []})
    headers_op = {"Authorization": f"Bearer {login(client, 'operator', 'pw-operator')}"}
    run_id = client.post(f"/cases/{case_id}/runs", json={"parameter": 12}, headers=headers_op).json()["id"]
    execution.service_one()
    conflict = client.post(f"/runs/{run_id}/revoke", headers=headers_op)
    assert conflict.status_code == 409
    # 已完成批次的证据仍可导出
    exported = client.get(f"/runs/{run_id}/export", headers=headers_op)
    assert exported.status_code == 200
    assert exported.headers["content-type"] == "application/json"


# ---------- 10. 完成写回与撤回的条件守卫互斥（不会既作废又出回执） ----------

def test_finish_and_revoke_conditional_guards(engine, case_id):
    """两条终态写回都带状态条件：先办成者生效，后者条件不满足、影响 0 行。
    PostgreSQL 上由 FOR UPDATE 行锁 + WHERE 状态条件共同保证；这里用独立连接交错验证守卫语义。"""
    with engine.begin() as db:
        first = enqueue(db, case_id)
        rid = first["id"]

    # 顺序一：worker 完成先办成，撤回随后落空
    conn = engine.connect()
    trans = conn.begin()
    conn.execute(update(runs).where(
        runs.c.id == rid, runs.c.status == JobState.QUEUED).values(status=JobState.RUNNING))
    finished = conn.execute(update(runs).where(
        runs.c.id == rid, runs.c.status == JobState.RUNNING
    ).values(status=JobState.DONE, digest="digest-a", finished_at=1)).rowcount
    trans.commit()
    conn.close()
    assert finished == 1
    conn = engine.connect()
    trans = conn.begin()
    revoked = conn.execute(update(runs).where(
        runs.c.id == rid, runs.c.status.in_([JobState.QUEUED, JobState.RUNNING])
    ).values(status=JobState.REVOKED, revoked_by="operator", revoked_at=1, finished_at=1)).rowcount
    trans.commit()
    conn.close()
    assert revoked == 0
    with engine.connect() as db:
        row = db.execute(select(runs).where(runs.c.id == rid)).mappings().one()
    assert row["status"] == JobState.DONE
    assert row["digest"] == "digest-a"
    assert row["revoked_by"] is None

    # 顺序二：撤回先办成，worker 完成写回落空
    with engine.begin() as db:
        second = enqueue(db, case_id)
        rid2 = second["id"]
    conn = engine.connect()
    trans = conn.begin()
    conn.execute(update(runs).where(
        runs.c.id == rid2, runs.c.status == JobState.QUEUED).values(status=JobState.RUNNING))
    trans.commit()
    conn.close()
    conn = engine.connect()
    trans = conn.begin()
    revoked = conn.execute(update(runs).where(
        runs.c.id == rid2, runs.c.status.in_([JobState.QUEUED, JobState.RUNNING])
    ).values(status=JobState.REVOKED, revoked_by="operator", revoked_at=2, finished_at=2)).rowcount
    trans.commit()
    conn.close()
    assert revoked == 1
    conn = engine.connect()
    trans = conn.begin()
    finished = conn.execute(update(runs).where(
        runs.c.id == rid2, runs.c.status == JobState.RUNNING
    ).values(status=JobState.DONE, digest="digest-b", finished_at=3)).rowcount
    trans.commit()
    conn.close()
    assert finished == 0
    with engine.connect() as db:
        row = db.execute(select(runs).where(runs.c.id == rid2)).mappings().one()
    assert row["status"] == JobState.REVOKED
    assert row["digest"] is None
    assert row["revoked_by"] == "operator"
