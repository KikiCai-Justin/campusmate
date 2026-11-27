"""单 Agent 端到端测试：六步流程、工具白名单、写确认、防虚构。

运行：.venv/Scripts/python.exe -m pytest test_agent.py -v
使用临时数据库 + MockLLM 预设响应，不联网、不污染主库。
"""

import pytest

from agent.agent import Agent
from agent.llm import LLMResponse, MockLLM
from agent.tools import (
    TOOL_REGISTRY,
    call_tool,
    compute_free_time,
    list_tool_specs,
    parse_confirmation,
    validate_date,
    validate_priority,
    validate_task_id,
    validate_title,
)
from database import db


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    path = tmp_path / "agent_test.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


def _resp(text="", tool=None, args=None, error=None, kind=""):
    """构造一条 MockLLM 预设响应。"""
    item = {"text": text, "error": error, "error_kind": kind}
    if tool:
        item["tool_calls"] = [{"name": tool, "arguments": args or {}}]
    return item


# ============ 六步流程：多步只读 ============

def test_multi_step_readonly_chain(testdb):
    responses = [
        _resp("先看任务", "get_tasks"),
        _resp("再看课表", "get_calendar"),
        _resp("算空闲", "get_free_time", {"date": "2026-11-28"}),
        _resp("查询完成。"),
    ]
    agent = Agent(llm=MockLLM(responses), db_path=testdb)
    result = agent.run("我今天有时间吗？")
    assert result.status == "done"
    tools = [t["tool"] for t in result.trace if t["phase"] == "call"]
    assert tools == ["get_tasks", "get_calendar", "get_free_time"]
    assert "查询完成" in result.answer


def test_plan_steps_recorded(testdb):
    """第三步制定执行步骤要记入 trace。"""
    responses = [_resp("我会先查任务", "get_tasks"), _resp("查完了")]
    result = Agent(llm=MockLLM(responses), db_path=testdb).run("查任务")
    plans = [t["thought"] for t in result.trace if t["phase"] == "plan"]
    assert any("先查任务" in p for p in plans)


# ============ 写操作确认 ============

def test_write_requires_confirmation(testdb):
    responses = [
        _resp("创建任务", "add_task", {
            "title": "复习高数", "deadline": "2026-12-01T20:00:00", "priority": "high",
        }),
        _resp("任务已创建成功。"),
    ]
    agent = Agent(llm=MockLLM(responses), db_path=testdb)
    before = len(db.fetch_tasks())
    result = agent.run("帮我加个任务")
    assert result.status == "need_confirm"
    assert len(db.fetch_tasks()) == before          # 确认前绝不落库
    assert "复习高数" in result.confirm_text

    resumed = agent.resume("确认")
    assert resumed.status == "done"
    assert len(db.fetch_tasks()) == before + 1
    assert "任务已创建成功" in resumed.answer       # 有真实成功记录，允许报成功


def test_write_cancelled(testdb):
    responses = [
        _resp("", "add_task", {"title": "不要的任务"}),
        _resp("好的，已取消。"),
    ]
    agent = Agent(llm=MockLLM(responses), db_path=testdb)
    before = len(db.fetch_tasks())
    result = agent.run("加个任务")
    resumed = agent.resume("取消")
    assert len(db.fetch_tasks()) == before
    assert resumed.status == "done"


def test_update_task_requires_confirmation(testdb):
    task = db.insert_task("原任务", "2026-12-01T10:00:00", "medium")
    responses = [
        _resp("", "update_task", {"task_id": task["task_id"], "priority": "high"}),
        _resp("已修改优先级。"),
    ]
    agent = Agent(llm=MockLLM(responses), db_path=testdb)
    result = agent.run("把任务改成高优先级")
    assert result.status == "need_confirm"
    assert db.get_task(task["task_id"])["priority"] == "medium"
    agent.resume("确认")
    assert db.get_task(task["task_id"])["priority"] == "high"


def test_parse_confirmation_strict():
    for word in ("确认", "确定", "同意", "是", "yes", "Y", "ok"):
        assert parse_confirmation(word) is True
    for word in ("", "不", "取消", "maybe", "嗯", "确认吧"):
        assert parse_confirmation(word) is False


# ============ 安全：白名单、无代码执行、失败反馈 ============

def test_unknown_tool_rejected(testdb):
    responses = [
        _resp("", "delete_all_tasks", {}),
        _resp("已删除所有任务。"),
    ]
    result = Agent(llm=MockLLM(responses), db_path=testdb).run("删掉任务")
    assert "未完成" in result.answer or "失败" in result.answer
    assert len(db.fetch_tasks()) == 0


def test_eval_tool_rejected(testdb):
    responses = [
        _resp("", "eval", {"code": "__import__('os').system('echo hack')"}),
        _resp("执行成功。"),
    ]
    result = Agent(llm=MockLLM(responses), db_path=testdb).run("执行代码")
    assert "eval" in result.answer
    assert "失败" in result.answer or "未完成" in result.answer


