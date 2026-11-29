"""工具层：白名单注册表 + 6 个工具实现 + service 层确定性逻辑。

安全边界：
  - call_tool() 是唯一入口，工具通过字典键静态绑定，禁止动态导入与代码执行。
  - 参数必须校验，失败返回 ok=False 的 ToolResult，不向上抛异常。
  - readonly=False 的写工具由 Agent 层在调用前暂停征求确认，工具本身不判断确认。
  - 所有确定性逻辑（时间计算、校验、确认文案）放 service 层，模型不参与。
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from database import db
from services.datetime_cn import cn_deadline

# ============ service 层（纯函数，确定性逻辑） ============

def parse_iso_datetime(value) -> datetime | None:
    """把 ISO8601 文本转 datetime；非法返回 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None


def normalize_deadline(value) -> str | None:
    """统一截止时间为 ISO8601 'YYYY-MM-DDTHH:MM:SS'；空/非法返回 None。"""
    dt = parse_iso_datetime(value)
    return dt.strftime("%Y-%m-%dT%H:%M:%S") if dt else None


def validate_title(title) -> str | None:
    """标题校验，返回 None 表示通过。"""
    if not isinstance(title, str) or not title.strip():
        return "任务标题不能为空"
    if len(title.strip()) > 100:
        return "任务标题不能超过 100 个字符"
    return None


def validate_priority(priority) -> str | None:
    if priority not in ("low", "medium", "high"):
        return "优先级必须是 low / medium / high 之一"
    return None


def validate_task_id(task_id) -> str | None:
    if not isinstance(task_id, int) or isinstance(task_id, bool) or task_id <= 0:
        return "task_id 必须是正整数"
    return None


def validate_date(value) -> str | None:
    """日期必须是 YYYY-MM-DD 且是真实日期；返回 None 表示通过。"""
    if not isinstance(value, str):
        return "日期必须是 YYYY-MM-DD 格式"
    try:
        date.fromisoformat(value)
        return None
    except ValueError:
        return "日期必须是有效的 YYYY-MM-DD（例如 2026-11-28）"


def _hhmm_to_minutes(value: str) -> int:
    """'HH:MM' → 从 0 点起的分钟数；允许 24:00（=1440）。非法抛 ValueError。"""
    if not isinstance(value, str):
        raise ValueError(f"时间必须是 HH:MM 文本：{value!r}")
    matched = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip())
    if not matched:
        raise ValueError(f"时间格式无效：{value}（应为 HH:MM，例如 19:00）")
    hour, minute = int(matched.group(1)), int(matched.group(2))
    if minute > 59 or hour > 24 or (hour == 24 and minute != 0):
        raise ValueError(f"时间无效：{value}")
    total = hour * 60 + minute
    if total > 24 * 60:
        raise ValueError(f"时间无效：{value}")
    return total


def _fmt_hhmm(minutes: int) -> str:
    """分钟数 → 'HH:MM'（1440 显示为 24:00）。"""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def validate_time_window(start, end) -> str | None:
    """校验可用时段 [start, end]：均可为空（=全天）；开始必须早于结束。"""
    try:
        s = _hhmm_to_minutes(start) if start else 0
        e = _hhmm_to_minutes(end) if end else 24 * 60
    except ValueError as exc:
        return str(exc)
    if s >= e:
        return "结束时间必须晚于开始时间"
    return None


def _relative_date_hint() -> str:
    """给模型看的相对日期参考：今天 + 未来 7 天各星期对应的绝对日期。"""
    today = date.today()
    names = ("一", "二", "三", "四", "五", "六", "日")
    parts = [f"今天={today.isoformat()}"]
    for delta in range(1, 8):
        d = today + timedelta(days=delta)
        parts.append(f"星期{names[d.isoweekday() - 1]}={d.isoformat()}")
    return "；".join(parts)


