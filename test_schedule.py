"""日程管理模块自动化测试（SQLite 真实落库 + AppTest 页面渲染）。

运行：.venv/Scripts/python.exe -m pytest test_schedule.py -v
所有测试使用临时数据库，不触碰 campusmate.db。
"""

import pytest

from database import db


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    """每个测试独立一个临时库，并让 db 模块指向它。"""
    path = tmp_path / "test_schedule.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


# ---------- 数据层：增 ----------

def test_insert_schedule_persists_all_fields(testdb):
    row = db.insert_schedule("高等数学", 1, "08:00", "09:40", "course", "教三-201", "周一上午")
    assert row["course_id"] > 0
    assert row["kind"] == "course"
    assert row["name"] == "高等数学"
    assert row["weekday"] == 1
    assert row["start_time"] == "08:00"
    assert row["end_time"] == "09:40"
    assert row["location"] == "教三-201"
    assert row["note"] == "周一上午"
    assert db.get_schedule(row["course_id"]) == row


def test_insert_schedule_defaults(testdb):
    row = db.insert_schedule("英语角", 5, "19:00", "20:00", "event")
    assert row["kind"] == "event"
    assert row["location"] is None
    assert row["note"] is None


def test_insert_rejects_invalid_input(testdb):
    bad_cases = [
        (dict(name="", weekday=1, start_time="08:00", end_time="09:00"), "名称不能为空"),
        (dict(name="x", weekday=0, start_time="08:00", end_time="09:00"), "星期"),
        (dict(name="x", weekday=8, start_time="08:00", end_time="09:00"), "星期"),
        (dict(name="x", weekday=1, start_time="25:00", end_time="09:00"), "开始时间"),
        (dict(name="x", weekday=1, start_time="08:00", end_time="09:00", kind="bad"), "类型"),
    ]
    for kwargs, expect in bad_cases:
        with pytest.raises(ValueError, match=expect):
            db.insert_schedule(**kwargs)


def test_insert_rejects_end_before_start(testdb):
    with pytest.raises(ValueError, match="结束时间必须晚于开始时间"):
        db.insert_schedule("无效课程", 1, "10:00", "09:00")
    with pytest.raises(ValueError, match="结束时间必须晚于开始时间"):
        db.insert_schedule("零时长", 1, "10:00", "10:00")


def test_insert_rejects_cross_midnight(testdb):
    """第一版不支持跨午夜，如实拒绝，不静默生成错误数据。"""
    with pytest.raises(ValueError, match="暂不支持跨午夜"):
        db.insert_schedule("夜课", 6, "23:00", "01:00")


# ---------- 数据层：查 ----------

def test_fetch_schedule_filters(testdb):
    db.insert_schedule("高数", 1, "08:00", "09:00", "course")
    db.insert_schedule("英语", 1, "10:00", "11:00", "course")
    db.insert_schedule("社团", 3, "19:00", "20:00", "event")
    assert len(db.fetch_schedule()) == 3
    assert len(db.fetch_schedule(weekday=1)) == 2
    assert len(db.fetch_schedule(kind="event")) == 1
    assert len(db.fetch_schedule(weekday=1, kind="course")) == 2


def test_get_schedule_missing_returns_none(testdb):
    assert db.get_schedule(999) is None


# ---------- 数据层：改 ----------

def test_update_schedule_fields(testdb):
    row = db.insert_schedule("高数", 1, "08:00", "09:00", "course", "教三-201")
    updated = db.update_schedule_by_id(row["course_id"], {
        "name": "高等数学", "end_time": "09:40", "location": "教三-301",
    })
    assert updated["name"] == "高等数学"
    assert updated["end_time"] == "09:40"
    assert updated["location"] == "教三-301"
    assert updated["weekday"] == 1  # 未改字段保持不变


def test_update_rejects_unknown_field_and_bad_value(testdb):
    row = db.insert_schedule("高数", 1, "08:00", "09:00")
    with pytest.raises(ValueError, match="不允许更新字段"):
        db.update_schedule_by_id(row["course_id"], {"course_id": 999})
    with pytest.raises(ValueError, match="星期"):
        db.update_schedule_by_id(row["course_id"], {"weekday": 9})


