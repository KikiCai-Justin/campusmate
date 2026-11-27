"""未开发模块的统一占位页：明确告知模块尚未开发，不伪装功能。"""

from __future__ import annotations

import streamlit as st

from pages.ui import inject_css


def render_placeholder(name: str, desc: str) -> None:
    """渲染一个占位页。"""
    inject_css()
    st.title(name)
    st.info("该模块尚未开发，当前版本只有首页提供真实数据。")
    st.write(desc)
    st.caption("请通过左侧导航切换到「首页」查看已有数据。")


def ai_assistant_page() -> None:
    render_placeholder(
        "AI 助手",
        "AI 助手依赖 Agent 六步循环与工具层，目前仍是骨架，未接入。",
    )


def schedule_page() -> None:
    render_placeholder(
        "日程管理",
        "日程的新增与编辑将在数据层写接口完成后开放。",
    )


def tasks_page() -> None:
    render_placeholder(
        "任务中心",
        "任务的创建与修改尚未实现，首页仅展示真实待办。",
    )


def report_page() -> None:
    render_placeholder(
        "学习报告",
        "学习时长统计与周报尚未接入，首页显示 0 分钟。",
    )
