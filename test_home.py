"""首页模块测试：本周学习时间读真实数据、文案与真实数据一致。

使用 tmp_path + monkeypatch 替换 db.DB_PATH，不污染主库。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from database import db
from services import report, suggestion


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    path = tmp_path / "home_test.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


def _app_source() -> str:
    return (
        "import streamlit as st\n"
        "from pages.home import home_page\n"
        "home_page()\n"
    )


def _all_text(at) -> str:
    return "\n".join(
        [m.value for m in at.markdown] + [c.value for c in at.caption]
    )


# ---------- 本周学习时长统计服务 ----------

def test_weekly_study_minutes_only_this_week(testdb):
    today = date.today()
    monday = report.week_start(today)
    db.insert_study_session(45, monday.isoformat(), subject="高数")
    db.insert_study_session(30, (monday + timedelta(days=2)).isoformat(), subject="英语")
    db.insert_study_session(999, (monday - timedelta(days=3)).isoformat(), subject="上周")
    result = report.weekly_study_minutes(today=today)
    assert result["minutes"] == 75
    assert result["days_active"] == 2
    assert result["week_start"] == monday.isoformat()


def test_weekly_study_minutes_empty(testdb):
    result = report.weekly_study_minutes(today=date(2026, 11, 27))
    assert result["minutes"] == 0
    assert result["days_active"] == 0


def test_weekly_and_seven_day_are_different_windows(testdb):
    """「本周」与「近 7 天」是两种口径，函数必须分开，不能混用。"""
    today = date.today()
    monday = report.week_start(today)
    result = report.weekly_study_minutes(today=today)
    assert result["week_start"] == monday.isoformat()
    assert len(report.daily_study_minutes(days=7, today=today)) == 7


# ---------- 首页渲染 ----------

def test_home_page_shows_real_weekly_minutes(testdb):
    monday = report.week_start(date.today())
    db.insert_study_session(50, monday.isoformat())
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    text = _all_text(at)
    assert "50 分钟" in text
    assert "本周 1 天有学习记录" in text


def test_home_page_empty_week_is_honest(testdb):
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    text = _all_text(at)
    assert "0 分钟" in text
    assert "本周暂无学习记录" in text
    assert "当前为空表" not in text
    assert "本版本尚未接入" not in text


def test_home_page_shows_real_course_and_task(testdb):
    """首页课程与任务均来自真实数据，不因文案改动而丢失。"""
    db.insert_schedule("微积分A1", date.today().isoweekday(), "09:55", "12:30")
    db.insert_task("英语四级考试")
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    text = _all_text(at)
    assert "微积分A1" in text
    assert "英语四级考试" in text


# ---------- 今日控制台服务层 ----------

def test_today_overview_counts_real_data(testdb):
    today = date.today()
    db.insert_schedule("微积分A1", today.isoweekday(), "09:55", "12:30")
    db.insert_schedule("英语角", today.isoweekday(), "19:00", "20:00", kind="event")
    db.insert_task("今天到期", deadline=f"{today.isoformat()}T20:00:00")
    db.insert_task("已逾期", deadline=(today - timedelta(days=2)).isoformat() + "T20:00:00")
    db.insert_study_session(45, today.isoformat(), "高数")
    db.insert_study_session(999, (today - timedelta(days=3)).isoformat(), "上周")
    assert suggestion.today_overview(today=today) == {
        "course_count": 1, "todo_count": 2, "overdue_count": 1, "study_minutes": 45,
    }


def test_free_periods_only_from_real_courses(testdb):
    # 无课程或只有一门课时绝不推断空闲
    assert suggestion.free_periods([]) == []
    today = date.today()
    db.insert_schedule("早课", today.isoweekday(), "08:00", "09:40")
    rows = db.fetch_schedule(weekday=today.isoweekday())
    assert suggestion.free_periods(rows) == []
    # 两门课之间才是真实空档，边界就是真实起止时间
    db.insert_schedule("下午课", today.isoweekday(), "13:00", "15:00")
    rows = db.fetch_schedule(weekday=today.isoweekday())
    free = suggestion.free_periods(rows)
    assert len(free) == 1
    assert free[0]["start"] == "09:40" and free[0]["end"] == "13:00"
    # 短于 60 分钟的碎片不返回
    db.insert_schedule("晚课", today.isoweekday(), "15:30", "17:00")
    rows = db.fetch_schedule(weekday=today.isoweekday())
    assert all(p["minutes"] >= 60 for p in suggestion.free_periods(rows))


def test_free_periods_merge_overlapping_courses(testdb):
    """嵌套/重叠课程要合并，不能把上课时间误报成空闲。"""
    today = date.today()
    db.insert_schedule("长课", today.isoweekday(), "08:00", "12:00")
    db.insert_schedule("嵌套课", today.isoweekday(), "09:00", "10:00")
    db.insert_schedule("下午课", today.isoweekday(), "12:30", "14:00")
    rows = db.fetch_schedule(weekday=today.isoweekday())
    assert suggestion.free_periods(rows) == []  # 12:00-12:30 只有 30 分钟


def test_next_item_picks_earliest_upcoming(testdb):
    today = date.today()
    db.insert_schedule("微积分A1", today.isoweekday(), "10:00", "11:30")
    db.insert_task("英语作业", deadline=f"{today.isoformat()}T15:00:00")
    rows = db.fetch_schedule(weekday=today.isoweekday())
    tasks = db.fetch_tasks(status="todo")
    first = suggestion.next_item(rows, tasks, now=datetime.combine(today, time(9, 0)))
    assert first["name"] == "微积分A1" and first["kind"] == "course"
    second = suggestion.next_item(rows, tasks, now=datetime.combine(today, time(12, 0)))
    assert second["name"] == "英语作业" and second["kind"] == "task"
    assert suggestion.next_item(rows, tasks, now=datetime.combine(today, time(23, 0))) is None


def test_advice_never_fabricates_free_time(testdb):
    advice = suggestion.today_advice(today=date.today())
    assert "还没有课程和任务数据" in advice["text"]
    assert "空闲" not in advice["text"]
    assert advice["free"] == []


def test_advice_uses_real_task_and_real_period(testdb):
    today = date.today()
    db.insert_schedule("早课", today.isoweekday(), "08:00", "09:40")
    db.insert_schedule("晚课", today.isoweekday(), "18:00", "19:30")
    db.insert_task("英语四级复习", deadline=(today + timedelta(days=2)).isoformat() + "T20:00:00")
    advice = suggestion.today_advice(today=today)
    assert "09:40-18:00" in advice["text"]
    assert "英语四级复习" in advice["text"]
    assert "courses 表" in advice["basis"]


def test_advice_prioritizes_overdue_task(testdb):
    today = date.today()
    db.insert_schedule("早课", today.isoweekday(), "08:00", "09:40")
    db.insert_task("逾期作业", deadline=(today - timedelta(days=1)).isoformat() + "T20:00:00")
    advice = suggestion.today_advice(today=today)
    assert "已逾期" in advice["text"] and "逾期作业" in advice["text"]


# ---------- 首页控制台渲染与快捷入口 ----------

def test_home_page_shows_console_blocks(testdb):
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("今日概览" in s.value for s in at.subheader)
    text = _all_text(at)
    for label in ("今日课程", "未完成任务", "今日已学习", "接下来", "AI 今日建议", "快捷操作", "本周学习时间"):
        assert label in text, label
    assert len(at.form_submit_button) == 3


def test_home_cards_render_as_single_html_block(testdb):
    today = date.today()
    db.insert_schedule("微积分A1", today.isoweekday(), "09:55", "12:30")
    db.insert_task("英语四级考试")
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    blocks = [m.value for m in at.markdown if "今日课程" in m.value]
    assert blocks, "未找到今日课程卡片"
    assert any('<ul class="cm-list">' in b and b.rstrip().endswith("</div>") for b in blocks), blocks


def test_home_quick_add_task(testdb):
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    at.get_by_key("hq_task_title").set_value("首页快捷任务")
    at.form_submit_button[0].set_value(True)
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any(r["title"] == "首页快捷任务" for r in db.fetch_tasks())


def test_home_quick_add_schedule(testdb):
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    at.get_by_key("hq_sch_name").set_value("首页快捷课程")
    at.get_by_key("hq_sch_start").set_value(time(14, 0))
    at.get_by_key("hq_sch_end").set_value(time(15, 30))
    at.form_submit_button[1].set_value(True)
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    rows = [r for r in db.fetch_schedule() if r["name"] == "首页快捷课程"]
    assert rows and rows[0]["start_time"] == "14:00"


def test_home_quick_record_study(testdb):
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    at.get_by_key("hq_study_minutes").set_value(45)
    at.get_by_key("hq_study_subject").set_value("高数")
    at.form_submit_button[2].set_value(True)
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    rows = db.fetch_study_sessions()
    assert any(r["minutes"] == 45 and r["subject"] == "高数" for r in rows)
    assert suggestion.today_study_minutes() == 45


def test_home_quick_add_empty_task_is_rejected(testdb):
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    at.get_by_key("hq_task_title").set_value("   ")
    at.form_submit_button[0].set_value(True)
    at = at.run()
    assert db.fetch_tasks() == []
    assert any("标题" in e.value for e in at.error)


def test_today_overview_excludes_other_weeks_courses(testdb):
    """仅下周生效的课程不能计入今天的课程数。"""
    today = date.today()
    next_monday = db.week_start_of(today + timedelta(days=7))
    db.insert_schedule("本周课", today.isoweekday(), "08:00", "09:00")
    db.insert_schedule(
        "下周专属课", today.isoweekday(), "10:00", "11:00", week_start=next_monday
    )
    overview = suggestion.today_overview(today=today)
    assert overview["course_count"] == 1


def test_advice_excludes_other_weeks_courses(testdb):
    """今日建议的空档只依据本周真实课程，不把下周课算进来。"""
    today = date.today()
    next_monday = db.week_start_of(today + timedelta(days=7))
    db.insert_schedule("本周早课", today.isoweekday(), "08:00", "09:00")
    db.insert_schedule("本周午课", today.isoweekday(), "13:00", "14:00")
    db.insert_schedule(
        "下周专属课", today.isoweekday(), "10:00", "11:00", week_start=next_monday
    )
    advice = suggestion.today_advice(today=today)
    assert "09:00-13:00" in advice["text"]
    assert "下周专属课" not in advice["text"]


def test_home_page_courses_exclude_other_weeks(testdb):
    """页面渲染的今日课程不含下周专属课。"""
    today = date.today()
    next_monday = db.week_start_of(today + timedelta(days=7))
    db.insert_schedule("本周课", today.isoweekday(), "08:00", "09:00")
    db.insert_schedule(
        "下周专属课", today.isoweekday(), "10:00", "11:00", week_start=next_monday
    )
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    text = "\n".join(str(m.value) for m in at.markdown)
    assert "本周课" in text
    assert "下周专属课" not in text