def test_update_missing_returns_none(testdb):
    assert db.update_schedule_by_id(999, {"name": "x"}) is None


def test_update_partial_failure_rolls_back(testdb):
    """部分字段非法时整体回滚，原数据不变。"""
    row = db.insert_schedule("高数", 1, "08:00", "09:00", "course", "教三-201")
    with pytest.raises(ValueError):
        db.update_schedule_by_id(row["course_id"], {"name": "新名字", "end_time": "01:00"})
    assert db.get_schedule(row["course_id"])["name"] == "高数"


# ---------- 数据层：删 ----------

def test_delete_schedule(testdb):
    row = db.insert_schedule("高数", 1, "08:00", "09:00")
    assert db.delete_schedule(row["course_id"]) is True
    assert db.get_schedule(row["course_id"]) is None
    assert db.fetch_schedule() == []


def test_delete_missing_returns_false(testdb):
    assert db.delete_schedule(999) is False


# ---------- 与 AI 工具联动：真实数据被 get_calendar / get_free_time 读取 ----------

def test_schedule_data_feeds_agent_tools(testdb):
    """新增课程后，Agent 的 get_calendar 与 get_free_time 应读到真实数据。"""
    from agent.tools import call_tool

    db.insert_schedule("高数课", 1, "08:00", "10:00", "course")
    cal = call_tool("get_calendar", {})
    assert cal["ok"] is True
    assert any(item["name"] == "高数课" for item in cal["data"])

    free = call_tool("get_free_time", {"date": "2026-11-30", "start": "09:00", "end": "12:00"})
    assert free["ok"] is True
    # 2026-11-30 是星期一，课程 08:00-10:00 与窗口 09:00-12:00 重叠 60 分钟
    assert free["data"]["busy_minutes"] == 60
    assert free["data"]["free_minutes"] == 120


# ---------- 页面渲染（AppTest） ----------

def _app_source() -> str:
    return (
        "import streamlit as st\n"
        "from pages.schedule import schedule_page\n"
        "schedule_page()\n"
    )


def test_schedule_page_empty_state(testdb):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.title[0].value == "日程管理"
    assert any("还没有课程或日程" in i.value for i in at.info)


def test_schedule_page_with_real_data(testdb):
    from streamlit.testing.v1 import AppTest
    db.insert_schedule("高等数学", 1, "08:00", "09:40", "course", "教三-201")
    db.insert_schedule("英语角", 5, "19:00", "20:00", "event")
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    all_text = "\n".join(
        str(getattr(e, "value", ""))
        for attr in ("title", "markdown", "caption", "subheader", "info")
        for e in getattr(at, attr, [])
    )
    assert "高等数学" in all_text
    assert "英语角" in all_text
    assert "星期一" in all_text
    assert "星期五" in all_text


def test_schedule_page_delete_two_step(testdb):
    """UI 层：点删除只进入确认态，确认后才真正删除。"""
    from streamlit.testing.v1 import AppTest
    row = db.insert_schedule("高等数学", 1, "08:00", "09:40")
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    # 默认展示课程表，编辑/删除入口在「列表」视图
    at.get_by_key("sch_view").set_value("list")
    at = at.run()
    labels = [b.label for b in at.button]
    assert any("🗑️ 删除" in (l or "") for l in labels)
    assert not any("确认删除" in (l or "") for l in labels)

    at.get_by_key(f"sch_del_{row['course_id']}").set_value(True)
    at = at.run()
    assert any("确认删除" in (b.label or "") for b in at.button)
    assert db.get_schedule(row["course_id"]) is not None  # 仍未删

    at.get_by_key(f"sch_cancel_del_{row['course_id']}").set_value(True)
    at = at.run()
    assert db.get_schedule(row["course_id"]) is not None  # 取消不删

    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    at.get_by_key("sch_view").set_value("list")
    at = at.run()
    at.get_by_key(f"sch_del_{row['course_id']}").set_value(True)
    at = at.run()
    at.get_by_key(f"sch_confirm_del_{row['course_id']}").set_value(True)
    at = at.run()
    assert db.get_schedule(row["course_id"]) is None  # 确认后删除