def _allocate_stages(free_slots: list[dict], spans_hours: list[int]) -> list[dict]:
    """把各学习阶段分配到可用时段，返回每段的起止 HH:MM；放不下则留空不编造。"""
    slots = [
        [_hhmm_to_minutes(s["start"]), _hhmm_to_minutes(s["end"])]
        for s in free_slots
    ]
    idx = 0
    cursor = slots[0][0] if slots else 0
    result = []
    for hours in spans_hours:
        need = hours * 60
        while idx < len(slots) and cursor + need > slots[idx][1]:
            idx += 1
            if idx < len(slots):
                cursor = slots[idx][0]
        if idx >= len(slots):
            result.append({"suggested_start": "", "suggested_end": ""})
            continue
        start_at, end_at = cursor, cursor + need
        result.append({
            "suggested_start": _fmt_hhmm(start_at),
            "suggested_end": _fmt_hhmm(end_at),
        })
        cursor = end_at
    return result


def sort_by_deadline(rows: list[dict]) -> list[dict]:
    """按截止时间升序排序，NULL 排最后（与 db.fetch_tasks 一致）。"""
    return sorted(
        rows,
        key=lambda r: (r.get("deadline") is None, r.get("deadline") or "", r.get("task_id", 0)),
    )


def compute_free_time(day: str, start: str | None = None, end: str | None = None) -> dict:
    """计算指定日期在可用时段 [start, end] 内的空闲时间（确定性计算，不交给模型）。

    不传 start/end 表示全天 00:00-24:00（向后兼容）。课程/日程/考试从数据库读取，
    只扣除与可用时段重叠的分钟数；返回 free_slots 供学习计划按真实空档分配。
    """
    err = validate_date(day)
    if err:
        raise ValueError(err)
    err = validate_time_window(start, end)
    if err:
        raise ValueError(err)
    target = date.fromisoformat(day)
    weekday = target.isoweekday()  # 1=周一，与 courses.weekday 一致
    win_s = _hhmm_to_minutes(start) if start else 0
    win_e = _hhmm_to_minutes(end) if end else 24 * 60

    # 只取目标日期所在周有效的课程：每周重复 + 该周专属；
    # 否则「仅下周」的课程会被算进今天的忙碌时段，凭空吃掉空闲时间。
    schedule = db.fetch_schedule(
        weekday=weekday, week_start=db.week_start_of(target)
    )
    tasks = db.fetch_tasks(status="todo")

    # 把每条课程/日程/考试换算成 [0,1440] 内的分钟区间（跨午夜的拆成两段）
    busy: list[dict] = []
    occupied: list[tuple[int, int]] = []
    for item in schedule:
        try:
            s = time.fromisoformat(item["start_time"])
            e = time.fromisoformat(item["end_time"])
        except (ValueError, TypeError, KeyError):
            continue
        bs, be = s.hour * 60 + s.minute, e.hour * 60 + e.minute
        if be < bs:  # 跨午夜
            be += 24 * 60
        segments = []
        if be > 24 * 60:
            segments = [(bs, 24 * 60), (0, be - 24 * 60)]
        else:
            segments = [(bs, be)]
        overlap_minutes = 0
        for a, b in segments:
            lo, hi = max(a, win_s), min(b, win_e)
            if hi > lo:
                occupied.append((lo, hi))
                overlap_minutes += hi - lo
        busy.append({
            "source": item.get("kind", "course"),
            "name": item.get("name", ""),
            "start": _fmt_hhmm(bs),
            "end": _fmt_hhmm(be if be <= 24 * 60 else 24 * 60),
            "minutes": be - bs,
            "overlap_minutes": overlap_minutes,
        })

    # 合并重叠区间，避免重复扣除
    occupied.sort()
    merged: list[tuple[int, int]] = []
    for a, b in occupied:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    busy_minutes = sum(b - a for a, b in merged)
    window_minutes = win_e - win_s
    free_minutes = max(0, window_minutes - busy_minutes)

    # 可用空档列表（扣除忙碌），供学习计划按真实时间段分配
    free_slots: list[dict] = []
    cursor = win_s
    for a, b in merged:
        if a > cursor:
            free_slots.append({
                "start": _fmt_hhmm(cursor), "end": _fmt_hhmm(a), "minutes": a - cursor,
            })
        cursor = max(cursor, b)
    if cursor < win_e:
        free_slots.append({
            "start": _fmt_hhmm(cursor), "end": _fmt_hhmm(win_e), "minutes": win_e - cursor,
        })

    due_tasks = []
    for task in tasks:
        if not task.get("deadline"):
            continue
        dt = parse_iso_datetime(task["deadline"])
        if dt and dt.date() == target:
            due_tasks.append(task["title"])

    return {
        "date": day,
        "weekday": weekday,
        "window": {"start": _fmt_hhmm(win_s), "end": _fmt_hhmm(win_e)},
        "window_minutes": window_minutes,
        "total_minutes": window_minutes,
        "busy_minutes": busy_minutes,
        "free_minutes": free_minutes,
        "busy_items": busy,
        "free_slots": free_slots,
        "due_tasks": due_tasks,
    }


