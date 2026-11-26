"""任务管理模块自动化测试（SQLite 真实落库）。

运行：.venv/Scripts/python.exe -m pytest test_tasks.py -v
所有测试使用临时数据库，不触碰 campusmate.db。
"""

import sqlite3

import pytest

from database import db


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    """每个测试独立一个临时库，并让 db 模块指向它。"""
    path = tmp_path / "test_campusmate.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


# ---------- 增 ----------

def test_insert_task_persists_all_fields(testdb):
    row = db.insert_task("复习高数", "2026-12-01T09:00:00", "high", "第三章习题")
    assert row["task_id"] > 0
    assert row["title"] == "复习高数"
    assert row["description"] == "第三章习题"
    assert row["deadline"] == "2026-12-01T09:00:00"
    assert row["priority"] == "high"
    assert row["status"] == "todo"
    assert row["created_at"]
    # 重新查询确认真的落库
    assert db.get_task(row["task_id"]) == row


def test_insert_task_defaults(testdb):
    row = db.insert_task("无截止时间任务")
    assert row["deadline"] is None
    assert row["description"] is None
    assert row["priority"] == "medium"


def test_insert_rejects_invalid_input(testdb):
    with pytest.raises(ValueError, match="标题"):
        db.insert_task("   ")
    with pytest.raises(ValueError, match="优先级"):
        db.insert_task("x", priority="urgent")
    with pytest.raises(ValueError, match="截止时间"):
        db.insert_task("x", deadline="明天")
    assert db.fetch_tasks() == []


# ---------- 查 ----------

def test_fetch_all_and_filter_by_status(testdb):
    a = db.insert_task("任务A", "2026-12-02T10:00:00", "high")
    b = db.insert_task("任务B", "2026-12-01T10:00:00", "low")
    db.mark_task_done(b["task_id"])
    all_rows = db.fetch_tasks()
    assert len(all_rows) == 2
    assert [r["task_id"] for r in all_rows] == [b["task_id"], a["task_id"]]  # 截止时间升序
    assert [r["task_id"] for r in db.fetch_tasks(status="todo")] == [a["task_id"]]
    assert [r["task_id"] for r in db.fetch_tasks(status="done")] == [b["task_id"]]


def test_get_task_missing_returns_none(testdb):
    assert db.get_task(999) is None


# ---------- 改内容 / 截止时间 / 优先级 / 状态 ----------

def test_update_title_and_description(testdb):
    row = db.insert_task("原标题", "2026-12-01T10:00:00", "medium", "原描述")
    updated = db.update_task_by_id(row["task_id"], {"title": "新标题", "description": "新描述"})
    assert updated["title"] == "新标题"
    assert updated["description"] == "新描述"
    assert db.get_task(row["task_id"])["title"] == "新标题"


def test_update_deadline(testdb):
    row = db.insert_task("任务", "2026-12-01T10:00:00", "medium")
    updated = db.update_task_by_id(row["task_id"], {"deadline": "2026-12-25T18:30:00"})
    assert updated["deadline"] == "2026-12-25T18:30:00"


def test_update_priority(testdb):
    row = db.insert_task("任务", priority="low")
    assert db.update_task_by_id(row["task_id"], {"priority": "high"})["priority"] == "high"


def test_mark_done_and_reopen(testdb):
    row = db.insert_task("任务")
    assert db.mark_task_done(row["task_id"])["status"] == "done"
    assert db.mark_task_done(row["task_id"], done=False)["status"] == "todo"


def test_update_rejects_unknown_field_and_bad_value(testdb):
    row = db.insert_task("任务")
    with pytest.raises(ValueError, match="不允许更新"):
        db.update_task_by_id(row["task_id"], {"password": "x"})
    with pytest.raises(ValueError, match="优先级"):
        db.update_task_by_id(row["task_id"], {"priority": "invalid"})
    assert db.get_task(row["task_id"])["priority"] == "medium"


def test_update_missing_task_returns_none(testdb):
    assert db.update_task_by_id(999, {"title": "x"}) is None


# ---------- 删 ----------

def test_delete_task(testdb):
    row = db.insert_task("待删除")
    assert db.delete_task(row["task_id"]) is True
    assert db.get_task(row["task_id"]) is None
    assert db.fetch_tasks() == []


def test_delete_missing_returns_false(testdb):
    assert db.delete_task(999) is False


# ---------- 迁移：旧库补列不丢数据 ----------

def test_migration_adds_description_without_data_loss(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    # 用 sqlite3 真正建一个旧版库：tasks 表没有 description 列
    with sqlite3.connect(path) as conn:
        conn.execute(
            """CREATE TABLE tasks (
                task_id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL, deadline TEXT,
                priority TEXT NOT NULL DEFAULT 'medium',
                status TEXT NOT NULL DEFAULT 'todo',
                created_at TEXT NOT NULL)"""
        )
        conn.execute(
            "INSERT INTO tasks (title, created_at) VALUES (?, ?)",
            ("老任务", "2026-01-01T00:00:00"),
        )
    db.init_db(path)
    rows = db.fetch_tasks()
    assert len(rows) == 1
    assert rows[0]["title"] == "老任务"
    assert rows[0]["description"] is None
