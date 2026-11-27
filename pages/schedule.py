"""日程管理页面：课程与日程的增删改查，数据真实写入 SQLite。

与任务中心保持一致的交互约定：
- 所有写操作走 database.db，由数据层校验；页面不拼 SQL、不硬编码假数据。
- 删除两步确认：先点「删除」进入确认态，再点「确认删除」才真正执行。
- 按星期分组展示，空分组不显示，全部为空时给出友好空状态。
- 支持筛选「全部 / 课程 / 日程」，方便查看。

注意：本页数据与 Agent 的 get_calendar / get_free_time 共享同一张 courses 表，
新增课程后，AI 查询与空闲时间计算会自动包含这些真实日程。
"""

from __future__ import annotations

import html
import math

import streamlit as st

from database import db
from .ui import WEEKDAY_CN, inject_css

_KIND_OPTIONS = ("course", "event")
_KIND_CN = {"course": "课程", "event": "日程"}
_KIND_ICON = {"course": "📚", "event": "📌"}


def _kind_label(value: str) -> str:
    return _KIND_CN.get(value, value)


def _show_error(action: str, exc: Exception) -> None:
    st.error(f"{action}失败：{exc}")


# ============ 添加表单 ============

def _render_add_form() -> None:
    with st.expander("➕ 添加课程 / 日程", expanded=False):
        with st.form("add_schedule_form", clear_on_submit=True):
            kind = st.selectbox(
                "类型", options=_KIND_OPTIONS, format_func=_kind_label, index=0,
            )
            name = st.text_input("名称 *", placeholder="例如：高等数学 / 英语角")
            weekday = st.selectbox(
                "星期 *", options=list(range(1, 8)),
                format_func=lambda d: WEEKDAY_CN[d], index=0,
            )
            c1, c2 = st.columns(2)
            with c1:
                start_time = st.time_input("开始时间", value=None)
            with c2:
                end_time = st.time_input("结束时间", value=None)
            location = st.text_input("地点（可选）", placeholder="例如：教三-201")
            note = st.text_input("备注（可选）", placeholder="补充说明")
            submitted = st.form_submit_button("保存", type="primary")
        if submitted:
            start = start_time.strftime("%H:%M") if start_time else ""
            end = end_time.strftime("%H:%M") if end_time else ""
            try:
                row = db.insert_schedule(
                    name, weekday, start, end, kind,
                    location.strip() or None, note.strip() or None,
                )
                st.success(
                    f"已添加{WEEKDAY_CN[weekday]} {start}-{end} 的{_kind_label(kind)}：{row['name']}"
                )
                st.rerun()
            except ValueError as exc:
                _show_error("添加", exc)


# ============ 单条卡片 ============

def _render_schedule_item(row: dict) -> None:
    course_id = row["course_id"]
    kind = row["kind"]
    with st.container(border=True):
        head_l, head_r = st.columns([5, 1])
        with head_l:
            st.markdown(
                f"**{_KIND_ICON.get(kind, '📌')} {html.escape(row['name'])}**"
            )
        with head_r:
            st.caption(f"#{course_id} {_kind_label(kind)}")

        st.caption(
            f"{WEEKDAY_CN[row['weekday']]}　{row['start_time']} - {row['end_time']}"
            + (f"　|　地点：{html.escape(row['location'])}" if row.get("location") else "")
        )
        if row.get("note"):
            st.caption(f"备注：{html.escape(row['note'])}")

        act_edit, act_delete = st.columns(2)
        with act_edit:
            if st.button("✏️ 编辑", key=f"sch_edit_{course_id}"):
                st.session_state[f"sch_editing_{course_id}"] = not st.session_state.get(
                    f"sch_editing_{course_id}", False
                )
                st.rerun()
        with act_delete:
            if st.button("🗑️ 删除", key=f"sch_del_{course_id}"):
                st.session_state["sch_pending_delete"] = course_id
                st.rerun()

        # 删除两步确认
        if st.session_state.get("sch_pending_delete") == course_id:
            st.warning(f"确认删除「{html.escape(row['name'])}」？删除后不可恢复。")
            confirm_l, confirm_r = st.columns(2)
            with confirm_l:
                if st.button("确认删除", key=f"sch_confirm_del_{course_id}", type="primary"):
                    try:
                        if db.delete_schedule(course_id):
                            st.session_state["sch_pending_delete"] = None
                            st.success(f"已删除 #{course_id}")
                            st.rerun()
                        else:
                            st.error("删除失败：记录已不存在，请刷新页面")
                    except ValueError as exc:
                        _show_error("删除", exc)
            with confirm_r:
                if st.button("取消", key=f"sch_cancel_del_{course_id}"):
                    st.session_state["sch_pending_delete"] = None
                    st.rerun()

        # 编辑区
        if st.session_state.get(f"sch_editing_{course_id}", False):
            st.markdown("---")
            with st.form(f"sch_edit_form_{course_id}"):
                new_kind = st.selectbox(
                    "类型", options=_KIND_OPTIONS,
                    format_func=_kind_label,
                    index=_KIND_OPTIONS.index(kind) if kind in _KIND_OPTIONS else 0,
                    key=f"sch_k_{course_id}",
                )
                new_name = st.text_input("名称 *", value=row["name"], key=f"sch_n_{course_id}")
                new_weekday = st.selectbox(
                    "星期", options=list(range(1, 8)),
                    format_func=lambda d: WEEKDAY_CN[d],
                    index=row["weekday"] - 1, key=f"sch_w_{course_id}",
                )
                from datetime import time as dt_time
                sh, sm = map(int, row["start_time"].split(":"))
                eh, em = map(int, row["end_time"].split(":"))
                e1, e2 = st.columns(2)
                with e1:
                    new_start = st.time_input("开始时间", value=dt_time(sh, sm), key=f"sch_s_{course_id}")
                with e2:
                    new_end = st.time_input("结束时间", value=dt_time(eh, em), key=f"sch_e_{course_id}")
                new_location = st.text_input(
                    "地点", value=row.get("location") or "", key=f"sch_l_{course_id}"
                )
                new_note = st.text_input(
                    "备注", value=row.get("note") or "", key=f"sch_no_{course_id}"
                )
                save = st.form_submit_button("保存修改", type="primary")
                cancel = st.form_submit_button("取消编辑")
            if cancel:
                st.session_state[f"sch_editing_{course_id}"] = False
                st.rerun()
            if save:
                try:
                    db.update_schedule_by_id(course_id, {
                        "kind": new_kind,
                        "name": new_name,
                        "weekday": new_weekday,
                        "start_time": new_start.strftime("%H:%M"),
                        "end_time": new_end.strftime("%H:%M"),
                        "location": new_location.strip() or None,
                        "note": new_note.strip() or None,
                    })
                    st.session_state[f"sch_editing_{course_id}"] = False
                    st.success("修改已保存")
                    st.rerun()
                except ValueError as exc:
                    _show_error("修改", exc)


