"""日程管理页面：课程与日程的增删改查，数据真实写入 SQLite。

交互约定：
- 所有写操作走 database.db，由数据层校验；页面不拼 SQL、不硬编码假数据。
- 删除两步确认：先点「删除」进入确认态，再点「确认删除」才真正执行。
- 周切换是真实的：week_start=NULL 的课程每周重复，具体周的课程只出现在那一周。
- 筛选（星期 / 名称 / 类型）同时作用于课程表与列表，避免两个视图口径不一致。
- 课程表卡片可点击，跳到列表并展开对应条目的编辑区。
- 窄屏用 CSS 自动切换为按天列表，不压缩七列。
"""

from __future__ import annotations

import html
import math
from datetime import date, datetime, time as dt_time, timedelta

import streamlit as st

from database import db
from pages.ui import WEEKDAY_CN, inject_css, notify_error as _show_error

_KIND_OPTIONS = ("course", "event", "exam")
_KIND_CN = {"course": "课程", "event": "日程", "exam": "考试"}
_KIND_ICON = {"course": "📚", "event": "📌", "exam": "📝"}
_REPEAT_OPTIONS = ("weekly", "once")
_REPEAT_CN = {"weekly": "每周重复", "once": "仅本周"}
_PARITY_OPTIONS = ("all", "odd", "even")
_PARITY_CN = {"all": "每周", "odd": "单周", "even": "双周"}


def _kind_label(value: str) -> str:
    return _KIND_CN.get(value, value)


def _safe_kind(value) -> str:
    """未知类型一律按日程渲染，同时保证 CSS 类名始终有对应规则。"""
    return value if value in _KIND_OPTIONS else "event"


def _parity_caption(row: dict) -> str:
    """列表卡片上的单双周标识；weekly 条目不显示。"""
    parity = row.get("week_parity") or "all"
    return f"　|　{_PARITY_CN[parity]}" if parity != "all" else ""


def _week_monday(offset: int) -> str:
    """相对本周的 offset 周，返回该周星期一的 YYYY-MM-DD。"""
    return db.week_start_of(date.today() + timedelta(weeks=offset))


def _week_label(offset: int) -> str:
    """周导航的可读标签，例如「本周 11-23 ~ 11-29」。"""
    monday = date.fromisoformat(_week_monday(offset))
    sunday = monday + timedelta(days=6)
    name = {0: "本周", -1: "上一周", 1: "下一周"}.get(offset, f"偏移 {offset} 周")
    return f"{name} {monday.month}月{monday.day}日 ~ {sunday.month}月{sunday.day}日"


# ============ 顶部：周导航 + 筛选 ============

def _render_week_nav() -> int:
    """渲染上一周 / 回到本周 / 下一周，返回当前周偏移。"""
    offset = st.session_state.get("sch_week_offset", 0)
    nav_l, nav_m, nav_r, label_col = st.columns([1, 1, 1, 3])
    with nav_l:
        if st.button("← 上一周", key="sch_week_prev", use_container_width=True):
            st.session_state["sch_week_offset"] = offset - 1
            st.rerun()
    with nav_m:
        if st.button("回到本周", key="sch_week_today", use_container_width=True):
            st.session_state["sch_week_offset"] = 0
            st.rerun()
    with nav_r:
        if st.button("下一周 →", key="sch_week_next", use_container_width=True):
            st.session_state["sch_week_offset"] = offset + 1
            st.rerun()
    with label_col:
        st.markdown(
            f'<div class="cm-week-nav-label">{html.escape(_week_label(offset))}</div>',
            unsafe_allow_html=True,
        )
    return offset


def _apply_filters(rows: list[dict], weekday, name_filter: str, kind_filter: str) -> list[dict]:
    """按星期 / 名称 / 类型过滤，课程表与列表共用同一结果。"""
    needle = name_filter.strip().casefold()
    return [
        row for row in rows
        if (weekday in (None, "all") or row["weekday"] == weekday)
        and (not needle or needle in row["name"].casefold())
        and (kind_filter == "all" or row["kind"] == kind_filter)
    ]


def _render_filters() -> tuple[object, str, str]:
    """返回 (星期筛选, 名称关键字, 类型筛选)。"""
    weekday_options: list[object] = ["all", *range(1, 8)]
    filter_col, name_col, kind_col = st.columns([1, 2, 1])
    with filter_col:
        weekday = st.selectbox(
            "星期",
            options=weekday_options,
            format_func=lambda value: "全部" if value == "all" else WEEKDAY_CN[value],
            key="sch_filter_weekday",
        )
    with name_col:
        name_filter = st.text_input("名称关键字", key="sch_filter_name", placeholder="课程 / 日程 / 考试")
    with kind_col:
        kind_filter = st.radio(
            "类型",
            options=("all", *_KIND_OPTIONS),
            format_func=lambda k: "全部" if k == "all" else _kind_label(k),
            horizontal=True,
            key="sch_filter_kind",
        )
    return weekday, name_filter, kind_filter


