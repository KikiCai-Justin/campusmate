"""首页模块测试：本周学习时间读真实数据、文案与真实数据一致。

使用 tmp_path + monkeypatch 替换 db.DB_PATH，不污染主库。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from streamlit.testing.v1 import AppTest

from database import db
from services import report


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
