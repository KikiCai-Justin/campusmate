"""首页：个人控制台——今日概览、接下来、今日建议、快捷操作与当日安排。

数据全部来自本地 SQLite 数据库：课程/日程/考试、任务、学习记录均为真实录入内容，
不展示任何示例或伪造数据。今日建议由 services.suggestion 基于真实记录推导，
不调用大模型、不需要 API Key，也不会臆造空闲时间。
"""

from __future__ import annotations

import html
from datetime import date, datetime, time

import streamlit as st

from database import db
from services import report, suggestion
from services.datetime_cn import cn_deadline
from pages.ui import PRIORITY_CN, WEEKDAY_CN, card, card_html, inject_css


def _today_label(today: date) -> str:
    """中文日期，去掉月/日的前导零（Windows 不支持 %-m）。"""
    return f"{today.year}年{today.month}月{today.day}日 {WEEKDAY_CN[today.weekday() + 1]}"


def _render_courses(rows: list[dict]) -> None:
    """今日课程：整块 HTML 一次渲染，避免列表掉出卡片。"""
    if not rows:
        st.markdown(
            card_html(
                "今日课程",
                '<div class="cm-value">暂无课程</div>',
                "今天没有课程安排（数据来自本地数据库）",
            ),
            unsafe_allow_html=True,
        )
        return
    lines = []
    for row in rows:
        name = html.escape(str(row.get("name", "")))
        window = html.escape(f"{row.get('start_time', '')}-{row.get('end_time', '')}")
        location = html.escape(str(row.get("location") or ""))
        detail = f"{name} · {window}" + (f" · {location}" if location else "")
        lines.append(f"<li>{detail}</li>")
    st.markdown(
        card_html("今日课程", f'<ul class="cm-list">{"".join(lines)}</ul>'),
        unsafe_allow_html=True,
    )


def _render_tasks(rows: list[dict]) -> None:
    """待办事项：整块 HTML 一次渲染，避免列表掉出卡片。"""
    if not rows:
        st.markdown(
            card_html("待办事项", '<div class="cm-value">暂无待办</div>', "当前没有未完成的任务"),
            unsafe_allow_html=True,
        )
        return
    lines = []
    for row in rows:
        title = html.escape(str(row.get("title", "")))
        priority = html.escape(PRIORITY_CN.get(str(row.get("priority", "")), "中"))
        deadline = html.escape(cn_deadline(row.get("deadline")))
        lines.append(
            f'<li><span class="cm-tag">{priority}</span>{title}'
            f'<div class="cm-note">截止 {deadline}</div></li>'
        )
    st.markdown(
        card_html("待办事项", f'<ul class="cm-list">{"".join(lines)}</ul>'),
        unsafe_allow_html=True,
    )


