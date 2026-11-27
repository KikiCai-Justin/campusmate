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
from services.datetime_cn import cn_deadline
from pages.ui import PRIORITY_CN, inject_css, notify_error, notify_success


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


def _task_choices(include_done: bool = True) -> tuple[list, dict]:
    rows = db.fetch_tasks()
    if not include_done:
        rows = [r for r in rows if r["status"] == "todo"]
    options = [None] + [r["task_id"] for r in rows]
    labels = {None: "不关联任务"}
    labels.update({r["task_id"]: f"{r['title']}（#{r['task_id']}）" for r in rows})
    return options, labels


def _course_choices() -> tuple[list, dict]:
    rows = [r for r in db.fetch_schedule() if r["kind"] == "course"]
    options = [None] + [r["course_id"] for r in rows]
    labels = {None: "不关联课程"}
    labels.update({r["course_id"]: r["name"] for r in rows})
    return options, labels


def _render_timer() -> None:
    """开始 / 暂停 / 继续 / 结束学习；计时状态存 SQLite，刷新页面不丢失。"""
    st.subheader("⏱️ 学习计时器")
    timer = db.get_study_timer()
    if timer:
        minutes = timer["elapsed_seconds"] // 60
        seconds = timer["elapsed_seconds"] % 60
        status = "计时中" if timer["status"] == "running" else "已暂停"
        st.markdown(
            f'<div class="cm-card"><h3>当前状态：{status}</h3>'
            f'<div class="cm-value">{minutes} 分 {seconds} 秒</div>'
            '<div class="cm-note">结束时会按实际整分钟生成一条学习记录，不足 1 分钟不记录。</div></div>',
            unsafe_allow_html=True,
        )
        if timer["status"] == "running":
            c1, c2 = st.columns(2)
            with c1:
                if st.button("⏸️ 暂停", key="timer_pause"):
                    db.pause_study_timer()
                    st.rerun()
            with c2:
                if st.button("⏹️ 结束并记录", key="timer_stop"):
                    result = db.stop_study_timer()
                    if result["session"]:
                        st.success(f"已记录 {result['minutes']} 分钟真实学习时长")
                    else:
                        st.warning("本次不足 1 分钟，未生成学习记录。")
                    st.rerun()
        else:
            c1, c2, c3 = st.columns(3)
            with c1:
                if st.button("▶️ 继续", key="timer_resume"):
                    db.resume_study_timer()
                    st.rerun()
            with c2:
                if st.button("⏹️ 结束并记录", key="timer_stop"):
                    result = db.stop_study_timer()
                    if result["session"]:
                        st.success(f"已记录 {result['minutes']} 分钟真实学习时长")
                    else:
                        st.warning("本次不足 1 分钟，未生成学习记录。")
                    st.rerun()
            with c3:
                if st.button("🗑️ 放弃本次", key="timer_cancel"):
                    db.cancel_study_timer()
                    st.rerun()
        return

    task_options, task_labels = _task_choices()
    course_options, course_labels = _course_choices()
    c1, c2 = st.columns(2)
    with c1:
        task_id = st.selectbox(
            "关联任务（可选）", options=task_options, format_func=lambda v: task_labels[v],
            key="timer_task",
        )
    with c2:
        course_id = st.selectbox(
            "关联课程（可选）", options=course_options, format_func=lambda v: course_labels[v],
            key="timer_course",
        )
    subject = st.text_input("科目（可选，未关联课程/任务时使用）", key="timer_subject")
    if st.button("▶️ 开始学习", key="timer_start"):
        try:
            db.start_study_timer(task_id, course_id, subject.strip() or None)
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))


