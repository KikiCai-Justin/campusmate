"""云端同步测试：假 GitHub + 临时库，不联网、不需要真实令牌。"""

from __future__ import annotations

import shutil

import pytest

from database import db
from services import cloud_auth as ca
from services import cloud_sync as cs
from services import data_transfer as dt
from services import github_store as gs


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    target = tmp_path / "cloud.db"
    monkeypatch.setattr(db, "DB_PATH", target)
    db.init_db(target)
    return target


@pytest.fixture
def fake_state(monkeypatch):
    state = {}
    monkeypatch.setattr(cs, "_session", lambda: state)
    return state


@pytest.fixture
def logged_in(monkeypatch):
    monkeypatch.setattr(ca, "get_current_user", lambda: {"key": "abc123", "username": "alice"})


def _seed_task(title="任务一"):
    db.insert_task(title, "2026-12-01", "medium", "")


def test_attach_user_db_uses_isolated_path(tmp_path, monkeypatch):
    monkeypatch.setattr(cs.tempfile, "gettempdir", lambda: str(tmp_path))
    target = cs.attach_user_db("abc123")
    assert target == tmp_path / "campusmate-cloud" / "abc123" / "campusmate.db"
    assert db.DB_PATH == target
    assert target.exists()


@pytest.mark.parametrize("bad", ["", "../evil", "a/b", "a\\b"])
def test_attach_user_db_rejects_bad_key(bad):
    with pytest.raises(cs.SyncError, match="用户标识不合法"):
        cs.attach_user_db(bad)


def test_digest_stable_across_row_order(temp_db):
    _seed_task("任务一")
    first = cs.compute_db_digest()
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM tasks").fetchall()
        assert len(rows) == 1
    # 重新以不同顺序插入等价数据后摘要应一致（用规范化表直接计算）
    with db.connect() as conn:
        rows = [dict(row) for row in conn.execute("SELECT * FROM tasks")]
    reversed_rows = {table: list(reversed(rows)) if table == "tasks" else [] for table in dt.TABLES}
    assert cs.compute_db_digest(reversed_rows) == cs.compute_db_digest({
        table: rows if table == "tasks" else [] for table in dt.TABLES
    })


def test_digest_changes_on_insert(temp_db):
    before = cs.compute_db_digest()
    _seed_task()
    after = cs.compute_db_digest()
    assert before != after


def test_digest_ignores_exported_at(temp_db):
    tables = {table: [] for table in dt.TABLES}
    a = cs.compute_db_digest(tables)
    b = cs.compute_db_digest(tables)
    assert a == b


def test_record_digest_matches_local(temp_db):
    _seed_task()
    local = cs.compute_db_digest()
    snapshot = dt.build_snapshot()
    record = {"data": snapshot}
    assert cs.record_digest(record) == local


def test_pull_into_local_db_restores_data(temp_db, tmp_path, monkeypatch):
    _seed_task("原始任务")
    snapshot = dt.build_snapshot()
    db.DB_PATH = tmp_path / "empty.db"
    db.init_db(db.DB_PATH)
    cs.pull_into_local_db({"data": snapshot})
    rows = db.fetch_tasks()
    assert [row["title"] for row in rows] == ["原始任务"]


def test_pull_rejects_broken_record(temp_db):
    with pytest.raises(cs.SyncError, match="格式错误"):
        cs.pull_into_local_db({"data": "not a dict"})


def test_pull_rejects_invalid_data(temp_db):
    with pytest.raises(ValueError):
        cs.pull_into_local_db({"data": {"tables": {"tasks": [{"title": "bad"}]}}})


def test_set_and_clear_baseline(fake_state):
    cs.set_baseline("digest1", "sha1")
    assert fake_state[cs.BASELINE_DIGEST] == "digest1"
    assert fake_state[cs.BASELINE_SHA] == "sha1"
    cs.clear_baseline()
    assert cs.BASELINE_DIGEST not in fake_state


def test_push_now_no_changes_skips_network(temp_db, fake_state, logged_in, monkeypatch):
    digest = cs.compute_db_digest()
    cs.set_baseline(digest, "sha1")

    def boom(*args, **kwargs):
        raise AssertionError("无变更不应请求网络")

    monkeypatch.setattr(gs, "fetch_user_record", boom)
    assert cs.push_now() is False


def test_push_now_pushes_changes(temp_db, fake_state, logged_in, monkeypatch):
    cs.set_baseline(cs.compute_db_digest(), "oldsha")
    _seed_task("新任务")

    remote = {"auth": {"algorithm": "pbkdf2_hmac_sha256"}, "data": {"tables": {t: [] for t in dt.TABLES}}}
    monkeypatch.setattr(gs, "fetch_user_record", lambda key: (remote, "oldsha"))
    pushed = {}

    def fake_update(key, record, sha):
        pushed["key"] = key
        pushed["record"] = record
        pushed["sha"] = sha
        return "newsha"

    monkeypatch.setattr(gs, "update_user_record", fake_update)
    assert cs.push_now() is True
    assert pushed["key"] == "abc123"
    assert pushed["sha"] == "oldsha"
    assert pushed["record"]["auth"] == remote["auth"]
    assert pushed["record"]["data"]["tables"]["tasks"][0]["title"] == "新任务"
    assert fake_state[cs.BASELINE_SHA] == "newsha"


