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


# ---------- 任务视图服务：分类 / 排序 / 格式化 / 临近提示 ----------

def test_format_deadline_readable():
    from services.task_view import format_deadline
    from services.datetime_cn import cn_date, cn_datetime
    assert format_deadline("2026-12-12T23:59:00") == "12月12日 23:59"
    assert format_deadline("2026-01-05T09:05:00") == "1月5日 09:05"
    assert format_deadline(None) == "未设置截止时间"
    assert format_deadline("不是日期") == "未设置截止时间"
    assert cn_date("2026-12-12") == "12月12日"
    assert cn_datetime("2026-12-12T23:59:00") == "12月12日 23:59"
    assert cn_date(None) == "未设置日期"


def test_day_and_week_bounds():
    from datetime import date
    from services.task_view import day_bounds, week_bounds
    # 2026-11-27 是星期五
    assert day_bounds(date(2026, 11, 27))[0].date() == date(2026, 11, 27)
    start, end = week_bounds(date(2026, 11, 27))
    assert start.date() == date(2026, 11, 23)  # 周一
    assert end.date() == date(2026, 11, 30)    # 下周一


def test_urgency_levels(testdb):
    from datetime import datetime
    from services.task_view import urgency
    now = datetime(2026, 11, 27, 14, 0)
    overdue = db.insert_task("逾期", "2026-11-26T10:00:00")
    today = db.insert_task("今天", "2026-11-27T23:00:00")
    soon = db.insert_task("明天上午", "2026-11-28T09:00:00")
    later = db.insert_task("下周", "2026-12-05T09:00:00")
    no_due = db.insert_task("无期限")
    assert urgency(overdue, now) == "overdue"
    assert urgency(today, now) == "today"
    assert urgency(soon, now) == "soon"
    assert urgency(later, now) is None
    assert urgency(no_due, now) is None
    db.mark_task_done(overdue["task_id"])
    finished = db.get_task(overdue["task_id"])
    assert urgency(finished, now) is None  # 重新读库，已完成不再提醒


def test_select_tasks_views_and_priority(testdb):
    from datetime import datetime
    from services.task_view import select_tasks
    now = datetime(2026, 11, 27, 14, 0)
    late = db.insert_task("今天高优先", "2026-11-27T18:00:00", "high")
    tomorrow = db.insert_task("本周中优先", "2026-11-28T10:00:00", "medium")
    next_week = db.insert_task("下周低优先", "2026-12-05T10:00:00", "low")
    old = db.insert_task("上周逾期", "2026-11-20T10:00:00", "high")
    db.mark_task_done(old["task_id"])
    tasks = db.fetch_tasks()

    today_ids = [r["task_id"] for r in select_tasks(tasks, "today", now=now)]
    assert late["task_id"] in today_ids
    assert tomorrow["task_id"] not in today_ids
    week_ids = [r["task_id"] for r in select_tasks(tasks, "week", now=now)]
    assert late["task_id"] in week_ids and tomorrow["task_id"] in week_ids
    assert next_week["task_id"] not in week_ids
    assert [r["task_id"] for r in select_tasks(tasks, "done", now=now)] == [old["task_id"]]
    assert [r["task_id"] for r in select_tasks(tasks, "overdue", now=now)] == []
    high_ids = [r["task_id"] for r in select_tasks(tasks, "all", priority="high", now=now)]
    assert set(high_ids) == {late["task_id"]}


def test_select_tasks_overdue_and_sorting(testdb):
    from datetime import datetime
    from services.task_view import select_tasks
    now = datetime(2026, 11, 27, 14, 0)
    overdue = db.insert_task("逾期任务", "2026-11-25T10:00:00", "medium")
    soon = db.insert_task("临近任务", "2026-11-27T16:00:00", "medium")
    no_due = db.insert_task("无期限任务")
    tasks = db.fetch_tasks()

    assert [r["task_id"] for r in select_tasks(tasks, "overdue", now=now)] == [overdue["task_id"]]
    ordered = [r["task_id"] for r in select_tasks(tasks, "all", now=now)]
    assert ordered == [overdue["task_id"], soon["task_id"], no_due["task_id"]]


# ---------- 页面渲染（AppTest） ----------

def _tasks_app_source() -> str:
    return (
        "import streamlit as st\n"
        "from pages.tasks_center import tasks_center_page\n"
        "tasks_center_page()\n"
    )


def test_tasks_page_views_and_readable_deadline(testdb):
    from streamlit.testing.v1 import AppTest
    from datetime import date, datetime, time

    # 今天 23:55 到期：无论当前几点，都落在「今天要做」视图
    today_due = datetime.combine(date.today(), time(23, 55)).strftime("%Y-%m-%dT%H:%M:%S")
    db.insert_task("复习高数", today_due, "high")
    at = AppTest.from_string(_tasks_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.title[0].value == "任务中心"
    assert at.get_by_key("task_view").value == "today"

    all_text = "\n".join(
        str(getattr(e, "value", ""))
        for attr in ("title", "markdown", "caption", "subheader", "info")
        for e in getattr(at, attr, [])
    )
    assert "复习高数" in all_text
    assert "月" in all_text and "日" in all_text  # 可读日期格式
    assert "T00:00:00" not in all_text

    at.get_by_key("task_view").set_value("week")
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.get_by_key("task_view").value == "week"
    assert any("本周要做" in s.value for s in at.subheader)


def test_tasks_page_priority_filter(testdb):
    from streamlit.testing.v1 import AppTest
    from datetime import datetime, timedelta

    soon = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:00:00")
    db.insert_task("高优先任务", soon, "high")
    db.insert_task("低优先任务", soon, "low")
    at = AppTest.from_string(_tasks_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    at.get_by_key("task_view").set_value("all")  # 用全部视图，避免任务跨日后不在今天视图
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    at.get_by_key("task_priority_filter").set_value("high")
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    all_text = "\n".join(m.value for m in at.markdown)
    assert "高优先任务" in all_text and "低优先任务" not in all_text


def test_tasks_page_delete_two_step(testdb):
    """删除仍为两步确认，切换视图不影响这一约定。"""
    from streamlit.testing.v1 import AppTest

    from datetime import datetime, timedelta
    soon = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:00:00")
    row = db.insert_task("待删除任务", soon)
    at = AppTest.from_string(_tasks_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    at.get_by_key("task_view").set_value("all")  # 用全部视图，避免任务跨日后不在今天视图
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    labels = [b.label for b in at.button]
    assert any("🗑️ 删除" in (l or "") for l in labels)
    assert not any("确认删除" in (l or "") for l in labels)

    at.get_by_key(f"del_{row['task_id']}").set_value(True)
    at = at.run()
    assert any("确认删除" in (b.label or "") for b in at.button)
    assert db.get_task(row["task_id"]) is not None  # 点删除后仍未删

    at.get_by_key(f"confirm_del_{row['task_id']}").set_value(True)
    at = at.run()
    assert db.get_task(row["task_id"]) is None  # 确认后才删
