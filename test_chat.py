"""AI 对话模块自动化测试：普通对话、任务信息提取、错误处理、历史持久化。

运行：.venv/Scripts/python.exe -m pytest test_chat.py -v
使用临时数据库与 MockLLM，不联网、不消耗 Token、不触碰主库。
"""

import pytest

from agent.extract import (
    EXTRACT_TASK_TOOL,
    SYSTEM_PROMPT,
    draft_to_json,
    json_to_draft,
    normalize_task_draft,
    parse_tool_arguments,
)
from agent.llm import LLMResponse, MockLLM, OpenAICompatibleLLM, build_llm
from database import db


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    path = tmp_path / "chat_test.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


# ============ 普通对话 ============

def test_mock_normal_chat():
    llm = MockLLM()
    r = llm.chat(SYSTEM_PROMPT, [{"role": "user", "content": "图书馆几点关门？"}])
    assert r.ok
    assert "图书馆" in r.text
    assert not r.has_tool_call


def test_scripted_response():
    llm = MockLLM(["这是预设回答"])
    r = llm.chat("", [{"role": "user", "content": "hi"}])
    assert r.text == "这是预设回答"


# ============ 任务信息提取 ============

def test_mock_extracts_task():
    llm = MockLLM()
    r = llm.chat(
        SYSTEM_PROMPT,
        [{"role": "user", "content": "提醒我周五晚上复习高数"}],
        tools=[EXTRACT_TASK_TOOL],
    )
    assert r.ok and r.has_tool_call
    call = r.tool_calls[0]
    assert call["name"] == "extract_task_info"
    result = normalize_task_draft(call["arguments"])
    assert result["ok"]
    assert "复习高数" in result["draft"]["title"]


def test_normalize_task_draft_full():
    result = normalize_task_draft({
        "title": "复习高数",
        "description": "第三章习题",
        "deadline": "2026-12-01T20:00:00",
        "priority": "high",
    })
    assert result["ok"]
    draft = result["draft"]
    assert draft == {
        "title": "复习高数", "description": "第三章习题",
        "deadline": "2026-12-01T20:00:00", "priority": "high",
    }


def test_normalize_defaults():
    draft = normalize_task_draft({"title": "任务", "deadline": "", "priority": "bad"})["draft"]
    assert draft["deadline"] is None
    assert draft["priority"] == "medium"


def test_normalize_rejects_bad_input():
    assert not normalize_task_draft({"title": "  "})["ok"]
    assert not normalize_task_draft({"title": "x", "deadline": "明天下午"})["ok"]
    assert not normalize_task_draft({"title": "x" * 101})["ok"]


def test_tool_schema_is_valid():
    fn = EXTRACT_TASK_TOOL["function"]
    assert fn["name"] == "extract_task_info"
    assert set(fn["parameters"]["required"]) == {"title", "description", "deadline", "priority"}


# ============ 无效返回处理 ============

def test_parse_invalid_arguments():
    assert parse_tool_arguments("not json") == {}
    assert parse_tool_arguments("[1,2]") == {}
    assert parse_tool_arguments(None) == {}
    assert parse_tool_arguments({"title": "x"}) == {"title": "x"}


def test_scripted_error_response():
    llm = MockLLM([LLMResponse(error="网络异常", error_kind="network")])
    r = llm.chat("", [{"role": "user", "content": "hi"}])
    assert not r.ok and r.error_kind == "network"
    assert "网络" in r.error


def test_missing_api_key_returns_config_error(monkeypatch):
    monkeypatch.delenv("CAMPUSMATE_API_KEY", raising=False)
    c = OpenAICompatibleLLM(api_key="", base_url="https://example.invalid")
    r = c.chat("", [{"role": "user", "content": "hi"}])
    assert not r.ok and r.error_kind == "config"
    assert "API Key" in r.error
    assert "sk-" not in r.error   # 绝不泄露 Key


def test_build_llm_defaults_to_mock(monkeypatch):
    monkeypatch.delenv("CAMPUSMATE_LLM", raising=False)
    assert isinstance(build_llm(), MockLLM)


# ============ 对话历史持久化 ============

def test_chat_history_crud(testdb):
    m1 = db.insert_chat_message("user", "第一条", intent="chat")
    m2 = db.insert_chat_message(
        "assistant", draft_to_json({"title": "复习", "priority": "medium"}),
        kind="task_draft", intent="extract_task_info",
    )
    rows = db.fetch_chat_messages()
    assert [r["id"] for r in rows] == [m1["id"], m2["id"]]
    assert rows[1]["kind"] == "task_draft"
    assert json_to_draft(rows[1]["content"])["title"] == "复习"
    assert db.clear_chat_messages() == 2
    assert db.fetch_chat_messages() == []