# ---------- 周课程表呈现 ----------

def test_week_grid_places_course_by_weekday_and_time(testdb):
    """课程块按真实星期与起止时间落位，并跨满所需格数。"""
    from pages.schedule import _build_week_grid_html

    row = db.insert_schedule("高等数学", 1, "08:00", "09:40", "course", "教三-201")
    h = _build_week_grid_html([row])
    # 星期一 → 第 2 列；08:00 是第 2 行；100 分钟向上取整为 4 格（30 分钟/格）
    assert 'grid-column:2;grid-row:2 / span 4' in h
    assert "高等数学" in h
    assert "08:00–09:40" in h
    assert "教三-201" in h


def test_week_grid_event_on_friday_evening(testdb):
    """晚间日程会把时间轴扩展到真实结束时刻，且落在星期五列。"""
    from pages.schedule import _build_week_grid_html

    row = db.insert_schedule("英语角", 5, "19:00", "20:00", "event")
    h = _build_week_grid_html([row])
    assert 'grid-column:6;' in h          # 星期五 → 第 6 列
    assert 'class="cm-wg-item event"' in h
    assert "英语角" in h


def test_week_grid_escapes_database_text(testdb):
    """数据库里的文本拼进 HTML 前必须转义，防止注入。"""
    from pages.schedule import _build_week_grid_html

    row = db.insert_schedule("<script>alert(1)</script>", 3, "10:00", "11:00")
    h = _build_week_grid_html([row])
    assert "<script>" not in h
    assert "&lt;script&gt;" in h


def test_week_grid_empty_rows_returns_empty_html():
    from pages.schedule import _build_week_grid_html
    assert _build_week_grid_html([]) == ""


def test_schedule_page_defaults_to_grid_view(testdb):
    """页面默认呈现课程表，且切换后可回到列表视图。"""
    from streamlit.testing.v1 import AppTest

    db.insert_schedule("高等数学", 1, "08:00", "09:40", "course")
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.get_by_key("sch_view").value == "grid"
    assert any("本周" in m.value and "课程表" in m.value for m in at.markdown)
    assert any("高等数学" in m.value for m in at.markdown)

    at.get_by_key("sch_view").set_value("list")
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("✏️ 编辑" in (b.label or "") for b in at.button)


# ---------- 课程表可读性修复（阶段 1） ----------

def test_week_grid_conflicting_blocks_are_side_by_side(testdb):
    """实测场景：08:00-09:40 与 09:55-12:30 共用 09:30 格，必须并排而非遮挡。"""
    import re
    from pages.schedule import _build_week_grid_html

    db.insert_schedule("程序设计", 3, "08:00", "09:40")
    db.insert_schedule("微积分A1", 3, "09:55", "12:30")
    h = _build_week_grid_html(db.fetch_schedule())
    cells = {}
    for col, row, span, extra in re.findall(
        r'style="grid-column:(\d+);grid-row:(\d+) / span (\d+);([^"]*)"', h
    ):
        for r in range(int(row), int(row) + int(span)):
            cells.setdefault((int(col), r), []).append(extra)
    shared = [v for v in cells.values() if len(v) > 1]
    assert shared, "预期这两门课在 30 分钟粒度下共格"
    for group in shared:
        assert all("width:calc(" in s and "margin-left:calc(" in s for s in group)
        offsets = {s.split("margin-left:calc(")[1] for s in group}
        assert len(offsets) == len(group), "同格块必须有不同横向偏移"


def test_week_grid_quiet_hours_are_collapsed(testdb):
    """整小时无课的行应压矮，避免 12:30-18:30 出现大片空白。"""
    from pages.schedule import _build_week_grid_html

    db.insert_schedule("早八", 1, "08:00", "09:00")
    h = _build_week_grid_html(db.fetch_schedule())
    assert "cm-wg-quiet" in h


