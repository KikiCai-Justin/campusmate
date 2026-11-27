"""统一的中文日期时间展示（纯函数，不写库、不调 LLM）。

项目内所有面向用户的日期统一走这里：
- 日期：12月12日
- 日期时间：12月12日 23:59
- 截止时间：12月12日 23:59；无值时如实返回「未设置截止时间」

数据库里仍然保存 ISO8601 文本，展示层才转成中文，避免口径不一致。
"""

from __future__ import annotations

from datetime import date, datetime


def parse_datetime(value) -> datetime | None:
    """解析 ISO8601 字符串或 date/datetime；非法返回 None。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def cn_date(value) -> str:
    """'2026-12-12' 或 ISO8601 → '12月12日'；无值/非法返回 '未设置日期'。"""
    dt = parse_datetime(value)
    return f"{dt.month}月{dt.day}日" if dt else "未设置日期"


def cn_datetime(value) -> str:
    """'2026-12-12T23:59:00' → '12月12日 23:59'；无值/非法返回 '未设置时间'。"""
    dt = parse_datetime(value)
    return f"{dt.month}月{dt.day}日 {dt.hour:02d}:{dt.minute:02d}" if dt else "未设置时间"


def cn_deadline(value) -> str:
    """截止时间专用：无值时明确显示「未设置截止时间」。"""
    dt = parse_datetime(value)
    return f"{dt.month}月{dt.day}日 {dt.hour:02d}:{dt.minute:02d}" if dt else "未设置截止时间"
