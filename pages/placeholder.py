"""历史占位页：四个模块均已正式开发，本文件不再被导航引用，仅保留兼容。

文案已更新为真实状态，避免旧版「尚未开发 / 首页显示 0 分钟」等过时说明
在残留引用时误导用户。需要清理文件时请经用户确认后删除。
"""

from __future__ import annotations

import streamlit as st

from pages.ui import inject_css


def render_placeholder(name: str, desc: str) -> None:
    """渲染兼容提示页（正常导航不会进入）。"""
    inject_css()
    st.title(name)
    st.info("该页面为历史占位，当前版本请使用左侧导航进入对应模块。")
    st.write(desc)
    st.caption("课程、任务、学习记录均为本地 SQLite 真实数据。")


def ai_assistant_page() -> None:
    render_placeholder(
        "AI 助手",
        "AI 助手已上线：工具助手可查询任务/课表、计算空闲、生成学习计划，见「AI 助手」。",
    )


def schedule_page() -> None:
    render_placeholder(
        "日程管理",
        "日程管理已上线：支持课程/日程增删改查、周切换与课程表视图，见「日程管理」。",
    )


def tasks_page() -> None:
    render_placeholder(
        "任务中心",
        "任务中心已上线：支持今天/本周等视图、优先级筛选与截止提醒，见「任务中心」。",
    )


def report_page() -> None:
    render_placeholder(
        "学习报告",
        "学习报告已上线：真实学习计时、科目分布与目标分析，见「学习报告」。",
    )