def test_week_grid_tooltip_contains_location_and_note(testdb):
    """完整详情放悬浮提示，块内只留名称与时间，避免文字拥挤。"""
    from pages.schedule import _build_week_grid_html

    db.insert_schedule(
        "测试课", 2, "10:00", "11:00",
        kind="course", location="教三-201", note="带教材",
    )
    h = _build_week_grid_html(db.fetch_schedule())
    assert "教三-201" in h
    assert "带教材" in h
    assert "课程" in h                      # tooltip 里的类型
    assert "10:00–11:00" in h              # 块内的真实时间


def test_week_grid_tooltip_escapes_html(testdb):
    """悬浮属性也必须转义，防止名称/地点注入 HTML。"""
    from pages.schedule import _build_week_grid_html

    db.insert_schedule(
        "<script>x</script>", 2, "10:00", "11:00", location='"><b>bad</b>'
    )
    h = _build_week_grid_html(db.fetch_schedule())
    assert "<script>" not in h
    assert "<b>bad</b>" not in h
    assert "&lt;script&gt;" in h


def test_week_grid_has_scroll_wrapper(testdb):
    """窄屏通过横向滚动容纳 7 列，不把列压到文字溢出。"""
    from pages.schedule import _build_week_grid_html

    db.insert_schedule("早八", 1, "08:00", "09:00")
    h = _build_week_grid_html(db.fetch_schedule())
    assert h.startswith('<div class="cm-wg-scroll"><div class="cm-week-grid">')
    assert h.endswith("</div></div>")


# ---------- 真实周切换 ----------

def test_week_start_of_returns_monday():
    """周起点按周一计算，与 weekday=1 一致。"""
    from datetime import date
    assert db.week_start_of(date(2026, 11, 27)) == "2026-11-23"  # 星期五
    assert db.week_start_of("2026-11-30") == "2026-11-30"        # 星期一


def test_init_db_migrates_legacy_courses_table(tmp_path, monkeypatch):
    """旧库 courses 表没有 week_start 时，init_db 必须幂等补列且不丢数据。

    回归：曾把新索引写进 schema.sql，旧库在补列前执行脚本导致
    'no such column: week_start'，整个应用无法启动。
    """
    import sqlite3

    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE courses (course_id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "kind TEXT NOT NULL DEFAULT 'course', name TEXT NOT NULL, "
            "weekday INTEGER NOT NULL, start_time TEXT NOT NULL, end_time TEXT NOT NULL, "
            "location TEXT, note TEXT)"
        )
        conn.execute("INSERT INTO courses (name, weekday, start_time, end_time) "
                     "VALUES ('旧课程', 1, '08:00', '09:00')")

    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    with sqlite3.connect(path) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(courses)")}
    assert "week_start" in cols
    rows = db.fetch_schedule()
    assert len(rows) == 1 and rows[0]["name"] == "旧课程" and rows[0]["week_start"] is None
    db.init_db(path)  # 幂等
    assert len(db.fetch_schedule()) == 1


def test_fetch_schedule_filters_by_real_week(testdb):
    """指定周 = 每周重复 + 该周专属；其他周专属不出现。"""
    from datetime import date, timedelta
    this_monday = db.week_start_of(date(2026, 11, 27))
    next_monday = db.week_start_of(date(2026, 11, 27) + timedelta(days=7))
    db.insert_schedule("每周高数", 1, "08:00", "09:00")
    db.insert_schedule("本周讲座", 2, "10:00", "11:00", week_start=this_monday)
    db.insert_schedule("下周考试", 3, "12:00", "13:00", week_start=next_monday)

    this_week = db.fetch_schedule(week_start=this_monday)
    names = [r["name"] for r in this_week]
    assert "每周高数" in names and "本周讲座" in names
    assert "下周考试" not in names
    assert len(db.fetch_schedule()) == 3  # 不传周时保持旧行为


def test_insert_schedule_validates_week_start(testdb):
    """week_start 必须是周一的 YYYY-MM-DD，否则如实拒绝。"""
    with pytest.raises(ValueError, match="星期一"):
        db.insert_schedule("坏日期", 1, "08:00", "09:00", week_start="2026-11-27")
    with pytest.raises(ValueError, match="所属周格式"):
        db.insert_schedule("坏格式", 1, "08:00", "09:00", week_start="2026/11/23")


