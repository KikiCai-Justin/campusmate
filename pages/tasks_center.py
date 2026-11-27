"""任务中心页面：任务的增删改查，数据真实写入 SQLite。

所有写操作调用 database.db 的接口，由数据层统一做输入验证；
页面只负责表单、错误展示与删除二次确认，不自己拼 SQL、不硬编码假数据。
"""

from __future__ import annotations

import streamlit as st

from database import db
from pages.ui import PRIORITY_CN, inject_css
from services import task_view

_PRIORITY_OPTIONS = ["low", "medium", "high"]
_VIEW_OPTIONS = ("today", "week", "todo", "done", "overdue", "all")
_PRIORITY_FILTER_OPTIONS = ("all", "low", "medium", "high")


def _priority_label(value: str) -> str:
    return PRIORITY_CN.get(value, value)


def _iso_to_widget(deadline: str | None):
    """ISO8601 字符串转 (date, time)，供 st.date_input / st.time_input 使用。"""
    if not deadline:
        return None, None
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        return dt.date(), dt.time()
    except ValueError:
        return None, None


def _widget_to_iso(d, t) -> str | None:
    """日期+时间控件合并为 ISO8601；未选日期返回 None。"""
    if d is None:
        return None
    from datetime import datetime, time
    return datetime.combine(d, t or time(23, 59)).strftime("%Y-%m-%dT%H:%M:%S")


def _show_error(action: str, exc: Exception) -> None:
    st.error(f"{action}失败：{exc}")


# ============ 添加任务 ============

def _render_add_form() -> None:
    with st.expander("➕ 添加新任务", expanded=False):
        with st.form("add_task_form", clear_on_submit=True):
            title = st.text_input("任务标题 *", placeholder="例如：复习高数第三章")
            description = st.text_area("任务描述", placeholder="补充说明（可选）", height=70)
            d, t = st.columns(2)
            with d:
                due_date = st.date_input("截止日期", value=None)
            with t:
                due_time = st.time_input("截止时间", value=None)
            priority = st.selectbox(
                "优先级", options=_PRIORITY_OPTIONS,
                format_func=_priority_label, index=1,
            )
            submitted = st.form_submit_button("保存任务", type="primary")
        if submitted:
            deadline = _widget_to_iso(due_date, due_time)
            try:
                row = db.insert_task(title, deadline, priority, description)
                st.success(f"已添加任务 #{row['task_id']}：{row['title']}")
                st.rerun()
            except ValueError as exc:
                _show_error("添加", exc)


# ============ 单条任务卡片 ============

