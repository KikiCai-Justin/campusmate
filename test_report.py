"""学习复盘模块测试：统计口径、学习记录 CRUD、AI 只读、页面渲染。

使用 tmp_path + monkeypatch 替换 db.DB_PATH，不污染主库。
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from agent.llm import LLMResponse, MockLLM
from database import db
from services import ai_review, report


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    path = tmp_path / "report_test.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


# ============ 统计服务：真实数据 ============

def test_today_completed_uses_completed_at(testdb):
    today = date(2026, 11, 26)
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO tasks (title, status, created_at, completed_at) VALUES "
            "('今天完成', 'done', '2026-11-26T09:00:00', '2026-11-26T10:00:00'), "
            "('昨天完成', 'done', '2026-11-25T09:00:00', '2026-11-25T10:00:00'), "
            "('无完成时间', 'done', '2026-11-26T09:00:00', NULL)"
        )
    rows = report.today_completed(today=today)
    assert [r["title"] for r in rows] == ["今天完成"]
    assert report.build_snapshot(today=today)["today_completed_count"] == 1


def test_weekly_completion_excludes_last_week(testdb):
    today = date(2026, 11, 26)  # 周四，本周从 11-23 周一起
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO tasks (title, status, created_at) VALUES "
            "('本周任务1', 'done', '2026-11-23T09:00:00'), "
            "('本周任务2', 'todo', '2026-11-24T09:00:00'), "
            "('上周任务', 'done', '2026-11-20T09:00:00')"
        )
    result = report.weekly_completion(today=today)
    assert result["total"] == 2
    assert result["done"] == 1
    assert result["rate"] == 50.0


def test_weekly_completion_empty(testdb):
    result = report.weekly_completion(today=date(2026, 11, 26))
    assert result["total"] == 0
    assert result["rate"] is None


def test_daily_study_minutes(testdb):
    today = date(2026, 11, 26)
    db.insert_study_session(60, "2026-11-26", "高数")
    db.insert_study_session(30, "2026-11-26", "英语")
    db.insert_study_session(45, "2026-11-25", "专业课")
    rows = report.daily_study_minutes(days=3, today=today)
    by_date = {r["date"]: r["minutes"] for r in rows}
    assert by_date["2026-11-26"] == 90
    assert by_date["2026-11-25"] == 45
    assert by_date["2026-11-24"] == 0


def test_unfinished_task_categories(testdb):
    today = date(2026, 11, 26)
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO tasks (title, status, deadline, created_at) VALUES "
            "('逾期', 'todo', '2026-11-25T20:00:00', '2026-11-20T09:00:00'), "
            "('今天', 'todo', '2026-11-26T20:00:00', '2026-11-20T09:00:00'), "
            "('未来', 'todo', '2026-11-30T20:00:00', '2026-11-20T09:00:00'), "
            "('无期限', 'todo', NULL, '2026-11-20T09:00:00')"
        )
    unfin = report.unfinished_tasks(today=today)
    assert unfin["total"] == 4
    assert [r["title"] for r in unfin["overdue"]] == ["逾期"]
    assert [r["title"] for r in unfin["due_today"]] == ["今天"]
    assert [r["title"] for r in unfin["upcoming"]] == ["未来"]
    assert [r["title"] for r in unfin["no_deadline"]] == ["无期限"]


def test_completion_trend(testdb):
    today = date(2026, 11, 26)
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO tasks (title, status, created_at, completed_at) VALUES "
            "('a', 'done', '2026-11-26T08:00:00', '2026-11-26T09:00:00'), "
            "('b', 'done', '2026-11-26T08:00:00', '2026-11-26T11:00:00'), "
            "('c', 'done', '2026-11-20T08:00:00', '2026-11-20T09:00:00')"
        )
    trend = report.completion_trend(days=3, today=today)
    assert trend[-1]["date"] == "2026-11-26"
    assert trend[-1]["completed"] == 2


# ============ 学习记录 CRUD 与校验 ============

def test_study_session_crud(testdb):
    row = db.insert_study_session(45, "2026-11-26", "高数", "第三章")
    assert row["id"] > 0 and row["minutes"] == 45
    rows = db.fetch_study_sessions("2026-11-26", "2026-11-26")
    assert [r["id"] for r in rows] == [row["id"]]
    assert db.delete_study_session(row["id"]) is True
    assert db.fetch_study_sessions() == []


def test_study_session_validation():
    assert db.validate_study_session(0) is not None
    assert db.validate_study_session(-5) is not None
    assert db.validate_study_session(True) is not None
    assert db.validate_study_session(1441) is not None
    assert db.validate_study_session(30, "2026-02-30") is not None
    assert db.validate_study_session(30, "2026-11-26") is None


# ============ AI 复盘：基于真实数据、只读、失败如实 ============

def test_ai_review_uses_real_numbers(testdb):
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO tasks (title, status, created_at, completed_at) VALUES "
            "('已完成任务', 'done', '2026-11-24T09:00:00', '2026-11-26T10:00:00')"
        )
    db.insert_study_session(120, "2026-11-26", "高数")
    snapshot = report.build_snapshot(today=date(2026, 11, 26))
    result = ai_review.generate_weekly_review(snapshot)
    assert result.ok is True
    assert "120 分钟" in result.text          # 真实学习时长出现在总结里
    assert "100.0%" in result.text             # 真实完成率出现在总结里


def test_ai_review_no_data_not_fabricated(testdb):
    snapshot = report.build_snapshot(today=date(2026, 11, 26))
    result = ai_review.generate_weekly_review(snapshot)
    assert result.ok is True
    assert "0 分钟" in result.text
    assert "暂无学习记录" in result.text


def test_ai_review_does_not_modify_history(testdb):
    """复盘前后 tasks / study_sessions / chat_messages 行数不变。"""
    db.insert_task("已存在任务")
    db.insert_study_session(30, "2026-11-26")
    db.insert_chat_message("user", "历史消息")
    before = (
        len(db.fetch_tasks()),
        len(db.fetch_study_sessions()),
        len(db.fetch_chat_messages()),
    )
    snapshot = report.build_snapshot(today=date(2026, 11, 26))
    result = ai_review.generate_weekly_review(snapshot)
    after = (
        len(db.fetch_tasks()),
        len(db.fetch_study_sessions()),
        len(db.fetch_chat_messages()),
    )
    assert result.ok is True
    assert before == after


def test_ai_review_ignores_model_tool_calls(testdb):
    """即使模型返回工具调用也不执行、不写库。"""
    llm = MockLLM([LLMResponse(
        text="这是总结。",
        tool_calls=[{"name": "insert_study_session", "arguments": {"minutes": 999}}],
    )])
    before = len(db.fetch_study_sessions())
    result = ai_review.generate_weekly_review(
        report.build_snapshot(today=date(2026, 11, 26)), llm=llm
    )
    assert result.ok is True
    assert len(db.fetch_study_sessions()) == before


def test_ai_review_failure_reported(testdb):
    llm = MockLLM([LLMResponse(error="网络超时", error_kind="network")])
    result = ai_review.generate_weekly_review(
        report.build_snapshot(today=date(2026, 11, 26)), llm=llm
    )
    assert result.ok is False
    assert "网络超时" in result.error


# ============ 页面渲染（AppTest） ============

def _app_source() -> str:
    return (
        "import streamlit as st\n"
        "from streamlit.testing.v1 import AppTest\n"
        "from pages.report import report_page\n"
        "report_page()\n"
    )


def test_report_page_empty_state(testdb):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.title[0].value == "📊 学习复盘"
    assert any("暂时没有学习时长和完成记录" in i.value for i in at.info)


def test_report_page_with_real_data(testdb):
    """页面渲染测试：日期基于 today 动态生成，避免硬编码日期跨天后失效。"""
    from streamlit.testing.v1 import AppTest
    # 页面内部用 date.today() 统计，因此测试数据必须对齐"今天"，否则跨天即失败
    today = date.today()
    day = today.isoformat()
    overdue_day = (today - timedelta(days=3)).isoformat()
    created_day = (today - timedelta(days=1)).isoformat()
    db.insert_study_session(90, day, "高数")
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO tasks (title, status, created_at, completed_at, deadline) VALUES "
            "('完成的任务', 'done', ?, ?, ?), "
            "('逾期的任务', 'todo', ?, NULL, ?)",
            (
                f"{created_day}T08:00:00", f"{day}T10:00:00", f"{day}T20:00:00",
                f"{overdue_day}T08:00:00", f"{overdue_day}T20:00:00",
            ),
        )
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    all_text = " ".join(m.value for m in at.markdown)
    assert "逾期的任务" in all_text                       # 未完成提醒来自真实任务
    cards = [m.value for m in at.markdown if "cm-value" in m.value]
    assert any(">1<" in c for c in cards)                  # 今日完成数 = 1
    assert any("分钟" in c for c in cards)                 # 学习时长卡片


# ---------- 趋势图：标准时序数据（阶段 1） ----------

def test_study_frame_is_standard_time_series(testdb):
    """7 天齐全、含 0 值日，横轴按日期而非把日期当系列名。"""
    from pages import report as report_page

    today = date.today()
    db.insert_study_session(45, today.isoformat(), subject="高数")
    frame = report_page._study_frame(report.build_snapshot(today=today))
    assert list(frame.columns) == ["日期", "学习分钟"]
    assert len(frame) == 7
    assert frame["学习分钟"].sum() == 45
    assert (frame["学习分钟"] == 0).any(), "没有记录的日子必须保留为 0"


def test_completion_frame_is_standard_time_series(testdb):
    from pages import report as report_page

    today = date.today()
    row = db.insert_task("今天完成的任务")
    db.mark_task_done(row["task_id"])
    frame = report_page._completion_frame(report.build_snapshot(today=today))
    assert list(frame.columns) == ["日期", "完成任务数"]
    assert len(frame) == 7
    assert frame["完成任务数"].sum() >= 1
    assert (frame["完成任务数"] == 0).any()


def test_report_page_with_charts_renders_without_error(testdb):
    from streamlit.testing.v1 import AppTest

    today = date.today()
    db.insert_study_session(45, today.isoformat())
    row = db.insert_task("今天完成的任务")
    db.mark_task_done(row["task_id"])
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert not at.error, [e.value for e in at.error]
