"""自然语言 → 结构化任务信息（只读提取，绝不写数据库）。

设计要点：
- 工具 schema 用 OpenAI function calling 格式，中文描述，兼容主流国产模型。
- 模型输出不可信：normalize_task_draft 在 Python 端做完整校验与清洗。
- 提取结果只是「草稿」，网页负责展示给用户确认；是否写入 tasks 表由后续版本决定。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

VALID_PRIORITIES = ("low", "medium", "high")
PRIORITY_CN = {"高": "high", "中": "medium", "低": "low"}

# 供 OpenAI 兼容 API 的 tools 参数使用（工具调用）
EXTRACT_TASK_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "extract_task_info",
        "description": "从用户的自然语言描述中提取任务信息。只在用户明确表达要创建/安排/记录一个任务时调用。",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "任务标题，简短明确，例如：复习高数第三章",
                },
                "description": {
                    "type": "string",
                    "description": "任务补充说明，没有则留空字符串",
                },
                "deadline": {
                    "type": "string",
                    "description": "截止时间，格式 YYYY-MM-DDTHH:MM:SS；用户未说明则留空字符串",
                },
                "priority": {
                    "type": "string",
                    "enum": list(VALID_PRIORITIES),
                    "description": "优先级：high 高 / medium 中 / low 低；未说明默认 medium",
                },
            },
            "required": ["title", "description", "deadline", "priority"],
            "additionalProperties": False,
        },
    },
}

SYSTEM_PROMPT = """你是 CampusMate，一名帮助大学生管理生活与学习的中文智能助手。

请用简洁、友好、自然的中文回答。

能力：
- 回答校园生活、学习方法、时间安排类问题。
- 当用户明确说要「创建任务 / 提醒我 / 记一下 / 帮我安排」某件事时，
  调用 extract_task_info 工具，把描述转换成结构化任务信息。
- 只提取用户明确说出的内容，不要编造标题或截止时间。
  用户没说截止时间就传空字符串，没说优先级就传 medium。
- 不要把对话历史里你提取过的内容当成新任务重复提取。

限制：
- 你当前只能提取信息，不能直接创建、修改或删除任何数据。
- 工具返回后，用一句话告诉用户「已识别任务信息，请在页面确认」，不要声称任务已保存。
- 不确定时如实说明，不要虚构。
"""


def _parse_deadline(value: Any) -> str | None:
    """校验截止时间为 ISO8601；非法或空返回 None（不抛异常，交给调用方决定）。"""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(value).strftime("%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


def _normalize_priority(value: Any) -> str:
    if isinstance(value, str):
        v = value.strip().lower()
        if v in VALID_PRIORITIES:
            return v
        if value.strip() in PRIORITY_CN:
            return PRIORITY_CN[value.strip()]
    return "medium"


def parse_tool_arguments(raw: Any) -> dict:
    """把工具调用的 arguments（字符串或 dict）解析成 dict。

    无效 JSON / 非对象都返回 {}, 由调用方统一处理，绝不抛异常到界面。
    """
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except (json.JSONDecodeError, TypeError):
            return {}
    return {}


def normalize_task_draft(arguments: dict) -> dict:
    """把工具参数清洗为合法任务草稿，返回 dict。

    成功：{"ok": True, "draft": {...}, "error": None}
    失败：{"ok": False, "draft": None, "error": "中文错误说明"}
    """
    title = arguments.get("title")
    if not isinstance(title, str) or not title.strip():
        return {"ok": False, "draft": None, "error": "未能识别出任务标题，请补充具体要做什么"}
    title = title.strip()
    if len(title) > 100:
        return {"ok": False, "draft": None, "error": "任务标题过长（超过 100 字）"}

    description = arguments.get("description", "")
    if description is None:
        description = ""
    if not isinstance(description, str):
        description = str(description)
    description = description.strip()

    raw_deadline = arguments.get("deadline", "")
    deadline = _parse_deadline(raw_deadline)
    # 用户给了截止时间但格式非法 —— 如实报错，不静默丢弃
    if raw_deadline and isinstance(raw_deadline, str) and raw_deadline.strip() and deadline is None:
        return {
            "ok": False,
            "draft": None,
            "error": f"识别到的截止时间「{raw_deadline}」格式无效，请按 YYYY-MM-DDTHH:MM:SS 填写",
        }

    return {
        "ok": True,
        "draft": {
            "title": title,
            "description": description,
            "deadline": deadline,
            "priority": _normalize_priority(arguments.get("priority")),
        },
        "error": None,
    }


def draft_to_json(draft: dict) -> str:
    """把草稿序列化为存入对话历史的 JSON 文本。"""
    return json.dumps(draft, ensure_ascii=False, sort_keys=True)


def json_to_draft(content: str) -> dict | None:
    """从对话历史的 JSON 文本还原草稿，失败返回 None。"""
    try:
        parsed = json.loads(content)
        return parsed if isinstance(parsed, dict) else None
    except (json.JSONDecodeError, TypeError):
        return None


def looks_like_task_request(text: str) -> bool:
    """轻量规则：判断用户是否像在创建任务（Mock 模式与兜底逻辑用）。"""
    if not isinstance(text, str):
        return False
    keywords = ("任务", "提醒", "记一下", "记住", "安排", "待办", "ddl", "截止",
                "作业", "要交", "记得", "帮我建", "创建")
    return any(k in text.lower() for k in keywords)
