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
    padding: 15px 18px; box-shadow: 0 2px 12px rgba(31,36,48,.05);
}
.cm-card h3 { font-size: .95rem; color: #4F46E5; margin: 0 0 8px; font-weight: 600; }
.cm-value { font-size: 1.6rem; font-weight: 700; color: #1F2430; line-height: 1.25; }
.cm-note { color: #8A90A0; font-size: .8rem; margin-top: 6px; line-height: 1.4; }
.cm-tag {
    display: inline-block; padding: 2px 8px; border-radius: 999px;
    background: #EEF2FF; color: #4F46E5; font-size: .78rem; margin-right: 6px;
}
.cm-list { margin: 0; padding-left: 0; list-style: none; }
.cm-list li { padding: 5px 0; border-bottom: 1px solid #F0F1F5; font-size: .88rem; color: #3A4050; line-height: 1.45; }
.cm-list li:last-child { border-bottom: none; }
.cm-list .cm-note { margin-top: 2px; }

/* 首页控制台：概览条 / 接下来 / 今日建议 */
.cm-stat {
    background: #fff; border: 1px solid #E8EAF0; border-radius: 12px;
    padding: 13px 10px; text-align: center;
    box-shadow: 0 2px 10px rgba(31,36,48,.04);
}
.cm-stat-value { font-size: 1.5rem; font-weight: 700; color: #4F46E5; line-height: 1.2; }
.cm-stat-label { color: #8A90A0; font-size: .8rem; margin-top: 3px; }
.cm-next-name { font-weight: 600; font-size: 1.02rem; color: #1F2430; overflow-wrap: anywhere; }
.cm-next-meta { color: #6B7280; font-size: .84rem; margin-top: 5px; line-height: 1.45; }
.cm-advice {
    background: linear-gradient(135deg, #F7F5FF, #EEF2FF);
    border: 1px solid #DDD6FE; border-radius: 12px; padding: 14px 16px;
}
.cm-advice-title { color: #4F46E5; font-weight: 600; font-size: .9rem; margin-bottom: 6px; }
.cm-advice-text { color: #312E81; font-size: .95rem; line-height: 1.55; }
.cm-advice-basis { color: #8A90A0; font-size: .75rem; margin-top: 8px; line-height: 1.4; }
.cm-quick-label { color: #4F46E5; font-weight: 600; font-size: .9rem; margin-bottom: 6px; }

/* 周课程表：星期 × 时间 网格 */
.cm-wg-scroll { overflow-x: auto; margin: 12px 0 4px; }
.cm-week-grid {
    display: grid;
    grid-template-columns: 52px repeat(7, minmax(104px, 1fr));
    min-width: 780px;
    gap: 1px;
    background: #E8EAF0;
    border: 1px solid #E8EAF0;
    border-radius: 10px;
    overflow: hidden;
    margin: 0;
}
.cm-wg-head {
    background: #F7F8FC; color: #4F46E5; font-weight: 600;
    font-size: .82rem; text-align: center; padding: 9px 2px;
}
.cm-wg-time {
    background: #F7F8FC; color: #9298A8; font-size: .72rem;
    text-align: center; padding: 4px 2px;
}
.cm-wg-cell { background: #fff; min-height: 26px; }
.cm-wg-cell.cm-wg-quiet { min-height: 11px; }
.cm-wg-time.cm-wg-quiet { padding: 1px 2px; }
.cm-wg-item {
    position: relative; z-index: 2; box-sizing: border-box;
    border-radius: 5px; padding: 5px 6px; margin: 1px;
    font-size: .74rem; line-height: 1.3; overflow: hidden;
}
.cm-wg-item.course { background: #EEF2FF; border-left: 3px solid #4F46E5; color: #312E81; }
.cm-wg-item.event  { background: #FFF4E6; border-left: 3px solid #EA580C; color: #7C2D12; }
.cm-wg-name { font-weight: 600; display: block; overflow-wrap: anywhere; }
.cm-wg-meta { color: #6B7280; font-size: .7rem; display: block; }
</style>
"""


def inject_css() -> None:
    """注入一次全局样式（在入口处调用）。"""
    st.markdown(_CSS, unsafe_allow_html=True)


def card_html(title: str, body: str, note: str = "") -> str:
    """返回一整块卡片 HTML，由调用方一次 st.markdown 渲染。

    关键点：Streamlit 的每个 st.markdown 都是独立 DOM 片段，若把
    '<div>'、列表、'</div>' 分三次输出，浏览器无法正确嵌套，
    就会出现「内容跑到卡片下方 / 留白不均」。用本函数拼成单个字符串可根治。
    body 由调用方负责转义；title 与 note 在此转义。
    """
    note_html = f'<div class="cm-note">{html.escape(note)}</div>' if note else ""
    return (
        f'<div class="cm-card"><h3>{html.escape(title)}</h3>'
        f'{body}{note_html}</div>'
    )


def card(title: str, value: str, note: str) -> None:
    """渲染一张数据卡片。三个参数都会被转义。"""
    st.markdown(
        card_html(
            title,
            f'<div class="cm-value">{html.escape(value)}</div>',
            note,
        ),
        unsafe_allow_html=True,
    )


def list_items(items: list[str]) -> None:
    """渲染字符串列表（已由调用方转义后再传入）。"""
    if not items:
        return
    body = "".join(f"<li>{item}</li>" for item in items)
    st.markdown(f'<ul class="cm-list">{body}</ul>', unsafe_allow_html=True)