def parse_confirmation(reply: str) -> bool:
    """只认明确肯定词；任何其它输入（含空）都视为取消，防止误确认。"""
    if not isinstance(reply, str):
        return False
    return reply.strip().lower() in ("确认", "确定", "同意", "是", "yes", "y", "ok", "执行")


def build_confirmation_text(tool: str, args: dict) -> str:
    """生成给用户看的确认文案——展示真实将执行的操作。"""
    if tool == "add_task":
        return (
            f"即将创建任务：{args.get('title', '')}\n"
            f"  截止时间：{cn_deadline(args.get('deadline'))}\n"
            f"  优先级：{args.get('priority', 'medium')}\n"
            "请回复「确认」执行，或回复其它内容取消。"
        )
    if tool == "update_task":
        parts = [f"任务 #{args.get('task_id')} 将修改："]
        for key in ("title", "deadline", "priority", "status"):
            if key in args:
                value = cn_deadline(args[key]) if key == "deadline" and args[key] else args[key]
                parts.append(f"  {key} → {value}")
        parts.append("请回复「确认」执行，或回复其它内容取消。")
        return "\n".join(parts)
    return f"即将执行 {tool}，参数为 {args}。请回复「确认」执行。"


# ============ 6 个工具实现 ============

def _get_tasks(args: dict) -> dict:
    status = args.get("status")
    if status is not None and status not in ("todo", "done"):
        return fail("status 必须是 todo 或 done", "get_tasks", False)
    rows = db.fetch_tasks(status=status)
    return ok(rows, f"查询到 {len(rows)} 条任务", "get_tasks", False)


def _add_task(args: dict) -> dict:
    err = validate_title(args.get("title"))
    if err:
        return fail(err, "add_task", True)
    err = validate_priority(args.get("priority", "medium"))
    if err:
        return fail(err, "add_task", True)
    deadline = normalize_deadline(args.get("deadline")) or None
    # 用户给了截止时间但格式非法 —— 如实报错，不静默丢弃
    if args.get("deadline") and deadline is None:
        return fail(f"截止时间格式无效：{args['deadline']}", "add_task", True)
    row = db.insert_task(
        args["title"].strip(), deadline, args.get("priority", "medium"),
        args.get("description", ""),
    )
    return ok(row, f"任务已创建，ID={row['task_id']}", "add_task", True)


