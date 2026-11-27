"""学习复盘页：今日完成、本周完成率、学习时长、未完成提醒、趋势图、AI 周总结。

所有数字来自 SQLite 真实数据（services.report），学习时长由用户主动录入，
不自动伪造；没有数据时显示友好空状态。AI 总结只读，不修改任何历史记录。
"""

from __future__ import annotations

import html
from datetime import date

import pandas as pd
import streamlit as st

from agent.llm import build_llm
from database import db
from services import ai_review, report
from pages.ui import PRIORITY_CN, inject_css


def _llm_instance():
    if "review_llm" not in st.session_state:
        st.session_state["review_llm"] = build_llm()
    return st.session_state["review_llm"]


def _card(title: str, value: str, note: str) -> None:
    st.markdown(
        f'<div class="cm-card">'
        f'<h3>{html.escape(title)}</h3>'
        f'<div class="cm-value">{html.escape(value)}</div>'
        f'<div class="cm-note">{html.escape(note)}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )


def _render_study_entry() -> None:
    """录入真实学习时长——写入 study_sessions 表，刷新后仍在。"""
    with st.expander("➕ 记录一段真实学习时长", expanded=False):
        st.caption("学习时长由你手动填写，系统会真实保存到本地数据库，不会自动生成或编造。")
        with st.form("study_session_form", clear_on_submit=True):
            minutes = st.number_input("学习时长（分钟）", min_value=1, max_value=1440, step=5, value=30)
            studied_at = st.date_input("学习日期", value=date.today())
            subject = st.text_input("科目（可选）", placeholder="例如：高等数学")
            note = st.text_input("备注（可选）", placeholder="例如：复习第三章")
            submitted = st.form_submit_button("保存记录")
        if submitted:
            try:
                row = db.insert_study_session(
                    minutes=int(minutes),
                    studied_at=studied_at.isoformat(),
                    subject=subject.strip() or None,
                    note=note.strip() or None,
                )
                st.success(f"已保存：{row['studied_at']} {row['minutes']} 分钟")
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))


def _render_top_cards(snapshot: dict) -> None:
    c1, c2, c3 = st.columns(3)
    with c1:
        cnt = snapshot["today_completed_count"]
        _card("今日完成任务", str(cnt), "按完成时间统计（今天）" if cnt else "今天还没有完成的任务")
    with c2:
        weekly = snapshot["weekly"]
        if weekly["rate"] is None:
            _card("本周完成率", "—", f"{weekly['week_start']} 起暂无新建任务")
        else:
            _card(
                "本周完成率", f"{weekly['rate']}%",
                f"本周新建 {weekly['total']} 个，完成 {weekly['done']} 个",
            )
            st.progress(weekly["rate"] / 100)
    with c3:
        mins = snapshot["study_total_minutes"]
        days = snapshot["study_days_active"]
        _card(
            "近 7 天学习时长", f"{mins} 分钟",
            f"{days} 天有学习记录" if mins else "暂无学习记录，去下方录入",
        )


def _render_unfinished(snapshot: dict) -> None:
    st.subheader("未完成的任务")
    unfin = report.unfinished_tasks()
    if unfin["total"] == 0:
        st.info("太棒了，当前没有未完成的任务。")
        return
    if unfin["overdue"]:
        st.markdown(f"**⚠️ 已逾期（{len(unfin['overdue'])}）**")
        for r in unfin["overdue"]:
            st.write(f"- 🔴 **{html.escape(r['title'])}**　截止 {r['deadline'][:16]}")
    if unfin["due_today"]:
        st.markdown(f"**📌 今天到期（{len(unfin['due_today'])}）**")
        for r in unfin["due_today"]:
            st.write(f"- 🟠 **{html.escape(r['title'])}**　截止 {r['deadline'][:16]}")
    if unfin["upcoming"]:
        st.markdown("**🗓️ 即将到来**")
        for r in unfin["upcoming"]:
            label = PRIORITY_CN.get(r["priority"], r["priority"])
            st.write(f"- {html.escape(r['title'])}　截止 {r['deadline'][:16]}　优先级：{label}")
    if unfin["no_deadline"]:
        st.markdown("**📝 未设截止时间**")
        for r in unfin["no_deadline"]:
            st.write(f"- {html.escape(r['title'])}")


def _study_frame(snapshot: dict) -> pd.DataFrame:
    """近 7 天学习时长的标准时序数据（含 0 值日），供图表与测试共用。"""
    study = snapshot["study_daily"]
    return pd.DataFrame({
        "日期": [d["label"] for d in study],
        "学习分钟": [d["minutes"] for d in study],
    })


def _completion_frame(snapshot: dict) -> pd.DataFrame:
    """近 7 天完成任务数的标准时序数据（含 0 值日）。"""
    finish = snapshot["completion_trend"]
    return pd.DataFrame({
        "日期": [d["label"] for d in finish],
        "完成任务数": [d["completed"] for d in finish],
    })


def _render_charts(snapshot: dict) -> None:
    st.subheader("学习趋势（近 7 天）")
    finish = snapshot["completion_trend"]
    if snapshot["study_total_minutes"] == 0 and not any(d["completed"] for d in finish):
        st.info("暂时没有学习时长和完成记录，录入学习时长或完成任务后，这里会显示真实趋势图。")
        return
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**每日学习时长（分钟）**")
        if snapshot["study_total_minutes"] > 0:
            st.bar_chart(_study_frame(snapshot), x="日期", y="学习分钟", y_label="分钟")
        else:
            st.caption("暂无学习时长记录")
    with c2:
        st.markdown("**每日完成任务数**")
        if any(d["completed"] for d in finish):
            st.bar_chart(_completion_frame(snapshot), x="日期", y="完成任务数", y_label="个")
        else:
            st.caption("近 7 天暂无完成任务")
    st.caption("图表数据来自本地 SQLite 的 study_sessions 与 tasks 表，未使用示例数据。")


def _render_ai_summary(snapshot: dict) -> None:
    st.subheader("AI 每周复盘总结")
    st.caption("总结仅依据上面的真实统计生成；AI 不会修改任何历史记录。")
    if st.button("✨ 生成本周复盘"):
        with st.spinner("正在生成复盘总结…"):
            result = ai_review.generate_weekly_review(snapshot, llm=_llm_instance())
        if result.ok:
            st.session_state["review_text"] = result.text
        else:
            st.error(result.error)
    if st.session_state.get("review_text"):
        st.markdown(
            '<div class="cm-card" style="border-left:4px solid #4F46E5">'
            + html.escape(st.session_state["review_text"]).replace("\n", "<br>")
            + "</div>",
            unsafe_allow_html=True,
        )


def report_page() -> None:
    inject_css()
    st.title("📊 学习复盘")
    st.caption("所有统计均来自本地真实数据（任务与学习记录），不展示示例或伪造数字。")

    _render_study_entry()
    st.divider()

    snapshot = report.build_snapshot()
    _render_top_cards(snapshot)
    st.divider()
    _render_unfinished(snapshot)
    st.divider()
    _render_charts(snapshot)
    st.divider()
    _render_ai_summary(snapshot)