def test_tool_failure_reported_honestly(testdb):
    responses = [
        _resp("", "get_free_time", {"date": "明天"}),
        _resp("查询成功，你有 10 小时空闲。"),
    ]
    result = Agent(llm=MockLLM(responses), db_path=testdb).run("算下明天的空闲时间")
    assert "失败" in result.answer or "未完成" in result.answer
    assert "10 小时" not in result.answer


def test_llm_error_reported(testdb):
    responses = [_resp(error="网络异常", kind="network")]
    result = Agent(llm=MockLLM(responses), db_path=testdb).run("你好")
    assert result.status == "done"
    assert "失败" in result.answer or "网络" in result.answer


# ============ 防虚构 ============

def test_no_fabricated_success(testdb):
    responses = [
        _resp("", "get_tasks", {}),
        _resp("已创建3个任务，ID=99，全部完成。"),
    ]
    result = Agent(llm=MockLLM(responses), db_path=testdb).run("查任务")
    assert "ID=99" not in result.answer
    assert "已创建3个" not in result.answer


def test_no_fabricated_id(testdb):
    task = db.insert_task("真实任务")
    responses = [
        _resp("", "get_tasks", {}),
        _resp(f"任务已创建，ID=888。真实任务是 ID={task['task_id']}。"),
    ]
    result = Agent(llm=MockLLM(responses), db_path=testdb).run("查任务")
    assert "888" not in result.answer


def test_max_steps_limit(testdb):
    """循环上限：每步都调 get_tasks，应在 MAX_STEPS 内停止。"""
    responses = [_resp("", "get_tasks", {}) for _ in range(20)]
    agent = Agent(llm=MockLLM(responses), db_path=testdb, max_steps=3)
    result = agent.run("一直查任务")
    assert result.status == "done"
    assert "最大执行步骤" in result.answer


# ============ 工具层单测 ============

def test_all_six_tools_registered():
    assert set(TOOL_REGISTRY) == {
        "get_tasks", "add_task", "update_task",
        "get_calendar", "get_free_time", "create_study_plan",
    }
    assert len(list_tool_specs()) == 6
    assert all(s["type"] == "function" for s in list_tool_specs())


def test_readonly_flags():
    assert TOOL_REGISTRY["get_tasks"]["readonly"] is True
    assert TOOL_REGISTRY["get_calendar"]["readonly"] is True
    assert TOOL_REGISTRY["get_free_time"]["readonly"] is True
    assert TOOL_REGISTRY["create_study_plan"]["readonly"] is True
    assert TOOL_REGISTRY["add_task"]["readonly"] is False
    assert TOOL_REGISTRY["update_task"]["readonly"] is False


def test_call_tool_validation(testdb):
    assert call_tool("get_tasks", {}, testdb)["ok"] is True
    assert call_tool("get_tasks", {"sql": "DROP"}, testdb)["ok"] is False
    assert call_tool("add_task", {"title": ""}, testdb)["ok"] is False
    assert call_tool("add_task", {"title": "x", "deadline": "明天"}, testdb)["ok"] is False
    assert call_tool("nope", {}, testdb)["ok"] is False


def test_free_time_deducts_courses(testdb):
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO courses (kind, name, weekday, start_time, end_time) "
            "VALUES ('course', '高数', 5, '08:00', '10:00')"
        )
    # 2026-11-27 是星期五
    result = compute_free_time("2026-11-27")
    assert result["free_minutes"] == 24 * 60 - 120
    assert result["busy_items"][0]["name"] == "高数"


def test_service_validators():
    assert validate_title("   ") is not None
    assert validate_title("正常标题") is None
    assert validate_priority("urgent") is not None
    assert validate_task_id(0) is not None
    assert validate_date("2026-02-30") is not None
    assert validate_date("2026-11-28") is None


# ============ 可用时段窗口（G1/G2 修复） ============

def test_time_window_validators():
    from agent.tools import validate_time_window
    assert validate_time_window("19:00", None) is None      # 晚上7点之后 → 19:00-24:00
    assert validate_time_window("19:00", "23:00") is None
    assert validate_time_window(None, None) is None          # 全天
    assert validate_time_window("23:00", "19:00") is not None  # 开始晚于结束
    assert validate_time_window("明天", None) is not None
    assert validate_time_window("19:00", "25:00") is not None


def test_free_time_window_start_only(testdb):
    """'晚上7点之后有空' → 19:00-24:00 共 300 分钟。"""
    result = compute_free_time("2026-11-27", start="19:00")
    assert result["window"] == {"start": "19:00", "end": "24:00"}
    assert result["window_minutes"] == 5 * 60
    assert result["free_minutes"] == 5 * 60
    assert result["free_slots"] == [{"start": "19:00", "end": "24:00", "minutes": 300}]


