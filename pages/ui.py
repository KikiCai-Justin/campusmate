"""共享 UI 层：浅色主题 CSS、中文常量、卡片渲染。

所有来自数据库的文本在拼进 HTML 前都会 html.escape()，防止注入。
"""

from __future__ import annotations

import html

import streamlit as st

WEEKDAY_CN = {
    1: "星期一", 2: "星期二", 3: "星期三", 4: "星期四",
    5: "星期五", 6: "星期六", 7: "星期日",
}
PRIORITY_CN = {"high": "高", "medium": "中", "low": "低"}

_CSS = """
<style>
.block-container { padding-top: 2rem; max-width: 1080px; margin: 0 auto; }
.cm-card {
    background: #fff; border: 1px solid #E8EAF0; border-radius: 14px;
    padding: 20px 22px; box-shadow: 0 2px 12px rgba(31,36,48,.05);
    min-height: 132px;
}
.cm-card h3 { font-size: 1rem; color: #4F46E5; margin: 0 0 12px; font-weight: 600; }
.cm-value { font-size: 1.9rem; font-weight: 700; color: #1F2430; line-height: 1.25; }
.cm-note { color: #8A90A0; font-size: .85rem; margin-top: 6px; }
.cm-tag {
    display: inline-block; padding: 2px 8px; border-radius: 999px;
    background: #EEF2FF; color: #4F46E5; font-size: .78rem; margin-right: 6px;
}
.cm-list { margin: 4px 0 0; padding-left: 0; list-style: none; }
.cm-list li { padding: 5px 0; border-bottom: 1px solid #F0F1F5; font-size: .92rem; color: #3A4050; }
.cm-list li:last-child { border-bottom: none; }
</style>
"""


def inject_css() -> None:
    """注入一次全局样式（在入口处调用）。"""
    st.markdown(_CSS, unsafe_allow_html=True)


def card(title: str, value: str, note: str) -> None:
    """渲染一张数据卡片。三个参数都会被转义。"""
    st.markdown(
        f'<div class="cm-card">'
        f'<h3>{html.escape(title)}</h3>'
        f'<div class="cm-value">{html.escape(value)}</div>'
        f'<div class="cm-note">{html.escape(note)}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


def list_items(items: list[str]) -> None:
    """渲染字符串列表（已由调用方转义后再传入）。"""
    if not items:
        return
    body = "".join(f"<li>{item}</li>" for item in items)
    st.markdown(f'<ul class="cm-list">{body}</ul>', unsafe_allow_html=True)
