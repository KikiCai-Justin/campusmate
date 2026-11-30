"""AI 助手聊天页：两种模式。

1. 工具助手（默认）：复用单 Agent 六工具流程，可查询任务/课表、计算空闲、
   生成学习计划；创建或修改任务必须经用户回复「确认」后才写库。
2. 任务草稿：原来的任务信息提取，只识别不写业务库。

安全边界：
- 所有工具调用都走 agent.tools.call_tool() 白名单，模型不能执行任意代码。
- 写操作由 Agent 暂停征求确认，页面只保存对话记录，不绕过确认。
- API Key 只通过 llm.py 从环境变量 / .env / Streamlit secrets 读取。
"""

from __future__ import annotations

import html

import streamlit as st

from agent.agent import Agent
from agent.extract import (
    EXTRACT_TASK_TOOL,
    SYSTEM_PROMPT,
    draft_to_json,
    json_to_draft,
    normalize_task_draft,
)
from agent.llm import (
    PROVIDERS,
    build_llm,
    describe_config,
    test_connection,
)
from database import db
from pages.ui import PRIORITY_CN, inject_css, notify_error, notify_success
from services.datetime_cn import cn_datetime

PRIORITY_LABEL = {v: k for k, v in PRIORITY_CN.items()}   # high -> 高

MODE_LABELS = {
    "agent": "🛠️ 工具助手（可查任务/课表/生成计划）",
    "draft": "📝 任务草稿（只识别，不写库）",
}


def _provider_override() -> str | None:
    """页面上临时切换的服务商；未切换时跟随配置文件。"""
    return st.session_state.get("chat_provider")


def _cache_key(base: str) -> str:
    """默认配置沿用原始键（保持向后兼容），临时切换服务商才加后缀。"""
    provider = _provider_override()
    return base if provider is None else f"{base}::{provider}"


def _llm_instance():
    """缓存 LLM 实例；切换服务商时用独立缓存键，避免串用旧客户端。"""
    key = _cache_key("llm_instance")
    if key not in st.session_state:
        st.session_state[key] = build_llm(provider=_provider_override())
    return st.session_state[key]


def _agent_instance() -> Agent:
    """缓存 Agent，确认后 resume 必须用同一个实例。"""
    key = _cache_key("agent_instance")
    if key not in st.session_state:
        st.session_state[key] = Agent(llm=_llm_instance())
    return st.session_state[key]


def _feedback(kind: str, text: str) -> None:
    """跨 st.rerun 保留一次操作反馈，避免消息在重跑时被吞掉。"""
    st.session_state["chat_feedback"] = (kind, text)


def _render_feedback() -> None:
    item = st.session_state.pop("chat_feedback", None)
    if not item:
        return
    kind, text = item
    if kind == "success":
        st.success(text)
    elif kind == "error":
        st.error(text)
    else:
        st.warning(text)