# ============ 周课程表视图 ============

_SLOT_MINUTES = 30


def _time_to_minutes(hhmm: str) -> int:
    """把 HH:MM 转为当天分钟数（数据层已保证格式合法且结束晚于开始）。"""
    hour, minute = map(int, hhmm.split(":"))
    return hour * 60 + minute


def _assign_lanes(blocks: list[dict]) -> dict[int, tuple[int, int]]:
    """同列且格区间相交的块归为一组，返回 id(block) -> (组内数量, 组内序号)。

    30 分钟粒度下，08:00-09:40 与 09:55-12:30 会共用「09:30」格。
    若不做处理，CSS Grid 里后渲染的块会盖住前面的。这里把同组块并排显示。
    """
    lanes: dict[int, tuple[int, int]] = {}
    by_col: dict[int, list[dict]] = {}
    for block in blocks:
        by_col.setdefault(block["col"], []).append(block)

    def settle(cluster: list[dict]) -> None:
        for index, item in enumerate(cluster):
            lanes[id(item)] = (len(cluster), index)

    for group in by_col.values():
        group.sort(key=lambda b: (b["row_start"], b["row_end"]))
        cluster: list[dict] = []
        cluster_end = -1
        for block in group:
            if cluster and block["row_start"] < cluster_end:
                cluster.append(block)
                cluster_end = max(cluster_end, block["row_end"])
            else:
                settle(cluster)
                cluster = [block]
                cluster_end = block["row_end"]
        settle(cluster)
    return lanes


