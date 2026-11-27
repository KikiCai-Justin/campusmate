"""任务视图服务：把 tasks 表里的真实记录整理成更易读的展示口径。

纯函数，不写库、不调 LLM。所有判断基于调用方传入的 now（默认取当天），
便于测试，也避免渲染时反复读取系统时间造成口径漂移。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Literal

ViewKey = Literal["today", "week", "todo", "done", "overdue", "all"]
PriorityKey = Literal["all", "low", "medium", "high"]

VIEW_LABELS: dict[str, str] = {
    "today": "今天要做",
    "week": "本周要做",
    "todo": "待办",
    "done": "已完成",
    "overdue": "已逾期",
    "all": "全部任务",
}


def _parse_deadline(deadline: str | None) -> datetime | None:
    """把 ISO8601 截止时间解析为 datetime；空或非法返回 None。"""
    if not deadline:
        return None
    try:
        return datetime.fromisoformat(deadline.replace("Z", "+00:00"))
    except ValueError:
        return None


def format_deadline(deadline: str | None) -> str:
    """'2026-12-12T23:59:00' → '12月12日 23:59'；无截止时间如实说明。"""
    dt = _parse_deadline(deadline)
    if dt is None:
        return "未设置截止时间"
    return f"{dt.month}月{dt.day}日 {dt.hour:02d}:{dt.minute:02d}"


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """某一天的 [00:00, 次日 00:00) 边界，用于「今天要做」。"""
    start = datetime.combine(day, time.min)
    return start, start + timedelta(days=1)


def week_bounds(day: date) -> tuple[datetime, datetime]:
    """某天所在自然周的 [周一 00:00, 下周一 00:00) 边界。"""
    monday = day - timedelta(days=day.weekday())
    start = datetime.combine(monday, time.min)
    return start, start + timedelta(days=7)


def is_overdue(row: dict, now: datetime | None = None) -> bool:
    """未完成且截止时间已经过去。无截止时间不算逾期。"""
    if row.get("status") != "todo":
        return False
    dt = _parse_deadline(row.get("deadline"))
    if dt is None:
        return False
    return dt < (now or datetime.now())


def urgency(row: dict, now: datetime | None = None) -> str | None:
    """临近截止提示级别：overdue / today / soon / None。

    - overdue：已逾期（未完成且过期）
    - today：今天到期（未完成）
    - soon：24 小时内到期但未到今天结束（未完成）
    已完成任务不做任何提醒。
    """
    now = now or datetime.now()
    if row.get("status") == "done":
        return None  # 已完成任务不再提醒
    if is_overdue(row, now):
        return "overdue"
    dt = _parse_deadline(row.get("deadline"))
    if dt is None:
        return None
    day_start, day_end = day_bounds(now.date())
    if day_start <= dt < day_end:
        return "today"
    if dt < now + timedelta(hours=24):
        return "soon"
    return None


def urgency_label(level: str | None) -> str:
    """给提示级别的中文展示文案；无提示返回空串。"""
    return {
        "overdue": "⚠️ 已逾期",
        "today": "⚡ 今天截止",
        "soon": "⏰ 24小时内截止",
    }.get(level or "", "")


def sort_key(row: dict) -> tuple[int, datetime]:
    """按截止时间升序排序：有截止时间的在前，无截止时间的排最后。"""
    dt = _parse_deadline(row.get("deadline"))
    return (0, dt) if dt is not None else (1, datetime.max)


def select_tasks(
    tasks: list[dict],
    view: ViewKey = "all",
    priority: PriorityKey = "all",
    now: datetime | None = None,
) -> list[dict]:
    """按视图 + 优先级筛选真实任务，并按截止时间升序返回。

    「今天要做 / 本周要做」只包含尚未完成、且截止时间落在对应区间内的任务；
    「待办」包含所有未完成任务（含逾期）；「已逾期」只含过期未完成；
    「已完成」按完成时间倒序（最近完成的在前），无完成时间则排在后面。
    """
    now = now or datetime.now()
    day_start, day_end = day_bounds(now.date())
    week_start, week_end = week_bounds(now.date())

    def in_view(row: dict) -> bool:
        status = row.get("status")
        if view == "done":
            return status == "done"
        if view == "overdue":
            return is_overdue(row, now)
        if status != "todo":
            return False
        if view == "todo":
            return True
        if view == "all":
            return True  # 无截止时间的任务也要显示
        dt = _parse_deadline(row.get("deadline"))
        if dt is None:
            return False
        if view == "today":
            return day_start <= dt < day_end or dt < now  # 逾期未完成仍算今天要做
        if view == "week":
            return week_start <= dt < week_end or dt < now
        return True

    result = [
        row for row in tasks
        if in_view(row) and (priority == "all" or row.get("priority") == priority)
    ]
    if view == "done":
        # ISO8601 字符串可直接按字典序比较，最近完成的排前面
        return sorted(result, key=lambda r: r.get("completed_at") or "", reverse=True)
    return sorted(result, key=sort_key)
