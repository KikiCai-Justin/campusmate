"""考试类型与课程单双周自动化测试。

运行：.venv/Scripts/python.exe -m pytest test_schedule_exam_parity.py -q
全部使用临时数据库，不触碰 campusmate.db。
"""

from __future__ import annotations

import sqlite3

import pytest
from streamlit.testing.v1 import AppTest

from agent import tools
from database import db
from pages import schedule as sch
from pages import ui
from services import data_transfer as dt


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    path = tmp_path / "exam_parity.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


# ---------- 考试类型 ----------

def test_insert_exam_persists_kind(testdb):
    row = db.insert_schedule("高数期末", 1, "09:00", "11:00", "exam", "教三-201")
    assert row["kind"] == "exam"
    assert row["week_parity"] == "all"
    assert db.get_schedule(row["course_id"])["kind"] == "exam"
    assert [r["course_id"] for r in db.fetch_schedule(kind="exam")] == [row["course_id"]]


def test_validate_rejects_unknown_kind_and_parity(testdb):
    with pytest.raises(ValueError, match="类型"):
        db.insert_schedule("x", 1, "08:00", "09:00", kind="quiz")
    with pytest.raises(ValueError, match="周次"):
        db.insert_schedule("x", 1, "08:00", "09:00", week_parity="sometimes")


def test_update_can_switch_to_exam_and_parity(testdb):
    row = db.insert_schedule("测验", 2, "10:00", "11:00")
    updated = db.update_schedule_by_id(
        row["course_id"], {"kind": "exam", "week_parity": "odd"}
    )
    assert updated["kind"] == "exam"
    assert updated["week_parity"] == "odd"


def test_exam_counts_as_busy_in_free_time(testdb):
    """考试和课程一样占用时间，AI 计算空档时不能把它当空气。"""
    db.insert_schedule("期末考试", 1, "09:00", "11:00", "exam")
    result = tools.compute_free_time("2026-11-23", "08:00", "12:00")
    assert result["busy_minutes"] == 120
    assert result["free_minutes"] == 120


# ---------- 单双周 ----------

def test_week_parity_of_starts_at_odd():
    assert db.week_parity_of("2026-11-23", "2026-11-23") == "odd"
    assert db.week_parity_of("2026-11-30", "2026-11-23") == "even"
    assert db.week_parity_of("2026-12-07", "2026-11-23") == "odd"
    assert db.week_parity_of("2027-01-04", "2026-11-23") == "odd"  # 第 7 周，跨年仍按周差算


def test_fetch_schedule_filters_odd_and_even(testdb):
    db.set_semester_start("2026-11-23")
    db.insert_schedule("专业课", 1, "08:00", "09:00", week_parity="odd")
    db.insert_schedule("实验课", 1, "10:00", "11:00", week_parity="even")
    db.insert_schedule("每周课", 1, "14:00", "15:00")
    odd = db.fetch_schedule(week_start="2026-11-23")
    even = db.fetch_schedule(week_start="2026-11-30")
    assert [r["name"] for r in odd] == ["专业课", "每周课"]
    assert [r["name"] for r in even] == ["实验课", "每周课"]


def test_specific_week_is_not_limited_by_parity(testdb):
    """指定具体周的条目只在那周出现，不受单双周二次过滤。"""
    db.set_semester_start("2026-11-23")
    row = db.insert_schedule(
        "补课", 1, "08:00", "09:00", week_parity="even", week_start="2026-11-23"
    )
    assert db.fetch_schedule(week_start="2026-11-23")[0]["course_id"] == row["course_id"]
    assert db.fetch_schedule(week_start="2026-11-30") == []


def test_without_anchor_shows_all_parities(testdb):
    """基准被清除后不能隐藏任何条目，宁可每周都显示也不能丢数据。"""
    db.insert_schedule("单周课", 1, "08:00", "09:00", week_parity="odd")
    db.set_setting(db.SEMESTER_START_KEY, None)
    assert db.get_semester_start() is None
    assert [r["name"] for r in db.fetch_schedule(week_start="2026-11-30")] == ["单周课"]


def test_first_parity_item_auto_sets_anchor(testdb):
    """设了单双周却没基准会让人以为功能坏了，首次保存时自动建立基准。"""
    db.insert_schedule(
        "单周课", 1, "08:00", "09:00", week_parity="odd", week_start="2026-11-23"
    )
    assert db.get_semester_start() == "2026-11-23"
    assert db.fetch_schedule(week_start="2026-11-23")[0]["name"] == "单周课"


def test_semester_start_normalizes_to_monday(testdb):
    db.set_semester_start("2026-11-25")  # 星期三
    assert db.get_semester_start() == "2026-11-23"
    with pytest.raises(ValueError, match="格式"):
        db.set_semester_start("不是日期")