def test_page_week_navigation_changes_visible_week(testdb):
    """点上一周后周标签跟着变，且专属课程随之切换。"""
    from datetime import date, timedelta
    from streamlit.testing.v1 import AppTest

    last_monday = db.week_start_of(date.today() - timedelta(days=7))
    db.insert_schedule("上周专属", 1, "08:00", "09:00", week_start=last_monday)
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert "上周专属" not in "\n".join(m.value for m in at.markdown)

    at.get_by_key("sch_week_prev").set_value(True)
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    all_text = "\n".join(
        str(getattr(e, "value", ""))
        for attr in ("title", "markdown", "caption", "subheader", "info")
        for e in getattr(at, attr, [])
    )
    assert "上一周" in all_text
    assert "上周专属" in all_text

    at.get_by_key("sch_week_today").set_value(True)
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.session_state["sch_week_offset"] == 0


def test_page_filters_by_weekday_and_name(testdb):
    """星期与名称筛选同时生效，课程表与列表共用结果。"""
    from streamlit.testing.v1 import AppTest

    db.insert_schedule("高等数学", 1, "08:00", "09:00")
    db.insert_schedule("英语听力", 3, "10:00", "11:00")
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]

    at.get_by_key("sch_filter_weekday").set_value(1)
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    grid = "\n".join(m.value for m in at.markdown)
    assert "高等数学" in grid and "英语听力" not in grid

    at.get_by_key("sch_filter_name").set_value("不存在")
    at = at.run()
    assert any("筛选结果为空" in i.value for i in at.info)


# ---------- 课程表卡片可读性 ----------

def test_week_grid_card_shows_name_time_location_and_edit_link(testdb):
    """卡片显示名称、时间、地点，且点击可跳到编辑。"""
    from pages.schedule import _build_week_grid_html

    row = db.insert_schedule("高等数学", 1, "08:00", "09:40", "course", "教三-201")
    h = _build_week_grid_html([row])
    assert f'href="?edit={row["course_id"]}"' in h
    assert 'class="cm-wg-item course"' in h
    assert "高等数学" in h
    assert "08:00–09:40" in h
    assert "教三-201" in h


def test_course_and_event_keep_distinct_colors(testdb):
    """课程蓝、日程橙：课程表、每日列表、列表 chip 三处规则一致。"""
    from pages.schedule import _build_daily_list_html, _build_week_grid_html

    course = db.insert_schedule("高数", 1, "08:00", "09:00", "course")
    event = db.insert_schedule("英语角", 5, "19:00", "20:00", "event")
    grid = _build_week_grid_html([course, event])
    daily = _build_daily_list_html([course, event])
    for markup in (grid, daily):
        assert f'class="cm-wg-item course"' in markup or 'class="cm-day-item course"' in markup
        assert 'class="cm-wg-item event"' in markup or 'class="cm-day-item event"' in markup


def test_daily_list_is_narrow_screen_fallback(testdb):
    """窄屏每日列表按星期分组，不与七列同时使用。"""
    from pages.schedule import _build_daily_list_html

    db.insert_schedule("高数", 1, "08:00", "09:00", "course", "教三-201")
    db.insert_schedule("英语角", 5, "19:00", "20:00", "event")
    h = _build_daily_list_html(db.fetch_schedule())
    assert h.startswith('<div class="cm-daily-list">')
    assert "星期一" in h and "星期五" in h
    assert "教三-201" in h
    assert 'href="?edit=' in h


def test_click_card_opens_edit_form(testdb):
    """卡片 ?edit=ID 链接会切到列表并展开对应编辑表单。"""
    from streamlit.testing.v1 import AppTest

    row = db.insert_schedule("高等数学", 1, "08:00", "09:40")
    at = AppTest.from_string(_app_source(), default_timeout=20).run()
    at.query_params["edit"] = str(row["course_id"])
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.get_by_key("sch_view").value == "list"
    assert at.session_state[f"sch_editing_{row['course_id']}"] is True