# ============ 单双周基准 ============

def _render_semester_setting(current_week: str) -> None:
    """设置学期第一周：单周/双周都从这一周开始数。"""
    anchor = db.get_semester_start()
    with st.expander("⚙️ 学期第一周（单双周基准）", expanded=False):
        st.caption(
            "选学期第 1 周里的任意一天，程序自动取那一周的星期一作为基准。"
            "第 1、3、5…周为单周，第 2、4、6…周为双周。"
            "未设置时，单双周条目暂按每周显示。"
        )
        default = date.fromisoformat(anchor) if anchor else date.fromisoformat(current_week)
        chosen = st.date_input(
            "学期第一周", value=default, key="sch_semester_start",
        )
        save_col, clear_col = st.columns(2)
        with save_col:
            if st.button("保存基准", type="primary", key="sch_semester_save"):
                try:
                    db.set_semester_start(chosen.isoformat())
                    st.success(f"学期第一周已设为 {db.get_semester_start()}（周一）")
                    st.rerun()
                except ValueError as exc:
                    _show_error("保存基准", exc)
        with clear_col:
            if anchor and st.button("清除基准", key="sch_semester_clear"):
                db.set_setting(db.SEMESTER_START_KEY, None)
                st.success("已清除学期基准，单双周条目恢复每周显示")
                st.rerun()
        if anchor:
            parity = db.week_parity_of(current_week, anchor)
            weeks = (date.fromisoformat(current_week) - date.fromisoformat(anchor)).days // 7 + 1
            st.caption(
                f"当前基准：{anchor} 起；本周是第 {weeks} 周（{_PARITY_CN[parity]}）"
            )
        else:
            st.caption("当前尚未设置基准。")


# ============ 添加表单 ============

def _render_add_form(current_week: str) -> None:
    with st.expander("➕ 添加课程 / 日程 / 考试", expanded=False):
        with st.form("add_schedule_form", clear_on_submit=True):
            kind = st.selectbox(
                "类型", options=_KIND_OPTIONS, format_func=_kind_label, index=0,
            )
            name = st.text_input("名称 *", placeholder="例如：高等数学 / 英语角")
            weekday = st.selectbox(
                "星期 *", options=list(range(1, 8)),
                format_func=lambda d: WEEKDAY_CN[d], index=date.today().weekday(),
            )
            c1, c2 = st.columns(2)
            with c1:
                start_time = st.time_input("开始时间", value=None)
            with c2:
                end_time = st.time_input("结束时间", value=None)
            location = st.text_input("地点（可选）", placeholder="例如：教三-201")
            note = st.text_input("备注（可选）", placeholder="补充说明")
            repeat = st.selectbox(
                "重复方式", options=_REPEAT_OPTIONS, format_func=lambda v: _REPEAT_CN[v],
                help="每周重复：每周同一时间都出现；仅本周：只出现在当前查看的那一周。",
            )
            parity = st.selectbox(
                "周次", options=_PARITY_OPTIONS, format_func=lambda v: _PARITY_CN[v],
                help="单周/双周以「学期第一周」为基准；该基准可在上方设置。",
            )
            submitted = st.form_submit_button("保存", type="primary")
        if submitted:
            start = start_time.strftime("%H:%M") if start_time else ""
            end = end_time.strftime("%H:%M") if end_time else ""
            try:
                row = db.insert_schedule(
                    name, weekday, start, end, kind,
                    location.strip() or None, note.strip() or None,
                    week_start=current_week if repeat == "once" else None,
                    week_parity=parity,
                )
                scope = _REPEAT_CN[repeat]
                parity_note = f"（{_PARITY_CN[parity]}）" if parity != "all" else ""
                st.success(
                    f"已添加{scope}{parity_note}的{WEEKDAY_CN[weekday]} {start}-{end} "
                    f"{_kind_label(kind)}：{row['name']}"
                )
                st.rerun()
            except ValueError as exc:
                _show_error("添加", exc)


# ============ 单条卡片（列表视图） ============

