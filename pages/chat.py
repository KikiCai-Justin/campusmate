"""AI 助手聊天页：自然语言对话 + 任务信息提取（草稿展示，不写业务库）。

安全边界（重要）：
- AI 的回复与提取结果只展示给用户，绝不自动写入 tasks 表。
- 对话历史保存到 chat_messages 表，属于应用层记录，不是 AI 直接改数据。
- API Key 只通过 llm.py 从环境变量 / .env / Streamlit secrets 读取。
"""

from __future__ import annotations

import html

import streamlit as st

from agent.extract import (
    EXTRACT_TASK_TOOL,
    SYSTEM_PROMPT,
    draft_to_json,
    json_to_draft,
    normalize_task_draft,
)
from agent.llm import build_llm
from database import db
from pages.ui import PRIORITY_CN, inject_css

PRIORITY_LABEL = {v: k for k, v in PRIORITY_CN.items()}   # high -> 高


def _llm_instance():
    """缓存 LLM 实例，避免每次交互重建客户端。"""
    if "llm_instance" not in st.session_state:
        st.session_state["llm_instance"] = build_llm()
    return st.session_state["llm_instance"]


def _render_draft(draft: dict) -> None:
    """把任务草稿渲染成确认卡片——只展示，不落库。"""
    title = html.escape(draft.get("title", ""))
    desc = html.escape(draft.get("description") or "无")
    deadline = html.escape(draft.get("deadline") or "未指定")
    priority = PRIORITY_LABEL.get(draft.get("priority", ""), draft.get("priority", "medium"))
    st.markdown(
        f'<div class="cm-card" style="border-left:4px solid #4F46E5">'
        f'<h3>📝 识别到的任务草稿（未保存）</h3>'
        f'<div style="font-size:1rem;color:#1F2430;font-weight:600">{title}</div>'
        f'<div class="cm-note">优先级：{html.escape(priority)}　|　截止：{deadline}</div>'
        f'<div class="cm-note">描述：{desc}</div>'
        f'</div>',
        unsafe_allow_html=True,
    )
    st.caption("这是 AI 提取的信息，尚未写入任务表。你可以到「任务中心」手动录入。")


def _render_history() -> None:
    """从 SQLite 读取对话历史并渲染。"""
    for msg in db.fetch_chat_messages():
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
                content = (
                    "已从用户描述中识别出任务草稿（仅展示，未写入任务表）："
                    f"标题「{draft.get('title', '')}」，"
                    f"截止「{draft.get('deadline') or '未指定'}」，"
                    f"优先级「{priority}」。"
                )
        history.append({"role": msg["role"], "content": content})
    return history


def _handle_user_input(user_text: str) -> None:
    """处理一条用户输入：保存 → 调模型 → 处理工具调用/文本/错误 → 保存回复。"""
    llm = _llm_instance()

    # 1. 先取插入前的历史，再保存本轮用户消息并追加到末尾。
    #    不再用 m["content"] != user_text 排除，避免重复文案误删历史消息。
    history = _history_for_llm()
    db.insert_chat_message("user", user_text)
    history.append({"role": "user", "content": user_text})

    # 2. 调用模型（统一捕获异常，界面不崩）
    try:
        response = llm.chat(SYSTEM_PROMPT, history, tools=[EXTRACT_TASK_TOOL])
    except Exception as exc:  # 兜底：任何未预料异常都如实反馈
        reply = f"抱歉，处理消息时出现异常：{type(exc).__name__}"
        db.insert_chat_message("assistant", reply)
        st.error(reply)
        st.rerun()
        return

    if not response.ok:
        # 失败如实反馈，不伪造成功
        db.insert_chat_message("assistant", f"调用失败：{response.error}")
        st.error(f"AI 调用失败（{response.error_kind or '未知错误'}）：{response.error}")
        st.rerun()
        return

    # 3. 工具调用：校验后保存为草稿消息，绝不写 tasks 表
    if response.has_tool_call:
        call = response.tool_calls[0]
        name = call.get("name", "")
        if name != "extract_task_info":
            reply = f"模型请求了一个未知工具「{html.escape(name)}」，已忽略。"
            db.insert_chat_message("assistant", reply)
            st.error(reply)
            st.rerun()
            return
        result = normalize_task_draft(call.get("arguments", {}))
        if not result["ok"]:
            reply = result["error"]
            db.insert_chat_message("assistant", reply)
            st.error(reply)
            st.rerun()
            return
        db.insert_chat_message(
            "assistant", draft_to_json(result["draft"]),
            kind="task_draft", intent="extract_task_info",
        )
    else:
        # 4. 普通文本回复
        text = response.text.strip() or "（没有收到有效回复）"
        db.insert_chat_message("assistant", text)

    st.rerun()


def chat_page() -> None:
    inject_css()
    st.title("AI 助手")
    st.caption("用自然语言告诉我你的生活和学习需求。当前仅能提取任务信息，不会自动修改数据。")

    llm = _llm_instance()
    mode_label = "Mock（离线模拟）" if getattr(llm, "mode", "") == "mock" else "真实 API"
    with st.expander("ℹ️ 当前配置", expanded=False):
        st.write(f"- 模式：**{mode_label}**")
        if getattr(llm, "mode", "") == "real":
            st.write(f"- 模型：`{llm.model}`")
            st.write(f"- 接口：`{llm.base_url}`")
        st.caption("API Key 从环境变量、.env 或 Streamlit secrets 读取，不会显示在页面上。")

    st.divider()

    # 清空历史（两步确认：第一次只进入确认态，不删数据）
    if st.button("🧹 清空对话历史"):
        st.session_state["pending_clear_chat"] = True
        st.rerun()

    if st.session_state.get("pending_clear_chat"):
        st.warning("确认清空全部对话历史？删除后不可恢复。")
        confirm_l, confirm_r = st.columns(2)
        with confirm_l:
            if st.button("确认清空", type="primary"):
                clear = db.clear_chat_messages()
                st.session_state.pop("llm_instance", None)
                st.session_state.pop("pending_clear_chat", None)
                st.success(f"已清空 {clear} 条消息")
                st.rerun()
        with confirm_r:
            if st.button("取消"):
                st.session_state.pop("pending_clear_chat", None)
                st.rerun()

    _render_history()

    user_text = st.chat_input("例如：提醒我周五晚上 8 点前复习高数第三章")
    if user_text and user_text.strip():
        _handle_user_input(user_text.strip())