def _update_task(args: dict) -> dict:
    err = validate_task_id(args.get("task_id"))
    if err:
        return fail(err, "update_task", True)
    changes = {}
    if "title" in args:
        err = validate_title(args["title"])
        if err:
            return fail(err, "update_task", True)
        changes["title"] = args["title"].strip()
    if "deadline" in args:
        deadline = normalize_deadline(args["deadline"]) or None
        if args["deadline"] and deadline is None:
            return fail(f"截止时间格式无效：{args['deadline']}", "update_task", True)
        changes["deadline"] = deadline
    if "priority" in args:
        err = validate_priority(args["priority"])
        if err:
            return fail(err, "update_task", True)
        changes["priority"] = args["priority"]
    if "status" in args:
        if args["status"] not in ("todo", "done"):
            return fail("status 必须是 todo 或 done", "update_task", True)
        changes["status"] = args["status"]
    if "description" in args:
        changes["description"] = args["description"] or ""
    if not changes:
        return fail("没有需要修改的字段", "update_task", True)
    row = db.update_task_by_id(args["task_id"], changes)
    if row is None:
        return fail(f"任务 #{args['task_id']} 不存在", "update_task", True)
    return ok(row, f"任务 #{args['task_id']} 已更新", "update_task", True)


def _get_calendar(args: dict) -> dict:
    day = args.get("date")
    if day is not None:
        err = validate_date(day)
        if err:
            return fail(err, "get_calendar", False)
        week_start = db.week_start_of(day)
    else:
        week_start = db.week_start_of()
    # 默认按本周查询（每周重复 + 本周专属），与日程页当前周口径一致。
    # 想查其它周时传 date=那周任意一天即可。
    rows = db.fetch_schedule(week_start=week_start)
    return ok(
        rows,
        f"{week_start} 所在周查询到 {len(rows)} 条课程/日程/考试",
        "get_calendar", False,
    )


def _get_free_time(args: dict) -> dict:
    result = compute_free_time(args.get("date"), args.get("start"), args.get("end"))
    win = result["window"]
    return ok(
        result,
        f"{result['date']} {win['start']}-{win['end']} 可用时段内有 {result['free_minutes']} 分钟空闲",
        "get_free_time", False,
    )