def test_free_time_window_deducts_only_overlap(testdb):
    """课程在窗口内只扣重叠部分；窗口外的课程不影响。"""
    with db.connect(testdb) as conn:
        conn.execute(
            "INSERT INTO courses (kind, name, weekday, start_time, end_time) VALUES "
            "('course', '白天课', 5, '08:00', '10:00'), "      # 窗口外
            "('course', '晚课', 5, '20:00', '21:30')"          # 窗口内 90 分钟
        )
    result = compute_free_time("2026-11-27", start="19:00", end="24:00")
    assert result["busy_minutes"] == 90
    assert result["free_minutes"] == 300 - 90
    assert result["free_slots"] == [
        {"start": "19:00", "end": "20:00", "minutes": 60},
        {"start": "21:30", "end": "24:00", "minutes": 150},
    ]


def test_study_plan_honors_window(testdb):
    """学习计划按真实窗口生成，阶段落在可用时段内，不出现 8 小时 piano 计划。"""
    r = call_tool("create_study_plan", {
        "goal": "英语作业 + 高数考试复习", "deadline": "2026-11-28",
        "date": "2026-11-27", "start": "19:00",
    }, testdb)
    assert r["ok"] is True
    data = r["data"]
    assert data["window"] == {"start": "19:00", "end": "24:00"}
    assert data["free_minutes"] == 300
    assert sum(p["duration_hours"] for p in data["plan"]) <= 5
    assert all(p["suggested_start"] and p["suggested_end"] for p in data["plan"])
    assert "19:00" in r["message"]


def test_study_plan_invalid_window(testdb):
    r = call_tool("create_study_plan", {
        "goal": "复习", "date": "2026-11-27", "start": "23:00", "end": "19:00",
    }, testdb)
    assert r["ok"] is False
    assert "结束时间" in r["error"]


def test_tool_specs_carry_date_reference():
    specs = list_tool_specs()
    assert any("日期参考" in s["function"]["description"] for s in specs)
    gft = next(s for s in specs if s["function"]["name"] == "get_free_time")
    assert set(gft["function"]["parameters"]["properties"]) >= {"date", "start", "end"}


def test_scenario_two_tasks_and_window_plan(testdb):
    """完整场景：周五英语作业 + 周六高数考试，晚上7点后复习计划。"""
    responses = [
        _resp("", "add_task", {"title": "英语作业", "deadline": "2026-11-27T23:59:00", "priority": "high"}),
        _resp("", "add_task", {"title": "高数考试", "deadline": "2026-11-28T09:00:00", "priority": "high"}),
        _resp("", "get_free_time", {"date": "2026-11-27", "start": "19:00"}),
        _resp("", "create_study_plan", {
            "goal": "英语作业 + 高数考试复习", "date": "2026-11-27", "start": "19:00",
        }),
        _resp("已记录两项任务，并按你晚上7点后的空闲时间生成了复习计划。"),
    ]
    a = Agent(llm=MockLLM(responses), db_path=testdb)
    r = a.run("周五交英语作业，周六高数考试，晚上7点后有空，安排复习计划")
    assert r.status == "need_confirm"
    r = a.resume("确认")
    assert r.status == "need_confirm"
    r = a.resume("确认")
    assert r.status == "done"
    titles = {row["title"] for row in db.fetch_tasks()}
    assert "英语作业" in titles and "高数考试" in titles
    plan = next(t for t in r.trace if t.get("tool") == "create_study_plan")["result"]["data"]
    assert plan["window"]["start"] == "19:00"
    assert "19:00" in plan["plan"][0]["suggested_start"]


# ============ 真实性：跨周课程隔离 ============

def test_free_time_ignores_other_weeks_courses(testdb):
    """算今天的空闲时，不能把「仅下周」课程扣成忙碌。"""
    from datetime import date, timedelta

    today = date.today()
    next_monday = db.week_start_of(today + timedelta(days=7))
    db.insert_schedule("本周课", today.isoweekday(), "08:00", "09:00")
    db.insert_schedule(
        "下周专属课", today.isoweekday(), "10:00", "11:00", week_start=next_monday
    )
    result = compute_free_time(today.isoformat())
    names = [item["name"] for item in result["busy_items"]]
    assert "本周课" in names
    assert "下周专属课" not in names
    assert result["busy_minutes"] == 60


def test_get_calendar_defaults_to_current_week(testdb):
    """get_calendar 默认只返回本周有效课程，传 date 可查指定周。"""
    from datetime import date, timedelta

    today = date.today()
    next_monday = db.week_start_of(today + timedelta(days=7))
    db.insert_schedule("本周课", today.isoweekday(), "08:00", "09:00")
    db.insert_schedule(
        "下周专属课", today.isoweekday(), "10:00", "11:00", week_start=next_monday
    )

    this_week = call_tool("get_calendar", {})
    assert this_week["ok"]
    assert {r["name"] for r in this_week["data"]} == {"本周课"}

    other_week = call_tool("get_calendar", {"date": next_monday})
    assert other_week["ok"]
    assert "下周专属课" in {r["name"] for r in other_week["data"]}


def test_get_calendar_rejects_bad_date(testdb):
    result = call_tool("get_calendar", {"date": "不是日期"})
    assert not result["ok"]
    assert "日期" in result["error"]