def _render_schedule_item(row: dict) -> None:
    course_id = row["course_id"]
    kind = _safe_kind(row["kind"])
    with st.container(border=True):
        st.markdown(
            f'<span class="cm-kind-chip {html.escape(kind)}">'
            f'{_KIND_ICON.get(kind, "📌")} {html.escape(_kind_label(kind))}</span>',
            unsafe_allow_html=True,
        )
        st.markdown(f"**{html.escape(row['name'])}**")
        st.caption(
            f"{WEEKDAY_CN[row['weekday']]}　{row['start_time']} - {row['end_time']}"
            + (f"　|　地点：{html.escape(row['location'])}" if row.get("location") else "")
            + (f"　|　{_REPEAT_CN['once']}" if row.get("week_start") else "")
            + _parity_caption(row)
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
                sh, sm = map(int, row["start_time"].split(":"))
                eh, em = map(int, row["end_time"].split(":"))
                e1, e2 = st.columns(2)
                with e1:
                    new_start = st.time_input(
                        "开始时间", value=dt_time(sh, sm), key=f"sch_s_{course_id}"
                    )
                with e2:
                    new_end = st.time_input(
                        "结束时间", value=dt_time(eh, em), key=f"sch_e_{course_id}"
                    )
                new_location = st.text_input(
                    "地点", value=row.get("location") or "", key=f"sch_l_{course_id}"
                )
                new_note = st.text_input(
                    "备注", value=row.get("note") or "", key=f"sch_no_{course_id}"
                )
                repeat = st.selectbox(
                    "重复方式", options=_REPEAT_OPTIONS,
                    format_func=lambda v: _REPEAT_CN[v],
                    index=1 if row.get("week_start") else 0,
                    key=f"sch_repeat_{course_id}",
                )
                current_parity = row.get("week_parity") or "all"
                parity = st.selectbox(
                    "周次", options=_PARITY_OPTIONS,
                    format_func=lambda v: _PARITY_CN[v],
                    index=(_PARITY_OPTIONS.index(current_parity)
                           if current_parity in _PARITY_OPTIONS else 0),
                    key=f"sch_parity_{course_id}",
                )
                save = st.form_submit_button("保存修改", type="primary")
                cancel = st.form_submit_button("取消编辑")
            if cancel:
                st.session_state[f"sch_editing_{course_id}"] = False
                st.rerun()
            if save:
                try:
                    new_week_start = (
                        row.get("week_start") or db.week_start_of()
                    ) if repeat == "once" else None
                    db.update_schedule_by_id(course_id, {
                        "kind": new_kind,
                        "name": new_name,
                        "weekday": new_weekday,
                        "start_time": new_start.strftime("%H:%M"),
                        "end_time": new_end.strftime("%H:%M"),
                        "location": new_location.strip() or None,
                        "note": new_note.strip() or None,
                        "week_start": new_week_start,
                        "week_parity": parity,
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


def _block_tooltip(row: dict) -> str:
    """悬浮详情：名称、时间、地点、备注、类型。全部转义。"""
    detail = [row["name"], f"{row['start_time']}-{row['end_time']}"]
    if row.get("location"):
        detail.append(str(row["location"]))
    if row.get("note"):
        detail.append(str(row["note"]))
    detail.append(_kind_label(row["kind"]))
    parity = row.get("week_parity") or "all"
    if parity != "all":
        detail.append(_PARITY_CN[parity])
    return html.escape("｜".join(detail), quote=True)


def _block_style(block: dict, lanes: dict) -> str:
    """生成卡片定位样式，同格冲突时并排显示。"""
    size, index = lanes.get(id(block), (1, 0))
    style = (
        f'grid-column:{block["col"]};'
        f'grid-row:{block["row_start"]} / span {block["row_span"]}'
    )
    if size > 1:
        width = 100.0 / size
        style += (
            f';width:calc({width:.2f}% - 3px);'
            f'margin-left:calc({width * index:.2f}% + 1px)'
        )
    return style


def _build_week_grid_html(rows: list[dict]) -> str:
    """把真实日程拼成「星期 × 时间」课程表 HTML。

    时间轴保留 30 分钟粒度，整点显示刻度；无课的小时压矮，有课的时段保留
    完整高度。卡片显示名称、时间、地点三行，点击可进入编辑；地点与备注
    另外放 title 悬浮展示。所有数据库文本都 html.escape()。
    """
    if not rows:
        return ""

    starts = [_time_to_minutes(r["start_time"]) for r in rows]
    ends = [_time_to_minutes(r["end_time"]) for r in rows]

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
        kind = _safe_kind(row["kind"])
        name = html.escape(row["name"])
        meta = f"{html.escape(row['start_time'])}–{html.escape(row['end_time'])}"
        location = html.escape(str(row.get("location") or ""))
        location_html = (
            f'<span class="cm-wg-loc">📍 {location}</span>' if location else ""
        )
        parts.append(
            f'<a class="cm-wg-item {kind}" href="?edit={row["course_id"]}" '
            f'title="{_block_tooltip(row)}" style="{_block_style(block, lanes)}">'
            f'<span class="cm-wg-name">{name}</span>'
            f'<span class="cm-wg-meta">{meta}</span>'
            f'{location_html}</a>'
        )

    parts.append("</div></div>")
    return "".join(parts)


def _build_daily_list_html(rows: list[dict]) -> str:
    """窄屏替代视图：按星期分组的每日列表，避免把七列压扁。"""
    if not rows:
        return ""
    by_weekday: dict[int, list[dict]] = {}
    for row in rows:
        by_weekday.setdefault(row["weekday"], []).append(row)

    parts = ['<div class="cm-daily-list">']
    for weekday in sorted(by_weekday):
        parts.append(
            f'<div class="cm-day"><div class="cm-day-title">{WEEKDAY_CN[weekday]}</div>'
        )
        for row in by_weekday[weekday]:
            kind = _safe_kind(row["kind"])
            location = html.escape(str(row.get("location") or ""))
            location_html = f' · 📍 {location}' if location else ""
            parts.append(
                f'<a class="cm-day-item {kind}" href="?edit={row["course_id"]}">'
                f'{_KIND_ICON.get(kind, "📌")} {html.escape(row["name"])}'
                f'<span class="cm-day-meta">'
                f'{html.escape(row["start_time"])}–{html.escape(row["end_time"])}'
                f'{location_html}</span></a>'
            )
        parts.append("</div>")
    parts.append("</div>")
    return "".join(parts)


def _render_week_grid(rows: list[dict], label: str) -> None:
    """渲染周课程表 + 窄屏每日列表（由 CSS 决定显示哪一个）。"""
    st.markdown(f"#### {label}课程表")
    st.caption(
        "30 分钟刻度：📚 蓝底课程 / 📌 橙底日程 / 📝 玫红考试。"
        "点击卡片可跳转编辑；窄屏自动改为按天列表。"
    )
    st.markdown(_build_week_grid_html(rows), unsafe_allow_html=True)
    st.markdown(_build_daily_list_html(rows), unsafe_allow_html=True)


# ============ 页面入口 ============

def schedule_page() -> None:
    """渲染真实的日程管理页。"""
    inject_css()

    # 课程表卡片链接 ?edit=ID：切到列表并展开对应编辑区，随后清理参数避免循环
    if "edit" in st.query_params:
        raw = st.query_params["edit"]
        try:
            course_id = int(raw)
            if db.get_schedule(course_id) is not None:
                st.session_state[f"sch_editing_{course_id}"] = True
                st.session_state["sch_view"] = "list"
        except (ValueError, TypeError):
            pass
        try:
            del st.query_params["edit"]
        except Exception:
            st.query_params.clear()
        st.rerun()

    st.title("日程管理")
    st.caption(
        "在这里管理每周固定或指定周的课程、日程与考试，所有改动真实保存到 SQLite。"
        "数据会同步用于 AI 助手的日程查询与空闲时间计算。"
    )

    offset = _render_week_nav()
    current_week = _week_monday(offset)
    _render_semester_setting(current_week)
    _render_add_form(current_week)
    st.divider()

    all_rows = db.fetch_schedule(week_start=current_week)
    course_count = sum(1 for r in all_rows if r["kind"] == "course")
    event_count = sum(1 for r in all_rows if r["kind"] == "event")
    exam_count = sum(1 for r in all_rows if r["kind"] == "exam")
    st.subheader(
        f"{_week_label(offset)}（{len(all_rows)} 条：课程 {course_count} · "
        f"日程 {event_count} · 考试 {exam_count}）"
    )

    if not all_rows:
        st.info("这一周还没有课程或日程，可点击上方「添加课程 / 日程」创建。")
        return

    weekday, name_filter, kind_filter = _render_filters()
    rows = _apply_filters(all_rows, weekday, name_filter, kind_filter)
    if not rows:
        st.info("筛选结果为空，请调整星期、名称或类型筛选。")
        return

    view = st.radio(
        "查看方式", options=("grid", "list"),
        format_func=lambda v: "📅 课程表" if v == "grid" else "📋 列表",
        horizontal=True, key="sch_view",
    )
    if view == "grid":
        _render_week_grid(rows, _week_label(offset))
    else:
        _render_list(rows)


def _render_list(rows: list[dict]) -> None:
    """按星期分组的卡片列表，保留编辑与删除入口。"""
    # 按星期分组展示（db.fetch_schedule 已按 weekday、start_time 排序）
    by_weekday: dict[int, list[dict]] = {}
    for row in rows:
        by_weekday.setdefault(row["weekday"], []).append(row)

    for weekday in sorted(by_weekday):
        st.markdown(f"### {WEEKDAY_CN[weekday]}")
        for row in by_weekday[weekday]:
            _render_schedule_item(row)