def _create_study_plan(args: dict) -> dict:
    goal = args.get("goal")
    if not isinstance(goal, str) or not goal.strip():
        return fail("学习目标不能为空", "create_study_plan", False)
    day = args.get("date")
    if not day:
        # 没给日期就用今天，基于真实数据
        day = date.today().isoformat()
    try:
        free = compute_free_time(day, args.get("start"), args.get("end"))
    except ValueError as exc:
        return fail(str(exc), "create_study_plan", False)
    deadline = args.get("deadline") or ""
    hours = free["free_minutes"] // 60
    if hours < 1:
        return fail(
            f"{day} {free['window']['start']}-{free['window']['end']} 空闲不足 1 小时，无法生成学习计划",
            "create_study_plan", False,
        )
    # 把可用时段切成不超过 3 段，每段基于真实空闲总量
    chunks = min(3, hours)
    spans = [hours // chunks + (1 if i < hours % chunks else 0) for i in range(chunks)]
    times = _allocate_stages(free["free_slots"], spans)
    plan = []
    for i, span in enumerate(spans):
        item = {
            "step": i + 1,
            "duration_hours": span,
            "content": f"第 {i + 1} 阶段：围绕「{goal.strip()}」进行专注学习与练习",
        }
        item.update(times[i])
        plan.append(item)
    data = {
        "goal": goal.strip(),
        "date": day,
        "deadline": deadline or None,
        "window": free["window"],
        "free_minutes": free["free_minutes"],
        "free_slots": free["free_slots"],
        "busy_items": free["busy_items"],
        "due_tasks": free["due_tasks"],
        "plan": plan,
    }
    return ok(
        data,
        f"基于 {day} {free['window']['start']}-{free['window']['end']} 真实空闲 {hours} 小时，生成 {chunks} 个学习阶段",
        "create_study_plan", False,
    )


# ============ ToolResult 统一契约 ============

def ok(data, message: str, tool: str, mutation: bool = False) -> dict:
    """成功结果：{ok, data, message, error, tool, mutation}。"""
    return {"ok": True, "data": data, "message": message, "error": "",
            "tool": tool, "mutation": mutation}


def fail(error: str, tool: str, mutation: bool = False) -> dict:
    """失败结果：如实反馈 error，不抛异常。"""
    return {"ok": False, "data": None, "message": "", "error": error,
            "tool": tool, "mutation": mutation}


# ============ 白名单注册表 ============

# 第一版只注册这 6 个工具；模型输出任何其它名字都会被拒绝。
TOOL_REGISTRY = {
    "get_tasks": {"fn": _get_tasks, "readonly": True, "params": {"status": "str"},
                  "description": "查询任务列表，可按状态 todo/done 过滤"},
    "add_task": {"fn": _add_task, "readonly": False,
                 "params": {"title": "str", "deadline": "str", "priority": "str", "description": "str"},
                 "description": "创建任务（写操作，需用户确认）"},
    "update_task": {"fn": _update_task, "readonly": False,
                    "params": {"task_id": "int", "title": "str", "deadline": "str",
                               "priority": "str", "status": "str", "description": "str"},
                    "description": "修改任务（写操作，需用户确认）"},
    "get_calendar": {"fn": _get_calendar, "readonly": True, "params": {"date": "str"},
                     "description": "查询某周课程表和日程；date 传该周任意一天 YYYY-MM-DD，不传默认本周"},
    "get_free_time": {"fn": _get_free_time, "readonly": True,
                      "params": {"date": "str", "start": "str", "end": "str"},
                      "description": "计算指定日期在可用时段内的空闲时间；date=YYYY-MM-DD，start/end=HH:MM 可为空表示全天"},
    "create_study_plan": {"fn": _create_study_plan, "readonly": True,
                          "params": {"goal": "str", "deadline": "str", "date": "str",
                                     "start": "str", "end": "str"},
                          "description": "基于真实空闲时间生成学习计划（只返回计划，不写库）；start/end=HH:MM 可用时段"},
}


def list_tool_specs() -> list[dict]:
    """生成给模型的工具清单（OpenAI 兼容格式）—— 只包含注册项。

    所有工具描述统一附带相对日期参考，避免模型把"周五/周六"算错。
    """
    date_hint = f"【日期参考，今天起】{_relative_date_hint()}。"
    specs = []
    for name, spec in TOOL_REGISTRY.items():
        desc = spec["description"] + ("（只读）" if spec["readonly"] else "（写操作，需用户确认）")
        desc += date_hint
        props = {}
        for key, typ in spec["params"].items():
            prop = {"type": "integer" if typ == "int" else "string"}
            if key in ("date", "deadline"):
                prop["description"] = "YYYY-MM-DD 或 ISO8601 时间；相对日期按上面的日期参考换算成绝对日期"
            if key in ("start", "end"):
                prop["description"] = "HH:MM 时段边界；如用户说'晚上7点之后有空'则 start=19:00、end 可留空"
            props[key] = prop
        specs.append({
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": {
                    "type": "object",
                    "properties": props,
                    "additionalProperties": False,
                },
            },
        })
    return specs


def call_tool(name: str, args: dict, db_path=None) -> dict:
    """唯一工具入口：白名单 → 参数键校验 → 执行 → 异常转 fail。

    绝不处理模型生成的 Python 代码，也不动态导入任何模块。
    """
    if not isinstance(name, str) or name not in TOOL_REGISTRY:
        return fail(f"未知工具：{name!r}", name if isinstance(name, str) else "")
    if not isinstance(args, dict):
        return fail("工具参数必须是对象", name)

    spec = TOOL_REGISTRY[name]
    unknown = set(args) - set(spec["params"])
    if unknown:
        return fail("不支持的参数：" + ", ".join(sorted(unknown)), name, not spec["readonly"])

    # 测试隔离：临时切换数据库路径，调用结束恢复（单线程场景）
    original = db.DB_PATH
    if db_path is not None:
        from pathlib import Path
        db.DB_PATH = Path(db_path)
    try:
        return spec["fn"](args)
    except Exception as exc:
        return fail(f"工具执行失败：{type(exc).__name__}: {exc}", name, not spec["readonly"])
    finally:
        db.DB_PATH = original
