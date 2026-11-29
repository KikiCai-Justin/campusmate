"""首页控制台服务：今日概览、接下来、以及基于真实数据的今日建议。

设计原则（与项目的「不虚构」底线一致）：
- 所有输入都来自 SQLite 真实记录：courses / tasks / study_sessions。
- 建议只用确定性规则生成，不调用大模型，因此不需要 API Key，也不会编造数字。
- 「空闲时段」只根据今天真实存在的课程/日程/考试时间推导；没有任何一条日程时，
  如实说「今天没有课程安排」，而不是臆造一段空闲时间。
- 纯函数、无副作用，便于单元测试；页面只负责渲染结果。
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from database import db
from services import report

# 只有达到这个长度的课程间隙才值得作为建议空档（短碎片不打扰用户）。
MIN_FREE_MINUTES = 60


def _to_minutes(hhmm: str) -> int:
    """'HH:MM' -> 自 00:00 起的分钟数。数据层已保证格式合法。"""
    hour, minute = hhmm.split(":")
    return int(hour) * 60 + int(minute)


def _hhmm(minutes: int) -> str:
    """分钟数 -> 'HH:MM'。"""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _duration(minutes: int) -> str:
    """把分钟数写成中文时长，供建议文案使用。"""
    hours = minutes // 60
    return f"{hours} 小时" if hours else f"{minutes} 分钟"


def _at(day: date, hhmm: str) -> datetime:
    """把某天的 'HH:MM' 转成 datetime，供时间先后比较。"""
    minutes = _to_minutes(hhmm)
    return datetime.combine(day, time(minutes // 60, minutes % 60))


def today_study_minutes(today: date | None = None) -> int:
    """今日已学习分钟数，来自 study_sessions 的真实记录。"""
    day = (today or date.today()).isoformat()
    rows = db.fetch_study_sessions(date_from=day, date_to=day)
    return sum(int(r["minutes"]) for r in rows)


def today_overview(today: date | None = None) -> dict:
    """首页概览：今日课程数、未完成任务数、今日学习分钟、逾期数。"""
    t = today or date.today()
    courses = db.fetch_schedule(
        weekday=t.isoweekday(), week_start=db.week_start_of(t)
    )
    unfinished = report.unfinished_tasks(today=t)
    return {
        "course_count": sum(1 for r in courses if r["kind"] == "course"),
        "todo_count": unfinished["total"],
        "overdue_count": len(unfinished["overdue"]),
        "study_minutes": today_study_minutes(today=t),
    }


def free_periods(courses: list[dict]) -> list[dict]:
    """从今天真实课程之间推导空档，起点/终点全部来自真实起止时间。

    不引入任何假设的作息窗口：一段空档的起点是上一门课真实结束时间，
    终点是下一门课真实开始时间。重叠或嵌套的课程会被合并，不会误报。
    少于 60 分钟的碎片不返回；只有一门课或没有课时返回空列表，
    因此永远不会说出「今天下午空闲」这类无依据的话。
    """
    if not courses:
        return []
    intervals = sorted(
        (_to_minutes(r["start_time"]), _to_minutes(r["end_time"])) for r in courses
    )
    result: list[dict] = []
    cursor = intervals[0][1]
    for start, end in intervals[1:]:
        if start - cursor >= MIN_FREE_MINUTES:
            result.append({
                "start": _hhmm(cursor),
                "end": _hhmm(start),
                "minutes": start - cursor,
            })
        cursor = max(cursor, end)
    return sorted(result, key=lambda item: item["minutes"], reverse=True)


def next_item(
    courses: list[dict], todo_tasks: list[dict], now: datetime | None = None
) -> dict | None:
    """找出当前时刻之后最近的一件事（课程或任务）；没有则返回 None。

    课程按今天真实的 start_time 比较，任务按真实 deadline 比较。
    返回项含 kind / name / when / detail，全部来自传入的真实记录。
    """
    current = now or datetime.now()
    candidates: list[dict] = []

    for row in courses:
        start = _at(current.date(), row["start_time"])
        if start < current:
            continue
        detail = f"{row['start_time']}-{row['end_time']}"
        if row.get("location"):
            detail += f" · {row['location']}"
        candidates.append({
            "kind": row["kind"],
            "name": row["name"],
            "when": start.strftime("%H:%M"),
            "detail": detail,
            "_at": start,
        })

    for row in todo_tasks:
        deadline = row.get("deadline")
        if not deadline:
            continue
        try:
            due = datetime.fromisoformat(deadline)
        except ValueError:
            continue
        if due < current:
            continue
        candidates.append({
            "kind": "task",
            "name": row["title"],
            "when": due.strftime("%m月%d日 %H:%M"),
            "detail": f"截止 {due.strftime('%Y-%m-%d %H:%M')}",
            "_at": due,
        })

    if not candidates:
        return None
    chosen = min(candidates, key=lambda item: item["_at"])
    return {key: value for key, value in chosen.items() if key != "_at"}


def _earliest(rows: list[dict]) -> dict | None:
    """按真实截止时间取最紧急的一条；无截止时间排最后。"""
    if not rows:
        return None
    return min(rows, key=lambda r: r.get("deadline") or "9999-12-31T23:59:59")


def today_advice(today: date | None = None, now: datetime | None = None) -> dict:
    """生成一条今日建议及其数据依据。

    返回 dict: text / basis / free。basis 说明这句话依据了哪些真实记录，
    便于用户核对；没有任何可用数据时给出诚实空状态。
    """
    t = today or date.today()
    courses = db.fetch_schedule(
        weekday=t.isoweekday(), week_start=db.week_start_of(t)
    )
    unfinished = report.unfinished_tasks(today=t)
    free = free_periods(courses)

    overdue = sorted(
        unfinished["overdue"], key=lambda r: r.get("deadline") or "9999-12-31T23:59:59"
    )
    due_today = sorted(
        unfinished["due_today"], key=lambda r: r.get("deadline") or "9999-12-31T23:59:59"
    )
    upcoming = unfinished["upcoming"]
    has_data = bool(courses or unfinished["total"])

    if overdue:
        first = overdue[0]
        text = f"你有 {len(overdue)} 项任务已逾期，建议先处理「{first['title']}」。"
        basis = "依据 tasks 表中真实的截止时间"
    elif due_today:
        first = due_today[0]
        when = first["deadline"][11:16] if len(first["deadline"]) >= 16 else "今天"
        text = f"「{first['title']}」今天 {when} 截止，建议优先完成。"
        basis = "依据 tasks 表中今天到期的真实任务"
    elif courses and free and upcoming:
        period, task = free[0], _earliest(upcoming)
        text = (
            f"今天 {period['start']}-{period['end']}（约 {_duration(period['minutes'])}）"
            f"没有课程，可以安排「{task['title']}」。"
        )
        basis = f"依据 courses 表的真实课程起止时间与任务「{task['title']}」的截止时间"
    elif courses and free:
        period = free[0]
        text = (
            f"今天 {period['start']}-{period['end']}（约 {_duration(period['minutes'])}）"
            "没有课程，适合复习或休息。"
        )
        basis = "依据 courses 表中今天的真实课程起止时间"
    elif courses and unfinished["total"]:
        candidates = upcoming + unfinished["no_deadline"]
        first = _earliest(candidates) if candidates else None
        tail = f"建议先处理「{first['title']}」。" if first else "建议先处理待办任务。"
        text = f"今天课程之间没有较长的空档，{tail}"
        basis = "依据 courses 表的真实课程时间与 tasks 表的真实任务"
    elif courses:
        text = "今天课程之间没有较长的空档，注意留出休息时间。"
        basis = "依据 courses 表中今天的真实课程时间"
    elif has_data:
        text = "今天没有课程安排，可以先处理你的待办任务。"
        basis = "依据 tasks 表中真实的未完成任务"
    else:
        text = "还没有课程和任务数据，添加后这里会根据你的真实安排给出建议。"
        basis = "当前数据库没有今天的课程或未完成的任务"

    return {"text": text, "basis": basis, "free": free}
