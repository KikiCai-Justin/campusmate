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
/* 布局：略加宽内容区、收紧上下留白，减少大块空白 */
.block-container { padding-top: 1.2rem; padding-bottom: 1.6rem; max-width: 1160px; margin: 0 auto; }
[data-testid="stVerticalBlock"] > div:empty { display: none; }
hr.stDivider { margin: .75rem 0; }

/* 信息层级：主标题 / 区块标题 / 说明文字三级分明 */
h1.stTitle { font-size: 1.7rem; font-weight: 700; color: #1F2430; margin: 0 0 .25rem; }
h2.stSubheader {
    font-size: 1.12rem; font-weight: 650; color: #1F2430;
    margin: 1rem 0 .55rem; padding-left: 10px; border-left: 3px solid #4F46E5;
}
div.stCaption { color: #8A90A0; font-size: .84rem; line-height: 1.5; margin-bottom: .45rem; }
.cm-card {
    background: #fff; border: 1px solid #E8EAF0; border-radius: 14px;
    padding: 13px 16px; box-shadow: 0 2px 12px rgba(31,36,48,.05);
    margin-bottom: 8px;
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

/* 任务中心：临近截止提示 */
.cm-task-urgency {
    display: inline-block; padding: 4px 10px; border-radius: 8px;
    font-size: .82rem; font-weight: 600; margin: 4px 0 2px;
}
.cm-task-urgency.overdue { background: #FEE2E2; color: #B91C1C; border: 1px solid #FCA5A5; }
.cm-task-urgency.today   { background: #FFEDD5; color: #C2410C; border: 1px solid #FDBA74; }
.cm-task-urgency.soon    { background: #FEF3C7; color: #92400E; border: 1px solid #FCD34D; }

/* 日程：周导航与类型 chip */
.cm-week-nav-label {
    color: #4F46E5; font-weight: 600; font-size: .95rem;
    padding-top: 8px; text-align: right;
}
.cm-kind-chip {
    display: inline-block; padding: 2px 9px; border-radius: 999px;
    font-size: .76rem; font-weight: 600; margin-bottom: 4px;
}
.cm-kind-chip.course { background: #EEF2FF; color: #4F46E5; border: 1px solid #C7D2FE; }
.cm-kind-chip.event  { background: #FFF4E6; color: #C2410C; border: 1px solid #FED7AA; }

/* 周课程表：星期 × 时间 网格 */
.cm-wg-scroll { overflow-x: auto; margin: 12px 0 4px; }
.cm-week-grid {
    display: grid;
    grid-template-columns: 52px repeat(7, minmax(116px, 1fr));
    min-width: 860px;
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
.cm-wg-cell { background: #fff; min-height: 30px; }
.cm-wg-cell.cm-wg-quiet { min-height: 12px; }
.cm-wg-time.cm-wg-quiet { padding: 1px 2px; }
.cm-wg-item {
    position: relative; z-index: 2; box-sizing: border-box;
    display: flex; flex-direction: column; text-decoration: none;
    border-radius: 6px; padding: 4px 6px; margin: 1px;
    font-size: .78rem; line-height: 1.28; overflow: hidden;
    transition: box-shadow .15s ease, transform .15s ease;
}
.cm-wg-item:hover { box-shadow: 0 3px 10px rgba(31,36,48,.18); transform: translateY(-1px); }
.cm-wg-item.course { background: #EEF2FF; border-left: 3px solid #4F46E5; color: #312E81; }
.cm-wg-item.event  { background: #FFF4E6; border-left: 3px solid #EA580C; color: #7C2D12; }
/* 名称最多两行，时间与地点单行不省略：保证「名称+时间+地点」都能看见 */
.cm-wg-name {
    font-weight: 600; display: -webkit-box; -webkit-box-orient: vertical;
    -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere;
}
.cm-wg-meta { color: #4B5563; font-size: .72rem; display: block; flex-shrink: 0; }
.cm-wg-loc {
    color: #6B7280; font-size: .68rem; display: block; flex-shrink: 0;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}

/* 窄屏：不压缩七列，改为按天列表 */
.cm-daily-list { display: none; }
@media (max-width: 900px) {
    .cm-wg-scroll { display: none; }
    .cm-daily-list { display: block; margin-top: 12px; }
    .cm-day {
        background: #fff; border: 1px solid #E8EAF0; border-radius: 10px;
        padding: 9px 12px; margin: 8px 0;
    }
    .cm-day-title { color: #4F46E5; font-weight: 600; margin-bottom: 6px; font-size: .9rem; }
    .cm-day-item {
        display: block; text-decoration: none; padding: 7px 9px; margin: 5px 0;
        border-radius: 6px; font-size: .88rem; font-weight: 600;
    }
    .cm-day-item.course { background: #EEF2FF; border-left: 3px solid #4F46E5; color: #312E81; }
    .cm-day-item.event  { background: #FFF4E6; border-left: 3px solid #EA580C; color: #7C2D12; }
    .cm-day-meta { display: block; font-size: .76rem; font-weight: 400; color: #6B7280; margin-top: 2px; }
    .cm-week-nav-label { text-align: left; padding-top: 0; }
}
</style>
"""


def inject_css() -> None:
    """注入一次全局样式（在入口处调用）。"""
    st.markdown(_CSS, unsafe_allow_html=True)


def notify_success(action: str, detail: str = "") -> None:
    """统一的成功反馈：动作 + 可选细节，避免各页文案不一致。"""
    st.success(f"✅ {action}成功" + (f"：{detail}" if detail else ""))


def notify_error(action: str, error: str) -> None:
    """统一的失败反馈：如实展示原因，不用含糊文案掩盖。"""
    st.error(f"❌ {action}失败：{error}")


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
