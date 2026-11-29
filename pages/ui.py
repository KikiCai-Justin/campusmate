"""共享 UI 层：浅色主题 CSS、中文常量、卡片渲染。

所有来自数据库的文本在拼进 HTML 前都会 html.escape()，防止注入。
样式值统一收敛到 :root 的 --cm-* 变量，类名与组件函数保持稳定。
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
/* 设计令牌：主色、灰阶、圆角、阴影、字号集中在此，改主题只需改这里 */
:root {
    /* 主色系 */
    --cm-primary: #4F46E5;
    --cm-primary-soft: #EEF2FF;
    --cm-primary-border: #C7D2FE;
    --cm-primary-deep: #312E81;
    --cm-advice-a: #F7F5FF;
    --cm-advice-b: #EEF2FF;
    --cm-advice-border: #DDD6FE;
    /* 文字灰阶（收敛为两档） */
    --cm-text: #1F2430;
    --cm-text-strong: #3A4050;
    --cm-muted: #8A90A0;
    --cm-muted-2: #6B7280;
    /* 面与边框（--cm-surface 与 .streamlit/config.toml 对齐） */
    --cm-white: #FFFFFF;
    --cm-surface: #F6F7FB;
    --cm-border: #E8EAF0;
    --cm-border-soft: #F0F1F5;
    /* 状态色 */
    --cm-danger: #B91C1C;   --cm-danger-bg: #FEE2E2;   --cm-danger-border: #FCA5A5;
    --cm-warn: #C2410C;     --cm-warn-bg: #FFEDD5;     --cm-warn-border: #FDBA74;
    --cm-soon: #92400E;     --cm-soon-bg: #FEF3C7;     --cm-soon-border: #FCD34D;
    --cm-event: #EA580C;    --cm-event-bg: #FFF4E6;    --cm-event-border: #FED7AA;
    --cm-event-deep: #7C2D12;
    /* 考试：玫红，区别于课程的靛紫与日程的橙色 */
    --cm-exam: #BE185D;     --cm-exam-bg: #FDF2F8;     --cm-exam-border: #FBCFE8;
    --cm-exam-deep: #831843;
    /* 圆角 */
    --cm-radius-sm: 6px;
    --cm-radius-md: 10px;
    --cm-radius-lg: 12px;
    --cm-radius-xl: 14px;
    --cm-radius-chip: 8px;
    --cm-radius-pill: 999px;
    /* 阴影 */
    --cm-shadow-1: 0 2px 12px rgba(31,36,48,.05);
    --cm-shadow-2: 0 2px 10px rgba(31,36,48,.04);
    --cm-shadow-hover: 0 3px 10px rgba(31,36,48,.18);
    /* 字号档位 */
    --cm-fs-xs: .72rem;
    --cm-fs-sm: .8rem;
    --cm-fs-base: .88rem;
    --cm-fs-md: .95rem;
    --cm-fs-lg: 1.12rem;
    --cm-fs-xl: 1.6rem;
    --cm-fs-title: 1.7rem;
    /* 布局（媒体查询不支持 var()，900px 断点仍写字面量） */
    --cm-content-width: 1160px;
    --cm-bp-mobile: 900px;
}

/* 布局：略加宽内容区、收紧上下留白，减少大块空白 */
.block-container { padding-top: 1.2rem; padding-bottom: 1.6rem; max-width: var(--cm-content-width); margin: 0 auto; }
[data-testid="stVerticalBlock"] > div:empty { display: none; }
hr.stDivider { margin: .75rem 0; }

/* 信息层级：主标题 / 区块标题 / 说明文字三级分明 */
h1.stTitle { font-size: var(--cm-fs-title); font-weight: 700; color: var(--cm-text); margin: 0 0 .25rem; }
h2.stSubheader {
    font-size: var(--cm-fs-lg); font-weight: 650; color: var(--cm-text);
    margin: 1rem 0 .55rem; padding-left: 10px; border-left: 3px solid var(--cm-primary);
}
/* markdown 的三级/四级标题与 st.subheader 保持同一基线，不改页面元素类型 */
h3, h4 { font-size: var(--cm-fs-md); font-weight: 650; color: var(--cm-text); margin: .9rem 0 .5rem; line-height: 1.4; }
div.stCaption { color: var(--cm-muted); font-size: var(--cm-fs-sm); line-height: 1.5; margin-bottom: .45rem; }

/* 卡片：统一外框、圆角、阴影与最小高度，让并排卡片底部对齐 */
.cm-card {
    background: var(--cm-white); border: 1px solid var(--cm-border); border-radius: var(--cm-radius-xl);
    padding: 13px 16px; box-shadow: var(--cm-shadow-1);
    margin-bottom: 8px; min-height: 84px;
}
.cm-card h3 { font-size: var(--cm-fs-md); color: var(--cm-primary); margin: 0 0 8px; font-weight: 600; }
.cm-card--accent { border-left: 4px solid var(--cm-primary); }
.cm-draft-title { font-size: 1rem; color: var(--cm-text); font-weight: 600; }
.cm-value { font-size: var(--cm-fs-xl); font-weight: 700; color: var(--cm-text); line-height: 1.25; }
.cm-note { color: var(--cm-muted); font-size: var(--cm-fs-sm); margin-top: 6px; line-height: 1.4; }
.cm-tag {
    display: inline-block; padding: 2px 8px; border-radius: var(--cm-radius-pill);
    background: var(--cm-primary-soft); color: var(--cm-primary); font-size: var(--cm-fs-sm); margin-right: 6px;
}
.cm-list { margin: 0; padding-left: 0; list-style: none; }
.cm-list li { padding: 5px 0; border-bottom: 1px solid var(--cm-border-soft); font-size: var(--cm-fs-base); color: var(--cm-text-strong); line-height: 1.45; }
.cm-list li:last-child { border-bottom: none; }
.cm-list .cm-note { margin-top: 2px; }

/* 首页控制台：概览条 / 接下来 / 今日建议 */
.cm-stat {
    background: var(--cm-white); border: 1px solid var(--cm-border); border-radius: var(--cm-radius-lg);
    padding: 13px 10px; text-align: center;
    box-shadow: var(--cm-shadow-2);
}
.cm-stat-value { font-size: var(--cm-fs-xl); font-weight: 700; color: var(--cm-primary); line-height: 1.2; }
.cm-stat-label { color: var(--cm-muted); font-size: var(--cm-fs-sm); margin-top: 3px; }
.cm-next-name { font-weight: 600; font-size: var(--cm-fs-md); color: var(--cm-text); overflow-wrap: anywhere; }
.cm-next-meta { color: var(--cm-muted-2); font-size: var(--cm-fs-sm); margin-top: 5px; line-height: 1.45; }
.cm-advice {
    background: linear-gradient(135deg, var(--cm-advice-a), var(--cm-advice-b));
    border: 1px solid var(--cm-advice-border); border-radius: var(--cm-radius-lg); padding: 14px 16px;
}
.cm-advice-title { color: var(--cm-primary); font-weight: 600; font-size: var(--cm-fs-sm); margin-bottom: 6px; }
.cm-advice-text { color: var(--cm-primary-deep); font-size: var(--cm-fs-md); line-height: 1.55; }
.cm-advice-basis { color: var(--cm-muted); font-size: var(--cm-fs-xs); margin-top: 8px; line-height: 1.4; }
.cm-quick-label { color: var(--cm-primary); font-weight: 600; font-size: var(--cm-fs-sm); margin-bottom: 6px; }

/* 任务中心：临近截止提示 */
.cm-task-urgency {
    display: inline-block; padding: 4px 10px; border-radius: var(--cm-radius-chip);
    font-size: var(--cm-fs-sm); font-weight: 600; margin: 4px 0 2px;
}
.cm-task-urgency.overdue { background: var(--cm-danger-bg); color: var(--cm-danger); border: 1px solid var(--cm-danger-border); }
.cm-task-urgency.today   { background: var(--cm-warn-bg); color: var(--cm-warn); border: 1px solid var(--cm-warn-border); }
.cm-task-urgency.soon    { background: var(--cm-soon-bg); color: var(--cm-soon); border: 1px solid var(--cm-soon-border); }

/* 日程：周导航与类型 chip；三套芯片共用几何变量，保留各自语义色 */
.cm-week-nav-label {
    color: var(--cm-primary); font-weight: 600; font-size: var(--cm-fs-md);
    padding-top: 8px; text-align: right;
}
.cm-kind-chip {
    display: inline-block; padding: 2px 9px; border-radius: var(--cm-radius-pill);
    font-size: var(--cm-fs-sm); font-weight: 600; margin-bottom: 4px;
}
.cm-kind-chip.course { background: var(--cm-primary-soft); color: var(--cm-primary); border: 1px solid var(--cm-primary-border); }
.cm-kind-chip.event  { background: var(--cm-event-bg); color: var(--cm-event); border: 1px solid var(--cm-event-border); }
.cm-kind-chip.exam   { background: var(--cm-exam-bg); color: var(--cm-exam); border: 1px solid var(--cm-exam-border); }

/* 周课程表：星期 × 时间 网格 */
.cm-wg-scroll { overflow-x: auto; margin: 12px 0 4px; }
.cm-week-grid {
    display: grid;
    grid-template-columns: 52px repeat(7, minmax(116px, 1fr));
    min-width: 860px;
    gap: 1px;
    background: var(--cm-border);
    border: 1px solid var(--cm-border);
    border-radius: var(--cm-radius-md);
    overflow: hidden;
    margin: 0;
}
.cm-wg-head {
    background: var(--cm-surface); color: var(--cm-primary); font-weight: 600;
    font-size: var(--cm-fs-sm); text-align: center; padding: 9px 2px;
}
.cm-wg-time {
    background: var(--cm-surface); color: var(--cm-muted); font-size: var(--cm-fs-xs);
    text-align: center; padding: 4px 2px;
}
.cm-wg-cell { background: var(--cm-white); min-height: 30px; }
.cm-wg-cell.cm-wg-quiet { min-height: 12px; }
.cm-wg-time.cm-wg-quiet { padding: 1px 2px; }
.cm-wg-item {
    position: relative; z-index: 2; box-sizing: border-box;
    display: flex; flex-direction: column; text-decoration: none;
    border-radius: var(--cm-radius-sm); padding: 4px 6px; margin: 1px;
    font-size: var(--cm-fs-sm); line-height: 1.28; overflow: hidden;
    transition: box-shadow .15s ease, transform .15s ease;
}
.cm-wg-item:hover { box-shadow: var(--cm-shadow-hover); transform: translateY(-1px); }
.cm-wg-item.course { background: var(--cm-primary-soft); border-left: 3px solid var(--cm-primary); color: var(--cm-primary-deep); }
.cm-wg-item.event  { background: var(--cm-event-bg); border-left: 3px solid var(--cm-event); color: var(--cm-event-deep); }
.cm-wg-item.exam   { background: var(--cm-exam-bg); border-left: 3px solid var(--cm-exam); color: var(--cm-exam-deep); }
/* 名称最多两行，时间与地点单行不省略：保证「名称+时间+地点」都能看见 */
.cm-wg-name {
    font-weight: 600; display: -webkit-box; -webkit-box-orient: vertical;
    -webkit-line-clamp: 2; overflow: hidden; overflow-wrap: anywhere;
}
.cm-wg-meta { color: var(--cm-muted-2); font-size: var(--cm-fs-xs); display: block; flex-shrink: 0; }
.cm-wg-loc {
    color: var(--cm-muted-2); font-size: var(--cm-fs-xs); display: block; flex-shrink: 0;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}

/* 原生组件：按钮、提示条、带边框容器与自绘卡片保持同一套几何 */
button[data-testid^="stBaseButton"] { border-radius: var(--cm-radius-chip); transition: box-shadow .15s ease; }
button[data-testid^="stBaseButton"]:hover { box-shadow: var(--cm-shadow-2); }
[data-testid="stNotification"] { border-radius: var(--cm-radius-md); }
[data-testid="stVerticalBlockBorderWrapper"] { border-radius: var(--cm-radius-lg); border-color: var(--cm-border); }

/* 窄屏：不压缩七列，改为按天列表 */
.cm-daily-list { display: none; }
@media (max-width: 900px) {
    .cm-wg-scroll { display: none; }
    .cm-daily-list { display: block; margin-top: 12px; }
    .cm-day {
        background: var(--cm-white); border: 1px solid var(--cm-border); border-radius: var(--cm-radius-md);
        padding: 9px 12px; margin: 8px 0;
    }
    .cm-day-title { color: var(--cm-primary); font-weight: 600; margin-bottom: 6px; font-size: var(--cm-fs-sm); }
    .cm-day-item {
        display: block; text-decoration: none; padding: 7px 9px; margin: 5px 0;
        border-radius: var(--cm-radius-sm); font-size: var(--cm-fs-base); font-weight: 600;
    }
    .cm-day-item.course { background: var(--cm-primary-soft); border-left: 3px solid var(--cm-primary); color: var(--cm-primary-deep); }
    .cm-day-item.event  { background: var(--cm-event-bg); border-left: 3px solid var(--cm-event); color: var(--cm-event-deep); }
    .cm-day-item.exam   { background: var(--cm-exam-bg); border-left: 3px solid var(--cm-exam); color: var(--cm-exam-deep); }
    .cm-day-meta { display: block; font-size: var(--cm-fs-sm); font-weight: 400; color: var(--cm-muted-2); margin-top: 2px; }
    .cm-week-nav-label { text-align: left; padding-top: 0; }
}
</style>
"""


def inject_css() -> None:
    """注入全局样式；同一轮 script run 只输出一份 <style>。

    入口会在每轮 run 自增 _cm_run_seq。这里比对 seq 实现 run 级幂等，
    不能用「永久布尔」标记：session_state 跨 rerun 持久，rerun 后跳过
    注入会让整页样式丢失。单页直跑（无入口 seq）时退化为每次调用都注入。
    """
    seq = st.session_state.get("_cm_run_seq")
    if seq is not None and st.session_state.get("_cm_css_seq") == seq:
        return
    st.markdown(_CSS, unsafe_allow_html=True)
    if seq is not None:
        st.session_state["_cm_css_seq"] = seq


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