def _render_draft(draft: dict) -> None:
    """把任务草稿渲染成确认卡片——只展示，不落库。"""
    title = html.escape(draft.get("title", ""))
    desc = html.escape(draft.get("description") or "无")
    deadline_raw = draft.get("deadline")
    deadline = html.escape(cn_datetime(deadline_raw) if deadline_raw else "未指定")
    priority = PRIORITY_LABEL.get(draft.get("priority", ""), draft.get("priority", "medium"))
    st.markdown(
        f'<div class="cm-card cm-card--accent">'
        f'<h3>📝 识别到的任务草稿（未保存）</h3>'
        f'<div class="cm-draft-title">{title}</div>'
        f'<div class="cm-note">优先级：{html.escape(priority)}　|　截止：{deadline}</div>'
        f'<div class="cm-note">描述：{desc}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    st.caption("这是 AI 提取的信息，尚未写入任务表。你可以到「任务中心」手动录入。")


def _render_history() -> None:
    """从 SQLite 读取对话历史并渲染。"""
    messages = db.fetch_chat_messages()
    if not messages:
        st.info("还没有对话记录，在下方输入一句话开始吧。")
        return
    for msg in messages:
        with st.chat_message(msg["role"]):
            if msg["kind"] == "task_draft":
                draft = json_to_draft(msg["content"])
                if draft:
                    st.markdown("我从你的描述中识别出以下任务信息：")
                    _render_draft(draft)
                else:
                    st.markdown(msg["content"])
            else:
                st.markdown(msg["content"])


def _history_for_llm() -> list[dict]:
    """把数据库历史转成模型上下文。

    - `task_draft` 在库里存的是 JSON，直接回传会污染上下文，转成可读中文说明。
    - 不按内容去重：用户重复发送相同文案时，旧消息必须保留，否则多轮上下文会丢失。
    """
    history = []
    for msg in db.fetch_chat_messages():
        if msg["role"] not in ("user", "assistant"):
            continue
        content = msg["content"]
        if msg["kind"] == "task_draft":
            draft = json_to_draft(content)
            if draft:
                priority = PRIORITY_LABEL.get(
                    draft.get("priority", ""), draft.get("priority", "")
                )
                deadline = (
                    cn_datetime(draft.get("deadline")) if draft.get("deadline") else "未指定"
                )
                content = (
                    "已从用户描述中识别出任务草稿（仅展示，未写入任务表）："
                    f"标题「{draft.get('title', '')}」，"
                    f"截止「{deadline}」，"
                    f"优先级「{priority}」。"
                )
        history.append({"role": msg["role"], "content": content})
    return history


def _handle_user_input(user_text: str) -> None:
    """任务草稿模式：保存 → 调模型 → 处理工具调用/文本/错误 → 保存回复。"""
    llm = _llm_instance()
    history = _history_for_llm()
    db.insert_chat_message("user", user_text)
    history.append({"role": "user", "content": user_text})

    try:
        with st.spinner("AI 正在理解你的消息…"):
            response = llm.chat(SYSTEM_PROMPT, history, tools=[EXTRACT_TASK_TOOL])
    except Exception as exc:  # 兜底：任何未预料异常都如实反馈
        reply = f"抱歉，处理消息时出现异常：{type(exc).__name__}"
        db.insert_chat_message("assistant", reply)
        _feedback("error", reply)
        st.rerun()
        return

    if not response.ok:
        reply = f"调用失败：{response.error}"
        db.insert_chat_message("assistant", reply)
        _feedback("error", f"AI 调用失败（{response.error_kind or '未知错误'}）：{response.error}")
        st.rerun()
        return

    if response.has_tool_call:
        call = response.tool_calls[0]
        name = call.get("name", "")
        if name != "extract_task_info":
            reply = f"模型请求了一个未知工具「{html.escape(name)}」，已忽略。"
            db.insert_chat_message("assistant", reply)
            _feedback("error", reply)
            st.rerun()
            return
        result = normalize_task_draft(call.get("arguments", {}))
        if not result["ok"]:
            db.insert_chat_message("assistant", result["error"])
            _feedback("error", result["error"])
            st.rerun()
            return
        db.insert_chat_message(
            "assistant", draft_to_json(result["draft"]),
            kind="task_draft", intent="extract_task_info",
        )
        _feedback("success", "已识别任务草稿，未写入任务表")
    else:
        text = response.text.strip() or "（没有收到有效回复）"
        db.insert_chat_message("assistant", text)

    st.rerun()


def _handle_agent_input(user_text: str) -> None:
    """工具助手模式：复用 Agent.run/resume；写操作暂停确认后才执行。"""
    agent = _agent_instance()
    db.insert_chat_message("user", user_text)
    pending = st.session_state.get("agent_pending")

    try:
        with st.spinner("AI 正在查询真实数据…"):
            result = agent.resume(user_text) if pending else agent.run(user_text)
    except Exception as exc:
        reply = f"抱歉，处理消息时出现异常：{type(exc).__name__}"
        db.insert_chat_message("assistant", reply)
        st.session_state.pop("agent_pending", None)
        _feedback("error", reply)
        st.rerun()
        return

    if result.status == "need_confirm":
        st.session_state["agent_pending"] = result.confirm_text
        db.insert_chat_message("assistant", result.confirm_text, intent="agent_confirm")
        _feedback("warning", "写操作待确认：请回复「确认」执行，或回复其它内容取消。")
        st.rerun()
        return

    st.session_state.pop("agent_pending", None)
    answer = result.answer.strip() or "（没有收到有效回复）"
    db.insert_chat_message("assistant", answer, intent="agent")

    tool_names = [t.get("tool") for t in result.trace if t.get("tool")]
    failed = [
        t["result"].get("error", "")
        for t in result.trace
        if isinstance(t.get("result"), dict) and not t["result"].get("ok")
    ]
    if failed:
        _feedback("error", f"部分工具调用失败：{failed[0]}")
    elif tool_names:
        unique = "、".join(dict.fromkeys(tool_names))
        _feedback("success", f"已调用工具：{unique}；结果来自本地真实数据")
    st.rerun()


def _render_config_check() -> None:
    """AI 配置自检：显示脱敏摘要、可临时切换服务商、一键测连通。"""
    cfg = describe_config(_provider_override())
    with st.expander("🔎 AI 配置自检", expanded=False):
        badge = "🟢 真实模型" if cfg["mode"] == "real" else "⚪ Mock 离线模拟"
        st.write(f"- 运行模式：**{badge}**")
        st.write(f"- 当前服务商：**{cfg['provider_label']}**")
        st.write(f"- 模型：`{cfg['model']}`")
        st.write(f"- 接口：`{cfg['base_url']}`")
        st.write(f"- API Key：**{'已配置' if cfg['key_configured'] else '未配置'}**"
                 + (f"（来源：{cfg['key_source']}）" if cfg["key_configured"] else ""))
        st.caption(f"构建版本：{cfg['build_tag']}　｜　密钥只从环境变量、.env 或 Streamlit secrets 读取，不会显示在页面上。")

        options = list(cfg["available_providers"])
        if options:
            labels = {
                name: (PROVIDERS.get(name, {}).get("label", "自定义端点") + "（已配置 Key）")
                for name in options
            }
            # effective 是「当前真正生效」的服务商；只有用户改了下拉才写 override，
            # 避免首次渲染就误触发 rerun。
            effective = _provider_override() or cfg["provider"]
            current = effective if effective in options else options[0]
            chosen = st.selectbox(
                "临时切换服务商", options=options, index=options.index(current),
                format_func=lambda v: labels[v], key="chat_provider_select",
                help="只影响本次会话；要永久生效请改配置里的 CAMPUSMATE_PROVIDER。",
            )
            if chosen != effective:
                st.session_state["chat_provider"] = chosen
                # 换服务商后旧的待确认状态不能交给新 Agent 去 resume
                st.session_state.pop("agent_pending", None)
                st.session_state["chat_feedback"] = (
                    "success", f"已临时切换到 {labels[chosen]}"
                )
                st.rerun()
        else:
            st.info("还没有检测到任何服务商的 API Key。配置好之后这里会出现可切换的服务商。")

        if st.button("🔌 测试连通性", key="chat_ping_btn"):
            with st.spinner("正在向模型发送一条测试消息…"):
                ok, message = test_connection(_provider_override())
            (st.success if ok else st.error)(message)


def chat_page() -> None:
    inject_css()
    st.title("AI 助手")
    st.caption("工具助手可直接查询真实数据；任务草稿只识别信息，不会自动改动数据库。")

    mode = st.radio(
        "助手模式", options=("agent", "draft"),
        format_func=lambda v: MODE_LABELS[v], horizontal=True, key="chat_mode",
    )
    if mode == "agent":
        st.caption("可查任务/课程、计算空闲时间、生成学习计划。创建或修改任务需要你回复「确认」。")
    else:
        st.caption("当前只识别任务信息并展示草稿，不会写入任务表。")

    _render_config_check()
    st.divider()

    if st.button("🧹 清空对话历史"):
        st.session_state["pending_clear_chat"] = True
        st.rerun()

    if st.session_state.get("pending_clear_chat"):
        st.warning("确认清空全部对话历史？删除后不可恢复。")
        confirm_l, confirm_r = st.columns(2)
        with confirm_l:
            if st.button("确认清空", type="primary"):
                clear = db.clear_chat_messages()
                for key in [
                    k for k in st.session_state
                    if k in ("llm_instance", "agent_instance")
                    or k.startswith("llm_instance::")
                    or k.startswith("agent_instance::")
                ]:
                    st.session_state.pop(key, None)
                st.session_state.pop("agent_pending", None)
                st.session_state.pop("pending_clear_chat", None)
                st.session_state.pop("chat_feedback", None)
                notify_success("清空对话历史", f"{clear} 条消息")
                st.rerun()
        with confirm_r:
            if st.button("取消"):
                st.session_state.pop("pending_clear_chat", None)
                st.rerun()

    _render_feedback()
    if st.session_state.get("agent_pending"):
        st.warning(st.session_state["agent_pending"])

    _render_history()

    user_text = st.chat_input("例如：我周五要交英语作业，帮我安排复习计划")
    if user_text and user_text.strip():
        if mode == "agent":
            _handle_agent_input(user_text.strip())
        else:
            _handle_user_input(user_text.strip())