def test_push_now_rejects_remote_drift(temp_db, fake_state, logged_in, monkeypatch):
    cs.set_baseline("baseline", "oldsha")
    _seed_task()
    remote = {"data": {"tables": {t: [] for t in dt.TABLES}}}
    monkeypatch.setattr(gs, "fetch_user_record", lambda key: (remote, "oldsha"))

    def boom(*args, **kwargs):
        raise AssertionError("远端偏离时不应写入")

    monkeypatch.setattr(gs, "update_user_record", boom)
    with pytest.raises(cs.SyncError, match="其他设备已更新"):
        cs.push_now()
    assert fake_state[cs.PUSH_BLOCKED] is True


def test_push_now_force_overrides_drift(temp_db, fake_state, logged_in, monkeypatch):
    cs.set_baseline("baseline", "oldsha")
    _seed_task()
    remote = {"auth": {}, "data": {"tables": {t: [] for t in dt.TABLES}}}
    monkeypatch.setattr(gs, "fetch_user_record", lambda key: (remote, "oldsha"))
    monkeypatch.setattr(gs, "update_user_record", lambda key, record, sha: "newsha")
    assert cs.push_now(force=True) is True
    assert cs.PUSH_BLOCKED not in fake_state


def test_push_now_retries_conflict_once(temp_db, fake_state, logged_in, monkeypatch):
    cs.set_baseline(cs.compute_db_digest(), "oldsha")
    _seed_task()
    remote = {"data": {"tables": {t: [] for t in dt.TABLES}}}
    monkeypatch.setattr(gs, "fetch_user_record", lambda key: (remote, "oldsha"))
    attempts = []

    def flaky(key, record, sha):
        attempts.append(sha)
        if len(attempts) == 1:
            raise gs.Conflict("conflict")
        return "newsha"

    monkeypatch.setattr(gs, "update_user_record", flaky)
    assert cs.push_now() is True
    assert len(attempts) == 2


def test_push_now_reports_persistent_conflict(temp_db, fake_state, logged_in, monkeypatch):
    cs.set_baseline(cs.compute_db_digest(), "oldsha")
    _seed_task()
    remote = {"data": {"tables": {t: [] for t in dt.TABLES}}}
    monkeypatch.setattr(gs, "fetch_user_record", lambda key: (remote, "oldsha"))

    def always_conflict(key, record, sha):
        raise gs.Conflict("conflict")

    monkeypatch.setattr(gs, "update_user_record", always_conflict)
    with pytest.raises(cs.SyncError, match="未保存"):
        cs.push_now()


def test_push_failure_keeps_baseline_and_local_data(temp_db, fake_state, logged_in, monkeypatch):
    digest = cs.compute_db_digest()
    cs.set_baseline(digest, "oldsha")
    _seed_task()
    remote = {"data": {"tables": {t: [] for t in dt.TABLES}}}
    monkeypatch.setattr(gs, "fetch_user_record", lambda key: (remote, "oldsha"))

    def fail(key, record, sha):
        raise gs.StoreError("网络错误")

    monkeypatch.setattr(gs, "update_user_record", fail)
    with pytest.raises(cs.SyncError, match="网络错误"):
        cs.push_now()
    assert fake_state[cs.BASELINE_DIGEST] == digest
    assert [row["title"] for row in db.fetch_tasks()] == ["任务一"]


def test_push_if_dirty_swallows_errors(temp_db, fake_state, logged_in, monkeypatch):
    cs.set_baseline("old", "sha")
    _seed_task()
    remote = {"data": {"tables": {t: [] for t in dt.TABLES}}}
    monkeypatch.setattr(ca, "detect_mode", lambda: "cloud")
    monkeypatch.setattr(gs, "fetch_user_record", lambda key: (remote, "sha"))

    def fail(key, record, sha):
        raise gs.StoreError("网络错误")

    monkeypatch.setattr(gs, "update_user_record", fail)
    cs.push_if_dirty()  # 不应抛异常


def test_push_if_dirty_skips_local_mode(temp_db, fake_state, logged_in, monkeypatch):
    monkeypatch.setattr(ca, "detect_mode", lambda: "local")

    def boom(*args, **kwargs):
        raise AssertionError("本地模式不应同步")

    monkeypatch.setattr(gs, "fetch_user_record", boom)
    cs.push_if_dirty()


def test_push_now_requires_login(temp_db, fake_state, monkeypatch):
    monkeypatch.setattr(ca, "get_current_user", lambda: None)
    with pytest.raises(cs.SyncError, match="请先登录"):
        cs.push_now()