def test_clear_semester_start(testdb):
    db.set_semester_start("2026-11-23")
    db.set_setting(db.SEMESTER_START_KEY, None)
    assert db.get_semester_start() is None


# ---------- 迁移 ----------

def test_init_db_migrates_week_parity_without_losing_data(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE courses (course_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "kind TEXT NOT NULL DEFAULT 'course', name TEXT NOT NULL, "
            "weekday INTEGER NOT NULL, start_time TEXT NOT NULL, end_time TEXT NOT NULL, "
            "location TEXT, note TEXT, week_start TEXT)"
        )
        conn.execute(
            "INSERT INTO courses (name, weekday, start_time, end_time, week_start) "
            "VALUES ('旧课程', 1, '08:00', '09:00', '2026-11-23')"
        )
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    rows = db.fetch_schedule()
    assert len(rows) == 1
    assert rows[0]["week_parity"] == "all"
    assert rows[0]["week_start"] == "2026-11-23"
    db.init_db(path)
    assert len(db.fetch_schedule()) == 1


# ---------- 导出导入兼容 ----------

def test_bundle_roundtrip_keeps_exam_and_parity(testdb):
    db.set_semester_start("2026-11-23")
    db.insert_schedule("期末", 1, "09:00", "11:00", "exam", week_parity="odd")
    raw, _ = dt.create_bundle_bytes()
    dt.import_bundle(raw, mode="replace")
    rows = db.fetch_schedule(kind="exam")
    assert len(rows) == 1 and rows[0]["week_parity"] == "odd"
    assert db.get_semester_start() == "2026-11-23"


def test_old_bundle_without_parity_imports_as_weekly(testdb):
    """旧备份包（无 week_parity）必须还能导入，否则本地备份包传不上云端。"""
    snapshot = dt.build_snapshot()
    snapshot["tables"]["courses"].append({
        "course_id": 99,
        "kind": "course",
        "name": "旧课",
        "weekday": 1,
        "start_time": "08:00",
        "end_time": "09:00",
        "location": None,
        "note": None,
        "week_start": None,
    })
    dt.import_snapshot(snapshot, mode="replace")
    row = db.get_schedule(99)
    assert row is not None and row["week_parity"] == "all"


def test_bundle_rejects_invalid_parity(testdb):
    snapshot = dt.build_snapshot()
    snapshot["tables"]["courses"].append({
        "course_id": 99,
        "kind": "course",
        "name": "坏数据",
        "weekday": 1,
        "start_time": "08:00",
        "end_time": "09:00",
        "week_parity": "sometimes",
    })
    with pytest.raises(ValueError, match="周次"):
        dt.import_snapshot(snapshot, mode="replace")


# ---------- 页面与配色 ----------

def test_schedule_page_renders_exam_and_anchor_controls(testdb):
    source = "from pages.schedule import schedule_page\nschedule_page()\n"
    at = AppTest.from_string(source, default_timeout=30).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    text = "\n".join(
        [m.value for m in at.markdown]
        + [c.value for c in at.caption]
        + [s.value for s in at.subheader]
        + [t.value for t in at.title]
    )
    assert "日程管理" in text
    assert "考试" in text  # 统计行「考试 0」与添加表单标题
    assert at.get_by_key("sch_semester_start") is not None  # 学期基准控件存在


def test_exam_css_tokens_and_all_three_rules(testdb):
    css = ui._CSS
    assert "--cm-exam:" in css
    assert "--cm-exam-bg:" in css
    assert ".cm-kind-chip.exam" in css
    assert ".cm-wg-item.exam" in css
    assert ".cm-day-item.exam" in css


def test_week_grid_marks_exam_with_own_class(testdb):
    row = db.insert_schedule("期末", 1, "09:00", "10:00", "exam")
    rendered = sch._build_week_grid_html([row])
    assert "cm-wg-item exam" in rendered
    assert "期末" in rendered


def test_daily_list_marks_exam_with_own_class(testdb):
    row = db.insert_schedule("期末", 1, "09:00", "10:00", "exam")
    rendered = sch._build_daily_list_html([row])
    assert "cm-day-item exam" in rendered


def test_exam_label_icon_and_parity_caption(testdb):
    assert sch._kind_label("exam") == "考试"
    assert sch._KIND_ICON["exam"] == "📝"
    row = db.insert_schedule("单周课", 1, "08:00", "09:00", week_parity="odd")
    assert "单周" in sch._parity_caption(row)
    weekly = db.insert_schedule("每周课", 2, "08:00", "09:00")
    assert sch._parity_caption(weekly) == ""