def _build_week_grid_html(rows: list[dict]) -> str:
    """把真实日程拼成「星期 × 时间」课程表 HTML。

    时间轴以 30 分钟为一格，范围按真实数据动态展开，但至少覆盖 08:00-18:00。
    - 同格冲突的块并排显示，避免遮挡；整小时无课的行压矮，减少无意义留白。
    - 块内只放名称与时间；地点、备注、类型放 title 悬浮展示，避免文字拥挤。
    - 所有来自数据库的文本都会 html.escape()，防止注入。
    """
    if not rows:
        return ""

    starts = [_time_to_minutes(r["start_time"]) for r in rows]
    ends = [_time_to_minutes(r["end_time"]) for r in rows]

    # 时间轴对齐到整点（偶数格），至少覆盖 08:00-18:00
    min_slot = min(min(starts) // _SLOT_MINUTES, 16)
    max_slot = max(math.ceil(max(ends) / _SLOT_MINUTES), 36)
    min_slot = (min_slot // 2) * 2
    max_slot = ((max_slot + 1) // 2) * 2
    min_slot = max(0, min_slot)
    max_slot = min(48, max_slot)  # 不越过 24:00
    if max_slot <= min_slot:
        max_slot = min_slot + 2

    blocks = []
    for row in sorted(rows, key=lambda x: (x["weekday"], x["start_time"])):
        start = _time_to_minutes(row["start_time"])
        end = _time_to_minutes(row["end_time"])
        row_start = 2 + (start // _SLOT_MINUTES - min_slot)
        row_span = max(1, math.ceil((end - start) / _SLOT_MINUTES))
        blocks.append({
            "row": row,
            "col": row["weekday"] + 1,
            "row_start": row_start,
            "row_span": row_span,
            "row_end": row_start + row_span,
        })

    lanes = _assign_lanes(blocks)
    covered = set()
    for block in blocks:
        for offset in range(block["row_span"]):
            covered.add(min_slot + (block["row_start"] - 2) + offset)

    parts = ['<div class="cm-wg-scroll"><div class="cm-week-grid">']
    parts.append('<div class="cm-wg-head">时间</div>')
    for weekday in range(1, 8):
        parts.append(f'<div class="cm-wg-head">{WEEKDAY_CN[weekday]}</div>')

    for slot in range(min_slot, max_slot):
        hour_slot = (slot // 2) * 2
        quiet = (hour_slot not in covered) and ((hour_slot + 1) not in covered)
        quiet_cls = " cm-wg-quiet" if quiet else ""
        minute = slot * _SLOT_MINUTES
        if minute % 60 == 0:
            parts.append(
                f'<div class="cm-wg-time{quiet_cls}" style="grid-row: span 2">'
                f'{minute // 60:02d}:00</div>'
            )
        # 半点行的第 1 列已被整点时间标签跨行占据，只需补 7 个星期格
        for _ in range(7):
            parts.append(f'<div class="cm-wg-cell{quiet_cls}"></div>')

    for block in blocks:
        row = block["row"]
        kind = row["kind"] if row["kind"] in ("course", "event") else "event"
        name = html.escape(row["name"])
        meta = f"{html.escape(row['start_time'])}–{html.escape(row['end_time'])}"

        detail = [row["name"], f"{row['start_time']}-{row['end_time']}"]
        if row.get("location"):
            detail.append(str(row["location"]))
        if row.get("note"):
            detail.append(str(row["note"]))
        detail.append(_kind_label(kind))
        tooltip = html.escape("｜".join(detail), quote=True)

        size, index = lanes.get(id(block), (1, 0))
        extra = ""
        if size > 1:
            width = 100.0 / size
            extra = (
                f"width:calc({width:.2f}% - 3px);"
                f"margin-left:calc({width * index:.2f}% + 1px);"
            )
        parts.append(
            f'<div class="cm-wg-item {kind}" title="{tooltip}" '
            f'style="grid-column:{block["col"]};'
            f'grid-row:{block["row_start"]} / span {block["row_span"]};{extra}">'
            f'<span class="cm-wg-name">{name}</span>'
            f'<span class="cm-wg-meta">{meta}</span></div>'
        )

    parts.append("</div></div>")
    return "".join(parts)


def _render_week_grid(rows: list[dict]) -> None:
    """渲染周课程表（数据全部来自 SQLite）。"""
    st.markdown("#### 本周课程表")
    st.caption(
        "按真实时间落位（30 分钟一格）：📚 蓝底为课程，📌 橙底为日程。"
        "需要编辑或删除时请切换到「列表」。"
    )
    st.markdown(_build_week_grid_html(rows), unsafe_allow_html=True)


# ============ 页面入口 ============

def schedule_page() -> None:
    """渲染真实的日程管理页。"""
    inject_css()
    st.title("日程管理")
    st.caption(
        "在这里管理每周固定的课程与日程，所有改动真实保存到 SQLite。"
        "数据会同步用于 AI 助手的日程查询与空闲时间计算。"
    )

    _render_add_form()
    st.divider()

    rows = db.fetch_schedule()
    course_count = sum(1 for r in rows if r["kind"] == "course")
    event_count = sum(1 for r in rows if r["kind"] == "event")
    st.subheader(f"全部日程（{len(rows)} 条：课程 {course_count} · 日程 {event_count}）")

    if not rows:
        st.info("还没有课程或日程，点击上方「添加课程 / 日程」创建第一条吧。")
        return

    view = st.radio(
        "查看方式", options=("grid", "list"),
        format_func=lambda v: "📅 课程表" if v == "grid" else "📋 列表",
        horizontal=True, key="sch_view",
    )
    if view == "grid":
        _render_week_grid(rows)
    else:
        _render_list(rows)


def _render_list(rows: list[dict]) -> None:
    """按星期分组的卡片列表，保留编辑与删除入口。"""
    filter_kind = st.radio(
        "筛选", options=("all", "course", "event"),
        format_func=lambda k: {"all": "全部", "course": "仅课程", "event": "仅日程"}[k],
        horizontal=True, key="sch_filter",
    )
    visible = [r for r in rows if filter_kind == "all" or r["kind"] == filter_kind]

    if not visible:
        st.info("该分类下暂无记录，可切换筛选或添加新日程。")
        return

    # 按星期分组展示（db.fetch_schedule 已按 weekday、start_time 排序）
    by_weekday: dict[int, list[dict]] = {}
    for row in visible:
        by_weekday.setdefault(row["weekday"], []).append(row)

    for weekday in sorted(by_weekday):
        st.markdown(f"### {WEEKDAY_CN[weekday]}")
        for row in by_weekday[weekday]:
            _render_schedule_item(row)