def _render_task(row: dict, now) -> None:
    task_id = row["task_id"]
    done = row["status"] == "done"
    prefix = "✅" if done else "⬜"
    deadline = task_view.format_deadline(row["deadline"])
    badge = "已完成" if done else "待办"
    level = task_view.urgency(row, now)
    urgency_text = task_view.urgency_label(level)

    with st.container(border=True):
        head_l, head_r = st.columns([5, 1])
        with head_l:
            st.markdown(
                f"**{prefix} {row['title']}**  ·  {_priority_label(row['priority'])}优先级"
            )
        with head_r:
            st.caption(f"#{task_id} {badge}")

        # 临近截止：用醒目色块而不是普通 caption，避免被忽略
        if urgency_text:
            st.markdown(
                f'<div class="cm-task-urgency {level}">{urgency_text} · {deadline}</div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption(f"截止：{deadline}")
        if row["description"]:
            st.write(row["description"])

        # 操作按钮区
        act_edit, act_status, act_delete = st.columns(3)
        with act_edit:
            if st.button("✏️ 编辑", key=f"edit_{task_id}"):
                st.session_state[f"editing_{task_id}"] = not st.session_state.get(
                    f"editing_{task_id}", False
                )
                st.rerun()
        with act_status:
            label = "↩️ 重新打开" if done else "✔️ 标记完成"
            if st.button(label, key=f"status_{task_id}"):
                try:
                    db.mark_task_done(task_id, done=not done)
                    st.rerun()
                except ValueError as exc:
                    _show_error("更新状态", exc)
        with act_delete:
            if st.button("🗑️ 删除", key=f"del_{task_id}"):
                # 进入确认态（尚未删除）
                st.session_state["pending_delete"] = task_id
                st.rerun()

        # 删除二次确认：只有点过删除的任务才显示确认按钮
        if st.session_state.get("pending_delete") == task_id:
            st.warning(f"确认删除任务「{row['title']}」？删除后不可恢复。")
            confirm_l, confirm_r = st.columns(2)
            with confirm_l:
                if st.button("确认删除", key=f"confirm_del_{task_id}", type="primary"):
                    try:
                        if db.delete_task(task_id):
                            st.session_state["pending_delete"] = None
                            st.success(f"已删除任务 #{task_id}")
                            st.rerun()
                        else:
                            st.error("删除失败：任务已不存在，请刷新页面")
                    except ValueError as exc:
                        _show_error("删除", exc)
            with confirm_r:
                if st.button("取消", key=f"cancel_del_{task_id}"):
                    st.session_state["pending_delete"] = None
                    st.rerun()

        # 编辑区：内容 / 截止时间 / 优先级一起改
        if st.session_state.get(f"editing_{task_id}", False):
            st.markdown("---")
            with st.form(f"edit_form_{task_id}"):
                new_title = st.text_input("标题 *", value=row["title"], key=f"t_{task_id}")
                new_desc = st.text_area(
                    "描述", value=row["description"] or "", key=f"d_{task_id}", height=70
                )
                old_d, old_t = _iso_to_widget(row["deadline"])
                e1, e2 = st.columns(2)
                with e1:
                    new_d = st.date_input("截止日期", value=old_d, key=f"dd_{task_id}")
                with e2:
                    new_t = st.time_input("截止时间", value=old_t, key=f"dt_{task_id}")
                idx = _PRIORITY_OPTIONS.index(row["priority"]) if row["priority"] in _PRIORITY_OPTIONS else 1
                new_priority = st.selectbox(
                    "优先级", options=_PRIORITY_OPTIONS, format_func=_priority_label,
                    index=idx, key=f"p_{task_id}",
                )
                save = st.form_submit_button("保存修改", type="primary")
                cancel = st.form_submit_button("取消编辑")
            if cancel:
                st.session_state[f"editing_{task_id}"] = False
                st.rerun()
            if save:
                try:
                    db.update_task_by_id(task_id, {
                        "title": new_title,
                        "description": new_desc,
                        "deadline": _widget_to_iso(new_d, new_t),
                        "priority": new_priority,
                    })
                    st.session_state[f"editing_{task_id}"] = False
                    st.success("修改已保存")
                    st.rerun()
                except ValueError as exc:
                    _show_error("修改", exc)


# ============ 页面入口 ============

def tasks_center_page() -> None:
    inject_css()
    st.title("任务中心")
    st.caption("在这里添加、编辑、完成和删除任务，所有改动都会真实保存到 SQLite 数据库。")

    _render_add_form()
    st.divider()

    tasks = db.fetch_tasks()
    if not tasks:
        st.info("还没有任务，点击上方「添加新任务」创建第一条吧。")
        return

    from datetime import datetime
    now = datetime.now()

    view_col, priority_col = st.columns([3, 2])
    with view_col:
        view = st.radio(
            "任务视图", options=_VIEW_OPTIONS,
            format_func=lambda v: task_view.VIEW_LABELS[v],
            horizontal=True, key="task_view",
        )
    with priority_col:
        priority = st.selectbox(
            "优先级筛选", options=_PRIORITY_FILTER_OPTIONS,
            format_func=lambda p: "全部优先级" if p == "all" else _priority_label(p),
            key="task_priority_filter",
        )

    visible = task_view.select_tasks(tasks, view=view, priority=priority, now=now)
    counts = {
        key: len(task_view.select_tasks(tasks, view=key, priority=priority, now=now))
        for key in _VIEW_OPTIONS
    }
    st.caption(
        " · ".join(f"{task_view.VIEW_LABELS[key]} {counts[key]}" for key in _VIEW_OPTIONS)
    )
    st.subheader(f"{task_view.VIEW_LABELS[view]}（{len(visible)} 条）")

    if not visible:
        st.info("这个视图下暂时没有任务，可切换视图或添加新任务。")
        return

    for row in visible:
        _render_task(row, now)