def _render_study_entry() -> None:
    """手动补录真实学习时长；与计时器写入同一张 study_sessions 表。"""
    _render_timer()
    with st.expander("✍️ 手动补录一段学习时长", expanded=False):
        st.caption("忘记开计时器时可以手动补录，系统会真实保存到本地数据库，不会自动生成或编造。")
        task_options, task_labels = _task_choices()
        course_options, course_labels = _course_choices()
        with st.form("study_session_form", clear_on_submit=True):
            minutes = st.number_input("学习时长（分钟）", min_value=1, max_value=1440, step=5, value=30)
            studied_at = st.date_input("学习日期", value=date.today())
            subject = st.text_input("科目（可选）", placeholder="例如：高等数学")
            note = st.text_input("备注（可选）", placeholder="例如：复习第三章")
            c1, c2 = st.columns(2)
            with c1:
                task_id = st.selectbox(
                    "关联任务（可选）", options=task_options,
                    format_func=lambda v: task_labels[v], key="manual_task",
                )
            with c2:
                course_id = st.selectbox(
                    "关联课程（可选）", options=course_options,
                    format_func=lambda v: course_labels[v], key="manual_course",
                )
            submitted = st.form_submit_button("保存记录")
        if submitted:
            try:
                row = db.insert_study_session(
                    minutes=int(minutes),
                    studied_at=studied_at.isoformat(),
                    subject=subject.strip() or None,
                    note=note.strip() or None,
                    task_id=task_id,
                    course_id=course_id,
                )
                notify_success("记录学习时长", f"{row['studied_at']} {row['minutes']} 分钟")
                st.rerun()
            except ValueError as exc:
                notify_error("记录学习时长", str(exc))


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
            st.write(f"- 🔴 **{html.escape(r['title'])}**　截止 {cn_deadline(r['deadline'])}")
    if unfin["due_today"]:
        st.markdown(f"**📌 今天到期（{len(unfin['due_today'])}）**")
        for r in unfin["due_today"]:
            st.write(f"- 🟠 **{html.escape(r['title'])}**　截止 {cn_deadline(r['deadline'])}")
    if unfin["upcoming"]:
        st.markdown("**🗓️ 即将到来**")
        for r in unfin["upcoming"]:
            label = PRIORITY_CN.get(r["priority"], r["priority"])
            st.write(f"- {html.escape(r['title'])}　截止 {cn_deadline(r['deadline'])}　优先级：{label}")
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


def _subject_frame(snapshot: dict) -> pd.DataFrame:
    """科目分布的标准图表数据（只含真实有记录的科目）。"""
    rows = snapshot.get("subject_distribution") or []
    return pd.DataFrame({"科目": [r["subject"] for r in rows], "学习分钟": [r["minutes"] for r in rows]})


def _render_analysis(snapshot: dict) -> None:
    """日/周/月时长、科目分布与目标对比，全部来自真实记录。"""
    st.subheader("学习时长与分布")
    c1, c2, c3 = st.columns(3)
    for col, period, label in (
        (c1, "study_today", "今日学习"),
        (c2, "study_week", "本周学习"),
        (c3, "study_month", "本月学习"),
    ):
        data = snapshot[period]
        note = f"{data['days_active']} 天有记录 · {data['sessions']} 条记录"
        with col:
            _card(label, f"{data['minutes']} 分钟", note if data["minutes"] else "暂无学习记录")

    st.markdown("**近 7 天科目学习分布**")
    frame = _subject_frame(snapshot)
    if frame.empty:
        st.info("近 7 天没有学习记录，暂无科目分布。")
    else:
        st.bar_chart(frame, x="科目", y="学习分钟", y_label="分钟")

    st.markdown("**本周学习目标**")
    goal = snapshot["goal"]
    if goal["goal"]:
        st.markdown(
            f"目标 **{goal['goal']} 分钟** · 实际 **{goal['actual']} 分钟** · "
            f"完成 **{goal['percent']}%**"
            + ("" if goal["met"] else f" · 还差 {goal['remaining']} 分钟")
        )
        st.progress(min(goal["percent"] / 100, 1.0))
    else:
        st.info("尚未设置本周学习目标，可自行设定；系统不会替你假定目标。")
    with st.form("study_goal_form"):
        default_goal = goal["goal"] or 300
        new_goal = st.number_input(
            "本周目标学习时长（分钟）", min_value=0, max_value=100000,
            step=30, value=default_goal, key="weekly_goal_minutes",
        )
        if st.form_submit_button("保存目标"):
            try:
                db.set_setting("weekly_study_goal_minutes", int(new_goal))
                notify_success("保存学习目标", f"{int(new_goal)} 分钟/周")
                st.rerun()
            except ValueError as exc:
                notify_error("保存学习目标", str(exc))


def _render_ai_summary(snapshot: dict) -> None:
    st.subheader("AI 每周复盘总结")
    st.caption("总结仅依据上面的真实统计生成；AI 不会修改任何历史记录。")
    sufficiency = snapshot.get("data_sufficiency") or {}
    if not sufficiency.get("sufficient", True):
        reasons = "；".join(sufficiency.get("reasons", []))
        st.warning(f"【数据不足】{reasons}。生成的总结会明确标注记录不足，仅供参考。")
    if st.button("✨ 生成本周复盘"):
        with st.spinner("正在生成复盘总结…"):
            result = ai_review.generate_weekly_review(snapshot, llm=_llm_instance())
        if result.ok:
            st.session_state["review_text"] = result.text
            notify_success("生成本周复盘")
        else:
            notify_error("生成本周复盘", result.error)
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
    _render_analysis(snapshot)
    st.divider()
    _render_ai_summary(snapshot)