def test_history_limit(testdb):
    for i in range(5):
        db.insert_chat_message("user", f"消息{i}")
    assert len(db.fetch_chat_messages(limit=2)) == 2
    assert db.fetch_chat_messages(limit=2)[-1]["content"] == "消息4"


def test_json_to_draft_invalid():
    assert json_to_draft("not json") is None


# ---------- 多轮对话上下文（阶段 1） ----------

def test_history_for_llm_keeps_duplicate_text(testdb):
    """用户重复发送相同文案时，历史消息不能被误删。"""
    from pages.chat import _history_for_llm

    db.insert_chat_message("user", "同样的消息")
    db.insert_chat_message("assistant", "回复一")
    db.insert_chat_message("user", "同样的消息")
    history = _history_for_llm()
    assert len(history) == 3
    assert [h["content"] for h in history].count("同样的消息") == 2


def test_history_for_llm_converts_task_draft(testdb):
    """task_draft 在库里是 JSON，回传模型前必须转成可读中文。"""
    from pages.chat import _history_for_llm

    db.insert_chat_message(
        "assistant",
        draft_to_json({"title": "复习高数", "priority": "high", "deadline": ""}),
        kind="task_draft", intent="extract_task_info",
    )
    history = _history_for_llm()
    assert len(history) == 1
    assert "任务草稿" in history[0]["content"]
    assert "复习高数" in history[0]["content"]
    assert "{" not in history[0]["content"]


def test_chat_page_repeated_input_keeps_history(testdb):
    """端到端：连续两次相同输入，数据库应保留 2 条用户 + 2 条助手消息。"""
    from streamlit.testing.v1 import AppTest

    src = (
        "import streamlit as st\n"
        "from pages.chat import chat_page\n"
        "chat_page()\n"
    )
    for _ in range(2):
        at = AppTest.from_string(src, default_timeout=20).run()
        at.chat_input[0].set_value("同样的消息").run()
    rows = db.fetch_chat_messages()
    assert sum(1 for r in rows if r["role"] == "user") == 2
    assert sum(1 for r in rows if r["role"] == "assistant") == 2


# ---------- 网页 AI 助手接入 Agent 六工具 ----------

def _chat_app_source() -> str:
    return (
        "import streamlit as st\n"
        "from pages.chat import chat_page\n"
        "chat_page()\n"
    )


def test_chat_page_default_agent_mode_calls_tools(testdb):
    """默认工具助手模式：真实走 Agent 六工具，对话落库。"""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string(_chat_app_source(), default_timeout=30).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.get_by_key("chat_mode").value == "agent"

    at.chat_input[0].set_value("看看我有什么任务").run()
    assert not at.exception, [str(e.value) for e in at.exception]
    rows = db.fetch_chat_messages()
    assert [r["role"] for r in rows] == ["user", "assistant"]
    agent = at.session_state["agent_instance"]
    tools = [t.get("tool") for t in agent._trace if t.get("tool")]
    assert "get_tasks" in tools
    assert "get_calendar" in tools


def test_chat_page_agent_write_requires_confirmation(testdb):
    """写操作先暂停确认，回复「确认」后才真实写入 tasks 表。"""
    from streamlit.testing.v1 import AppTest
    from agent.agent import Agent

    llm = MockLLM([
        LLMResponse(
            text="我来创建这个任务。",
            tool_calls=[{"name": "add_task", "arguments": {"title": "确认测试任务"}}],
        ),
        LLMResponse(text="任务已按你的要求创建，数据已真实写入本地数据库。"),
    ])
    at = AppTest.from_string(_chat_app_source(), default_timeout=30)
    at.session_state["agent_instance"] = Agent(llm=llm)
    at.run()

    at.chat_input[0].set_value("帮我创建任务：确认测试任务").run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert db.fetch_tasks() == []                       # 尚未确认，不写库
    assert "确认" in at.session_state["agent_pending"]

    at.chat_input[0].set_value("确认").run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert [r["title"] for r in db.fetch_tasks()] == ["确认测试任务"]
    assert at.session_state.get("agent_pending") is None


def test_chat_page_draft_mode_still_available(testdb):
    """原任务草稿模式仍可切换，且只保存草稿不写任务表。"""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_string(_chat_app_source(), default_timeout=20).run()
    at.get_by_key("chat_mode").set_value("draft")
    at = at.run()
    assert at.get_by_key("chat_mode").value == "draft"
    at.chat_input[0].set_value("提醒我周五复习高数").run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any(r["kind"] == "task_draft" for r in db.fetch_chat_messages())
    assert db.fetch_tasks() == []
