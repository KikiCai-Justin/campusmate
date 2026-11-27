"""学习复盘统计服务：全部基于 SQLite 真实数据，纯函数、无副作用。

时间口径（统一本地时区，ISO8601 TEXT）：
- 今日完成：completed_at 落在今天（自然日）。
- 本周完成率：本周（周一 00:00 起）内完成的任务数 / 本周内创建的任务数。
  分母为「本周创建的任务」，分子为其中「已完成」的，避免跨周任务混淆。
- 每日学习时长：study_sessions 按 studied_at 汇总分钟数。
- 未完成提醒：status='todo' 的任务，区分逾期 / 即将到期。
- 趋势序列：近 N 天每日完成数与学习分钟数。

没有数据时一律返回空列表 / 0，由页面显示友好空状态；绝不编造数字。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from database import db

WEEKDAY_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def today_str(today: date | None = None) -> str:
    return (today or date.today()).isoformat()


def week_start(today: date | None = None) -> date:
    """返回所在自然周的周一（周一=0）。"""
    d = today or date.today()
    return d - timedelta(days=d.weekday())


def week_bounds(today: date | None = None) -> tuple[str, str]:
    """返回本周 [周一00:00:00, 下周一00:00:00) 的 ISO8601 边界。"""
    start = week_start(today)
    end = start + timedelta(days=7)
    return (
        datetime.combine(start, datetime.min.time()).isoformat(),
        datetime.combine(end, datetime.min.time()).isoformat(),
    )


def today_completed(today: date | None = None) -> list[dict]:
    """今日完成的任务（按完成时间降序）。"""
    day = today_str(today)
    rows = db.fetch_tasks(status="done")
    result = [
        r for r in rows
        if r.get("completed_at") and r["completed_at"][:10] == day
    ]
    return sorted(result, key=lambda r: r["completed_at"], reverse=True)


def weekly_completion(today: date | None = None) -> dict:
    """本周创建任务的完成情况。无任务时 total=0、rate=None（页面显示空状态）。"""
    start, end = week_bounds(today)
    created = [
        r for r in db.fetch_tasks()
        if r.get("created_at") and start <= r["created_at"] < end
    ]
    done = [r for r in created if r["status"] == "done"]
    total = len(created)
    return {
        "total": total,
        "done": len(done),
        "rate": round(len(done) / total * 100, 1) if total else None,
        "week_start": start[:10],
        "week_end": end[:10],
    }


def daily_study_minutes(days: int = 7, today: date | None = None) -> list[dict]:
    """近 N 天每日学习分钟数（含 0 的天），数据来自 study_sessions。"""
    t = today or date.today()
    start = t - timedelta(days=days - 1)
    rows = db.fetch_study_sessions(date_from=start.isoformat(), date_to=t.isoformat())
    by_day: dict[str, int] = {}
    for r in rows:
        by_day[r["studied_at"]] = by_day.get(r["studied_at"], 0) + r["minutes"]
    result = []
    for i in range(days):
        d = start + timedelta(days=i)
        key = d.isoformat()
        result.append({
            "date": key,
            "label": f"{d.month}/{d.day}",
            "weekday": WEEKDAY_CN[d.weekday()],
            "minutes": by_day.get(key, 0),
        })
    return result


def weekly_study_minutes(today: date | None = None) -> dict:
    """本周（周一至周日）学习时长汇总，数据来自 study_sessions 真实记录。

    与「近 7 天」口径不同：本函数按自然周统计，供首页「本周学习时间」使用。
    没有记录时返回 minutes=0 / days_active=0，由页面显示空状态，绝不编造。
    """
    t = today or date.today()
    start = week_start(t)
    end = start + timedelta(days=6)
    rows = db.fetch_study_sessions(
        date_from=start.isoformat(), date_to=end.isoformat()
    )
    return {
        "week_start": start.isoformat(),
        "week_end": end.isoformat(),
        "minutes": sum(r["minutes"] for r in rows),
        "days_active": len({r["studied_at"] for r in rows}),
    }


def unfinished_tasks(today: date | None = None) -> dict:
    """未完成任务，区分逾期与今天到期。全部来自 tasks 表真实数据。"""
    t = today or date.today()
    today_s = t.isoformat()
    rows = db.fetch_tasks(status="todo")
    overdue, due_today, upcoming, no_deadline = [], [], [], []
    for r in rows:
        deadline = r.get("deadline")
        if not deadline:
            no_deadline.append(r)
        elif deadline[:10] < today_s:
            overdue.append(r)
        elif deadline[:10] == today_s:
            due_today.append(r)
        else:
            upcoming.append(r)
    return {
        "overdue": overdue,
        "due_today": due_today,
        "upcoming": upcoming[:5],   # 只展示最近 5 条，避免刷屏
        "no_deadline": no_deadline[:5],
        "total": len(rows),
    }


def completion_trend(days: int = 7, today: date | None = None) -> list[dict]:
    """近 N 天每日完成任务数（按 completed_at），用于趋势图。"""
    t = today or date.today()
    start = t - timedelta(days=days - 1)
    rows = db.fetch_tasks(status="done")
    by_day: dict[str, int] = {}
    for r in rows:
        c = r.get("completed_at")
        if c and start.isoformat() <= c[:10] <= t.isoformat():
            by_day[c[:10]] = by_day.get(c[:10], 0) + 1
    result = []
    for i in range(days):
        d = start + timedelta(days=i)
        key = d.isoformat()
        result.append({
            "date": key,
            "label": f"{d.month}/{d.day}",
            "completed": by_day.get(key, 0),
        })
    return result


def period_bounds(period: str, today: date | None = None) -> tuple[date, date]:
    """返回 day/week/month 的统计区间 [起始日, 结束日]（含两端）。"""
    t = today or date.today()
    if period == "day":
        return t, t
    if period == "week":
        start = week_start(t)
        return start, start + timedelta(days=6)
    if period == "month":
        start = t.replace(day=1)
        next_month = (start + timedelta(days=32)).replace(day=1)
        return start, next_month - timedelta(days=1)
    raise ValueError("统计周期必须是 day / week / month")


def period_study_minutes(period: str, today: date | None = None) -> dict:
    """按日/周/月汇总真实学习时长，数据只来自 study_sessions。"""
    start, end = period_bounds(period, today)
    rows = db.fetch_study_sessions(date_from=start.isoformat(), date_to=end.isoformat())
    return {
        "period": period,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "minutes": sum(r["minutes"] for r in rows),
        "days_active": len({r["studied_at"] for r in rows}),
        "sessions": len(rows),
    }


def subject_distribution(days: int = 7, today: date | None = None) -> list[dict]:
    """近 N 天各科学习时长分布（降序）。

    科目名优先取关联课程名，其次关联任务名，再退回到手动填写的 subject；
    都没有时如实标为「未分类」，不编造名称。
    """
    t = today or date.today()
    start = t - timedelta(days=days - 1)
    rows = db.fetch_study_sessions(date_from=start.isoformat(), date_to=t.isoformat())
    task_names = {r["task_id"]: r["title"] for r in db.fetch_tasks()}
    course_names = {r["course_id"]: r["name"] for r in db.fetch_schedule()}
    by_subject: dict[str, int] = {}
    for r in rows:
        if r.get("course_id") in course_names:
            label = course_names[r["course_id"]]
        elif r.get("task_id") in task_names:
            label = task_names[r["task_id"]]
        elif r.get("subject"):
            label = r["subject"]
        else:
            label = "未分类"
        by_subject[label] = by_subject.get(label, 0) + r["minutes"]
    return [
        {"subject": name, "minutes": mins}
        for name, mins in sorted(by_subject.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


def goal_status(today: date | None = None) -> dict:
    """本周目标与实际对比；未设置目标时 goal=None，不替用户编造目标。"""
    t = today or date.today()
    raw = db.get_setting("weekly_study_goal_minutes")
    goal = int(raw) if raw and raw.isdigit() and int(raw) > 0 else None
    actual = period_study_minutes("week", t)["minutes"]
    if goal is None:
        return {"goal": None, "actual": actual, "percent": None, "remaining": None, "met": False}
    return {
        "goal": goal,
        "actual": actual,
        "percent": round(actual / goal * 100, 1),
        "remaining": max(goal - actual, 0),
        "met": actual >= goal,
    }


def data_sufficiency(today: date | None = None) -> dict:
    """判断本周数据是否足以支撑有意义的 AI 总结，并说明缺什么。"""
    t = today or date.today()
    study = period_study_minutes("week", t)
    created = weekly_completion(today=t)["total"]
    reasons = []
    if study["days_active"] == 0:
        reasons.append("本周暂无学习记录")
    elif study["days_active"] < 2:
        reasons.append("本周仅 1 天有学习记录")
    if study["minutes"] < 60:
        reasons.append("本周学习时长不足 60 分钟")
    if created == 0:
        reasons.append("本周暂无新建任务")
    return {"sufficient": not reasons, "reasons": reasons}


def build_snapshot(today: date | None = None) -> dict:
    """组装一份完整统计快照，供页面展示与 AI 复盘共用（同一份真实数据）。"""
    t = today or date.today()
    study = daily_study_minutes(days=7, today=t)
    finish = completion_trend(days=7, today=t)
    unfin = unfinished_tasks(today=t)
    return {
        "today": t.isoformat(),
        "today_completed": [
            {"title": r["title"], "completed_at": r["completed_at"]}
            for r in today_completed(today=t)
        ],
        "today_completed_count": len(today_completed(today=t)),
        "weekly": weekly_completion(today=t),
        "study_daily": study,
        "study_total_minutes": sum(d["minutes"] for d in study),
        "study_days_active": sum(1 for d in study if d["minutes"] > 0),
        "study_today": period_study_minutes("day", t),
        "study_week": period_study_minutes("week", t),
        "study_month": period_study_minutes("month", t),
        "subject_distribution": subject_distribution(days=7, today=t),
        "goal": goal_status(today=t),
        "data_sufficiency": data_sufficiency(today=t),
        "completion_trend": finish,
        "unfinished": {
            "total": unfin["total"],
            "overdue": [r["title"] for r in unfin["overdue"]],
            "due_today": [r["title"] for r in unfin["due_today"]],
        },
    }