def _render_overview(today: date) -> None:
    """今日概览：课程数、未完成任务数、今日已学习时长。"""
    overview = suggestion.today_overview(today=today)
    items = (
        ("今日课程", f"{overview['course_count']} 节"),
        ("未完成任务", f"{overview['todo_count']} 项"),
        ("今日已学习", f"{overview['study_minutes']} 分钟"),
    )
    for column, (label, value) in zip(st.columns(3), items):
        with column:
            st.markdown(
                f'<div class="cm-stat">'
                f'<div class="cm-stat-value">{html.escape(value)}</div>'
                f'<div class="cm-stat-label">{html.escape(label)}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )


def _render_next(today: date) -> None:
    """接下来：最近一节课或最近一个待办，时间来自真实记录。"""
    courses = db.fetch_schedule(
        weekday=today.isoweekday(), week_start=db.week_start_of(today)
    )
    tasks = db.fetch_tasks(status="todo")
    item = suggestion.next_item(courses, tasks)
    if item is None:
        st.markdown(
            card_html("接下来", '<div class="cm-next-name">暂无安排</div>', "今天接下来没有课程或待办"),
            unsafe_allow_html=True,
        )
        return
    kind_cn = {
        "course": "课程", "event": "日程", "exam": "考试", "task": "任务",
    }.get(item["kind"], "安排")
    body = (
        f'<div class="cm-next-name">{html.escape(item["name"])}</div>'
        f'<div class="cm-next-meta"><span class="cm-tag">{html.escape(kind_cn)}</span>'
        f'{html.escape(item["when"])} · {html.escape(item["detail"])}</div>'
    )
    st.markdown(
        card_html("接下来", body, "依据 courses 与 tasks 表中的真实时间"),
        unsafe_allow_html=True,
    )


def _render_advice(today: date) -> None:
    """今日建议：基于真实课程/任务的确定性建议，并展示数据依据。"""
    advice = suggestion.today_advice(today=today)
    st.markdown(
        f'<div class="cm-advice">'
        f'<div class="cm-advice-title">💡 AI 今日建议</div>'
        f'<div class="cm-advice-text">{html.escape(advice["text"])}</div>'
        f'<div class="cm-advice-basis">{html.escape(advice["basis"])}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


def _quick_actions(today: date) -> None:
    """快捷入口：在首页直接写库，无需切换到其他页面。"""
    st.markdown('<div class="cm-quick-label">快捷操作</div>', unsafe_allow_html=True)
    add_task, add_schedule, add_study = st.columns(3)

    with add_task:
        with st.popover("➕ 添加任务"):
            with st.form("home_quick_task", clear_on_submit=True):
                title = st.text_input("任务标题 *", key="hq_task_title")
                due = st.date_input("截止日期（可选）", value=None, key="hq_task_due")
                priority = st.selectbox(
                    "优先级", options=("low", "medium", "high"),
                    format_func=lambda value: PRIORITY_CN[value], index=1,
                    key="hq_task_priority",
                )
                submitted = st.form_submit_button("保存任务", type="primary")
            if submitted:
                deadline = (
                    datetime.combine(due, time(23, 59)).isoformat() if due else None
                )
                try:
                    row = db.insert_task(title, deadline, priority)
                    st.success(f"已添加任务：{row['title']}")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))

    with add_schedule:
        with st.popover("📅 添加日程"):
            with st.form("home_quick_schedule", clear_on_submit=True):
                name = st.text_input("名称 *", key="hq_sch_name")
                weekday = st.selectbox(
                    "星期", options=list(range(1, 8)),
                    format_func=lambda value: WEEKDAY_CN[value],
                    index=today.isoweekday() - 1, key="hq_sch_weekday",
                )
                start_col, end_col = st.columns(2)
                with start_col:
                    start = st.time_input("开始", value=None, key="hq_sch_start")
                with end_col:
                    end = st.time_input("结束", value=None, key="hq_sch_end")
                submitted = st.form_submit_button("保存日程", type="primary")
            if submitted:
                try:
                    row = db.insert_schedule(
                        name, weekday,
                        start.strftime("%H:%M") if start else "",
                        end.strftime("%H:%M") if end else "",
                    )
                    st.success(f"已添加：{WEEKDAY_CN[weekday]} {row['name']}")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))

    with add_study:
        with st.popover("⏱️ 记录学习"):
            with st.form("home_quick_study", clear_on_submit=True):
                minutes = st.number_input(
                    "学习时长（分钟）", min_value=1, max_value=1440,
                    step=5, value=30, key="hq_study_minutes",
                )
                studied_at = st.date_input("学习日期", value=today, key="hq_study_date")
                subject = st.text_input("科目（可选）", key="hq_study_subject")
                submitted = st.form_submit_button("保存记录", type="primary")
            if submitted:
                try:
                    row = db.insert_study_session(
                        int(minutes), studied_at.isoformat(), subject.strip() or None
                    )
                    st.success(f"已记录 {row['minutes']} 分钟学习")
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))


def home_page() -> None:
    """渲染首页控制台。"""
    inject_css()  # 单页直跑（AppTest）也能拿到全局样式
    today = date.today()

    st.title("欢迎回到 CampusMate")
    st.caption(_today_label(today))
    st.divider()

    # 每次刷新直接读真实数据库，不加缓存
    st.subheader("今日概览")
    _render_overview(today)

    st.markdown("")
    next_col, advice_col = st.columns(2)
    with next_col:
        _render_next(today)
    with advice_col:
        _render_advice(today)

    st.markdown("")
    _quick_actions(today)

    st.divider()
    st.subheader("今天的安排")

    today_courses = db.fetch_schedule(
        weekday=today.isoweekday(), kind="course", week_start=db.week_start_of(today)
    )
    todo_tasks = db.fetch_tasks(status="todo")

    left, middle, right = st.columns(3)
    with left:
        _render_courses(today_courses)
    with middle:
        _render_tasks(todo_tasks)
    with right:
        # 本周学习时长读真实 study_sessions，与学习报告共用统计口径
        weekly = report.weekly_study_minutes(today=today)
        if weekly["minutes"]:
            note = f"本周 {weekly['days_active']} 天有学习记录（{weekly['week_start']} 起）"
        else:
            note = "本周暂无学习记录，可到「学习报告」录入"
        card("本周学习时间", f"{weekly['minutes']} 分钟", note)

    st.caption(
        "数据来自本地数据库 campusmate.db：课程、任务与学习记录均为真实录入内容，"
        "本页不展示任何示例或伪造数据；今日建议由真实课程与任务推导。"
    )
