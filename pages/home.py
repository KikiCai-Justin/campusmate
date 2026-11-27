"""首页：今日日期、今日课程、待办事项、本周学习时间。

数据全部来自本地 SQLite 数据库，无示例或伪造数据；统计口径复用 services.report。
"""

from __future__ import annotations

import html
from datetime import date

import streamlit as st

from database import db
from services import report
from .ui import PRIORITY_CN, WEEKDAY_CN, card, list_items


def _today_label(today: date) -> str:
    """中文日期，去掉月/日的前导零（Windows 不支持 %-m）。"""
    return f"{today.year}年{today.month}月{today.day}日 {WEEKDAY_CN[today.weekday() + 1]}"


def _render_courses(rows: list[dict]) -> None:
    """今日课程：非空时逐条显示，空时显示空状态。"""
    if not rows:
        card("今日课程", "暂无课程", "今天没有课程安排（数据来自本地数据库）")
        return
    lines = []
    for row in rows:
        name = html.escape(str(row.get("name", "")))
        window = f"{row.get('start_time', '')}-{row.get('end_time', '')}"
        location = html.escape(str(row.get("location") or ""))
        detail = f"{name} · {html.escape(window)}" + (f" · {location}" if location else "")
        lines.append(detail)
    st.markdown('<div class="cm-card"><h3>今日课程</h3>', unsafe_allow_html=True)
    list_items(lines)
    st.markdown("</div>", unsafe_allow_html=True)


def _render_tasks(rows: list[dict]) -> None:
    """待办事项：非空时逐条显示，空时显示空状态。"""
    if not rows:
        card("待办事项", "暂无待办", "当前没有未完成的任务")
        return
    lines = []
    for row in rows:
        title = html.escape(str(row.get("title", "")))
        priority = PRIORITY_CN.get(str(row.get("priority", "")), "中")
        deadline = html.escape(str(row.get("deadline") or "未设置"))
        lines.append(
            f'<span class="cm-tag">{priority}</span>{title}'
            f'<div class="cm-note">截止 {deadline}</div>'
        )
    st.markdown('<div class="cm-card"><h3>待办事项</h3>', unsafe_allow_html=True)
    list_items(lines)
    st.markdown("</div>", unsafe_allow_html=True)


def home_page() -> None:
    """渲染首页。"""
    today = date.today()

    st.title("欢迎回到 CampusMate")
    st.caption(_today_label(today))
    st.divider()

    # 数据读取：不加缓存，每次刷新都读真实数据库
    today_courses = db.fetch_schedule(weekday=today.weekday() + 1, kind="course")
    todo_tasks = db.fetch_tasks(status="todo")

    left, middle, right = st.columns(3)
    with left:
        _render_courses(today_courses)
    with middle:
        _render_tasks(todo_tasks)
    with right:
        # 本周学习时间读真实 study_sessions，与学习报告共用统计口径
        weekly = report.weekly_study_minutes(today=today)
        if weekly["minutes"]:
            note = f"本周 {weekly['days_active']} 天有学习记录（{weekly['week_start']} 起）"
        else:
            note = "本周暂无学习记录，可到「学习报告」录入"
        card("本周学习时间", f"{weekly['minutes']} 分钟", note)

    st.caption(
        "数据来自本地数据库 campusmate.db：课程、任务与学习记录均为真实录入内容，"
        "本页不展示任何示例或伪造数据。"
    )
