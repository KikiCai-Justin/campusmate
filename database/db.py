"""数据层：连接管理、建表与迁移、参数化 CRUD、输入验证。

设计约定：
- 所有 SQL 参数化，禁止字符串拼接用户输入。
- 时间统一 ISO8601 TEXT：'YYYY-MM-DDTHH:MM:SS'；created_at 用本地时间。
- 写操作统一走 connect() 上下文，自动 commit / rollback。
- 验证在数据层完成，网页层和脚本调用共享同一套规则。
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "campusmate.db"
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# 白名单：update_task_by_id 只允许更新这些字段，防止任意列被写。
TASK_UPDATABLE_FIELDS = ("title", "description", "deadline", "priority", "status")
VALID_PRIORITIES = ("low", "medium", "high")
VALID_STATUSES = ("todo", "done")

# 日程白名单：update_schedule_by_id 只允许更新这些字段。
SCHEDULE_UPDATABLE_FIELDS = (
    "kind", "name", "weekday", "start_time", "end_time", "location", "note", "week_start",
    "week_parity",
)
VALID_SCHEDULE_KINDS = ("course", "event", "exam")
VALID_WEEK_PARITIES = ("all", "odd", "even")
SEMESTER_START_KEY = "semester_start"


@contextmanager
def connect(path: str | Path | None = None):
    """连接上下文：自动 commit / rollback / 关闭。"""
    target = Path(path) if path else DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(path: str | Path | None = None) -> Path:
    """读 schema.sql 建表（幂等），并对旧库补齐新增列（不丢已有数据）。"""
    target = Path(path) if path else DB_PATH
    with connect(target) as conn:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        # 迁移：老版本补列（幂等），不丢已有数据
        columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
        if "description" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN description TEXT")
        if "completed_at" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN completed_at TEXT")
        course_columns = {row[1] for row in conn.execute("PRAGMA table_info(courses)")}
        if "week_start" not in course_columns:
            # 老库补列：NULL 代表「每周重复」，旧数据语义保持不变
            conn.execute("ALTER TABLE courses ADD COLUMN week_start TEXT")
        if "week_parity" not in course_columns:
            # 老库补列：'all' 代表每周，旧数据周次语义保持不变
            conn.execute(
                "ALTER TABLE courses ADD COLUMN week_parity TEXT NOT NULL DEFAULT 'all'"
            )
        session_columns = {row[1] for row in conn.execute("PRAGMA table_info(study_sessions)")}
        if "task_id" not in session_columns:
            conn.execute("ALTER TABLE study_sessions ADD COLUMN task_id INTEGER")
        if "course_id" not in session_columns:
            conn.execute("ALTER TABLE study_sessions ADD COLUMN course_id INTEGER")
        # 索引在迁移之后建，避免旧库缺列时 executescript 里的索引创建失败
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_completed ON tasks(completed_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_courses_week_start ON courses(week_start)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_task ON study_sessions(task_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_course ON study_sessions(course_id)")
    return target


# ============ 输入验证（纯函数，无副作用） ============

def validate_task(
    title: str,
    deadline: str | None = None,
    priority: str = "medium",
    description: str | None = None,
    status: str | None = None,
) -> str | None:
    """校验任务字段，返回 None 表示通过，否则返回中文错误说明。"""
    if not isinstance(title, str) or not title.strip():
        return "任务标题不能为空"
    if len(title.strip()) > 100:
        return "任务标题不能超过 100 个字符"
    if priority not in VALID_PRIORITIES:
        return f"优先级必须是 {', '.join(VALID_PRIORITIES)} 之一"
    if status is not None and status not in VALID_STATUSES:
        return f"状态必须是 {', '.join(VALID_STATUSES)} 之一"
    if description is not None and not isinstance(description, str):
        return "任务描述必须是文本"
    if deadline:
        if not isinstance(deadline, str):
            return "截止时间必须是文本"
        try:
            datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        except ValueError:
            return "截止时间格式应为 YYYY-MM-DDTHH:MM:SS"
    return None


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


# ============ 只读查询 ============

def query(sql: str, params=()) -> list[dict]:
    """只读查询；必须参数化。返回 list[dict]。"""
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def fetch_tasks(status: str | None = None) -> list[dict]:
    """查询任务，可按状态过滤；按截止时间升序（NULL 排最后）。"""
    where, params = "", ()
    if status is not None:
        where, params = "WHERE status = ?", (status,)
    return query(
        f"SELECT * FROM tasks {where} "
        "ORDER BY (deadline IS NULL), deadline, task_id",
        params,
    )


def get_task(task_id: int) -> dict | None:
    """按 ID 查询单个任务，不存在返回 None。"""
    rows = query("SELECT * FROM tasks WHERE task_id = ?", (task_id,))
    return rows[0] if rows else None


def week_start_of(value: date | str | None = None) -> str:
    """返回 value 所在周的星期一（YYYY-MM-DD）；默认今天。

    周切换统一以「周一为一周起点」计算，与 WEEKDAY_CN 的 1=星期一一致。
    """
    if value is None:
        value = date.today()
    if isinstance(value, str):
        value = date.fromisoformat(value)
    return (value - timedelta(days=value.weekday())).isoformat()


def week_parity_of(week_start: str, semester_start: str) -> str:
    """某周相对学期第一周的周次：第 1/3/5 周为单周，第 2/4/6 周为双周。"""
    current = date.fromisoformat(week_start) if isinstance(week_start, str) else week_start
    base = date.fromisoformat(semester_start) if isinstance(semester_start, str) else semester_start
    index = (current - base).days // 7
    return "odd" if index % 2 == 0 else "even"


def fetch_schedule(
    weekday: int | None = None,
    kind: str | None = None,
    week_start: str | None = None,
) -> list[dict]:
    """查询课程与日程，可按星期、kind、所属周过滤。

    week_start 为某周星期一时，返回「每周重复(week_start IS NULL) + 该周专属」，
    这样旧数据与真实周切换可以共存；不传则返回全部，保持旧行为兼容。
    设置学期第一周后，每周重复的条目还会按单双周过滤；指定具体周的条目
    只在那一周出现，不受单双周限制。所有调用方（首页、AI、建议）共用此口径。
    """
    clauses, params = [], []
    if weekday is not None:
        clauses.append("weekday = ?")
        params.append(weekday)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if week_start is not None:
        clauses.append("(week_start IS NULL OR week_start = ?)")
        params.append(week_start)
        anchor = get_setting(SEMESTER_START_KEY)
        if anchor:
            # 指定具体周的条目不受单双周限制；每周重复的条目按基准周过滤
            clauses.append(
                "(week_start = ? OR week_parity IS NULL OR week_parity = 'all' "
                "OR week_parity = ?)"
            )
            params.extend([week_start, week_parity_of(week_start, anchor)])
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    return query(
        f"SELECT * FROM courses {where} ORDER BY weekday, start_time, course_id",
        tuple(params),
    )


def get_schedule(course_id: int) -> dict | None:
    """按 ID 查询单条课程/日程；不存在返回 None。"""
    rows = query("SELECT * FROM courses WHERE course_id = ?", (course_id,))
    return rows[0] if rows else None


# ============ 日程校验（纯函数，无副作用） ============

def _validate_hhmm(value) -> str | None:
    """校验 'HH:MM' 文本（00:00-23:59），返回 None 表示通过。"""
    if not isinstance(value, str):
        return "时间必须是 HH:MM 文本"
    matched = re.fullmatch(r"(\d{1,2}):(\d{2})", value.strip())
    if not matched:
        return "时间格式应为 HH:MM（例如 19:00）"
    hour, minute = int(matched.group(1)), int(matched.group(2))
    if hour > 23 or minute > 59:
        return "时间无效：小时须 0-23、分钟须 0-59"
    return None


def validate_schedule(
    kind: str, name: str, weekday, start_time: str, end_time: str,
    location: str | None = None, note: str | None = None,
    week_start: str | None = None, week_parity: str = "all",
) -> str | None:
    """校验课程/日程字段，返回 None 表示通过，否则返回中文错误说明。"""
    if kind not in VALID_SCHEDULE_KINDS:
        return f"类型必须是 {', '.join(VALID_SCHEDULE_KINDS)} 之一"
    if week_parity not in VALID_WEEK_PARITIES:
        return f"周次必须是 {', '.join(VALID_WEEK_PARITIES)} 之一"
    if not isinstance(name, str) or not name.strip():
        return "名称不能为空"
    if len(name.strip()) > 100:
        return "名称不能超过 100 个字符"
    if isinstance(weekday, bool) or not isinstance(weekday, int) or not 1 <= weekday <= 7:
        return "星期必须是 1-7 的整数（1=星期一，7=星期日）"
    err = _validate_hhmm(start_time)
    if err:
        return "开始时间：" + err
    err = _validate_hhmm(end_time)
    if err:
        return "结束时间：" + err
    # 只允许同一天内 start < end；跨午夜课程第一版不支持，如实拒绝
    sh, sm = map(int, start_time.strip().split(":"))
    eh, em = map(int, end_time.strip().split(":"))
    if sh * 60 + sm >= eh * 60 + em:
        return "结束时间必须晚于开始时间（暂不支持跨午夜）"
    if location is not None and not isinstance(location, str):
        return "地点必须是文本"
    if note is not None and not isinstance(note, str):
        return "备注必须是文本"
    if week_start is not None:
        if not isinstance(week_start, str):
            return "所属周必须是 YYYY-MM-DD 文本"
        try:
            parsed = date.fromisoformat(week_start)
        except ValueError:
            return "所属周格式应为 YYYY-MM-DD（周一日期）"
        if parsed.weekday() != 0:
            return "所属周必须是星期一"
    return None


# ============ 写操作（已实现） ============

def execute(sql: str, params=()) -> dict:
    """通用写操作；必须参数化。返回 lastrowid / rowcount。"""
    with connect() as conn:
        cur = conn.execute(sql, params)
        return {"lastrowid": cur.lastrowid, "rowcount": cur.rowcount}


def insert_task(
    title: str,
    deadline: str | None = None,
    priority: str = "medium",
    description: str | None = None,
) -> dict:
    """创建任务，返回含真实 task_id 的完整行；验证失败抛 ValueError。"""
    error = validate_task(title, deadline, priority, description)
    if error:
        raise ValueError(error)
    cur = execute(
        "INSERT INTO tasks (title, description, deadline, priority, status, created_at) "
        "VALUES (?, ?, ?, ?, 'todo', ?)",
        (title.strip(), description, deadline, priority, _now()),
    )
    row = get_task(cur["lastrowid"])
    assert row is not None
    return row


def update_task_by_id(task_id: int, changes: dict) -> dict | None:
    """按白名单更新任务字段；不存在返回 None；验证失败抛 ValueError。

    字段名来自固定白名单，值全部参数化，杜绝 SQL 注入。
    """
    if not isinstance(task_id, int) or task_id <= 0:
        raise ValueError("任务 ID 无效")
    if not changes:
        raise ValueError("没有需要更新的字段")

    unknown = set(changes) - set(TASK_UPDATABLE_FIELDS)
    if unknown:
        raise ValueError("不允许更新字段：" + ", ".join(sorted(unknown)))

    # 合并当前值做整体校验（例如只改标题时也要保证原截止时间合法）
    current = get_task(task_id)
    if current is None:
        return None
    merged = {k: current[k] for k in TASK_UPDATABLE_FIELDS}
    merged.update(changes)
    error = validate_task(
        merged["title"], merged["deadline"], merged["priority"],
        merged["description"], merged["status"],
    )
    if error:
        raise ValueError(error)

    # 完成时间由状态变化自动维护，不接受外部直接写 completed_at。
    fields = list(changes)
    values = [changes[name] for name in fields]
    if "status" in changes:
        if changes["status"] == "done" and current["status"] != "done":
            fields.append("completed_at")
            values.append(_now())
        elif changes["status"] == "todo":
            fields.append("completed_at")
            values.append(None)
    assignments = ", ".join(f"{name} = ?" for name in fields)
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE tasks SET {assignments} WHERE task_id = ?", values + [task_id]
        )
        if cur.rowcount == 0:
            return None
    return get_task(task_id)


def mark_task_done(task_id: int, done: bool = True) -> dict | None:
    """标记任务完成 / 重新打开，等价于 update_task_by_id 的状态更新。"""
    return update_task_by_id(task_id, {"status": "done" if done else "todo"})


def delete_task(task_id: int) -> bool:
    """按 ID 删除任务，返回是否真的删掉了一行。"""
    if not isinstance(task_id, int) or task_id <= 0:
        raise ValueError("任务 ID 无效")
    return execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))["rowcount"] > 0


# ============ 课程与日程写操作 ============

def insert_schedule(
    name: str, weekday: int, start_time: str, end_time: str,
    kind: str = "course", location: str | None = None, note: str | None = None,
    week_start: str | None = None, week_parity: str = "all",
) -> dict:
    """创建课程/日程/考试，返回含真实 course_id 的完整行；校验失败抛 ValueError。

    week_start=None 表示每周重复；传入某周星期一表示仅该周生效。
    week_parity 为 odd/even 时，若尚未设置学期第一周，自动以 week_start 或本周为基准。
    """
    error = validate_schedule(
        kind, name, weekday, start_time, end_time, location, note, week_start,
        week_parity,
    )
    if error:
        raise ValueError(error)
    if week_parity != "all":
        set_semester_start_if_absent(week_start or week_start_of())
    cur = execute(
        "INSERT INTO courses "
        "(kind, name, weekday, start_time, end_time, location, note, week_start, week_parity) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            kind, name.strip(), weekday, start_time.strip(), end_time.strip(),
            location, note, week_start, week_parity,
        ),
    )
    row = get_schedule(cur["lastrowid"])
    assert row is not None
    return row


def update_schedule_by_id(course_id: int, changes: dict) -> dict | None:
    """按白名单更新课程/日程字段；不存在返回 None；校验失败抛 ValueError。"""
    if isinstance(course_id, bool) or not isinstance(course_id, int) or course_id <= 0:
        raise ValueError("日程 ID 无效")
    if not changes:
        raise ValueError("没有需要更新的字段")
    unknown = set(changes) - set(SCHEDULE_UPDATABLE_FIELDS)
    if unknown:
        raise ValueError("不允许更新字段：" + ", ".join(sorted(unknown)))

    current = get_schedule(course_id)
    if current is None:
        return None
    merged = {k: current[k] for k in SCHEDULE_UPDATABLE_FIELDS}
    merged.update(changes)
    error = validate_schedule(
        merged["kind"], merged["name"], merged["weekday"],
        merged["start_time"], merged["end_time"], merged["location"], merged["note"],
        merged["week_start"], merged["week_parity"],
    )
    if error:
        raise ValueError(error)
    if merged["week_parity"] != "all":
        set_semester_start_if_absent(
            merged["week_start"] or current.get("week_start") or week_start_of()
        )

    fields = list(changes)
    values = [changes[name] for name in fields]
    if "name" in changes:
        values[fields.index("name")] = changes["name"].strip()
    for key in ("start_time", "end_time"):
        if key in changes:
            values[fields.index(key)] = changes[key].strip()
    assignments = ", ".join(f"{name} = ?" for name in fields)
    with connect() as conn:
        cur = conn.execute(
            f"UPDATE courses SET {assignments} WHERE course_id = ?", values + [course_id]
        )
        if cur.rowcount == 0:
            return None
    return get_schedule(course_id)


def delete_schedule(course_id: int) -> bool:
    """按 ID 删除课程/日程，返回是否真的删掉一行。"""
    if isinstance(course_id, bool) or not isinstance(course_id, int) or course_id <= 0:
        raise ValueError("日程 ID 无效")
    return execute("DELETE FROM courses WHERE course_id = ?", (course_id,))["rowcount"] > 0


# ============ 对话历史 ============

def insert_chat_message(
    role: str, content: str, kind: str = "text", intent: str | None = None
) -> dict:
    """保存一条对话消息，返回含真实 id 的完整行。"""
    if role not in ("user", "assistant"):
        raise ValueError("role 必须是 user 或 assistant")
    if kind not in ("text", "task_draft"):
        raise ValueError("kind 必须是 text 或 task_draft")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("消息内容不能为空")
    cur = execute(
        "INSERT INTO chat_messages (role, content, kind, intent, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (role, content, kind, intent, _now()),
    )
    rows = query("SELECT * FROM chat_messages WHERE id = ?", (cur["lastrowid"],))
    return rows[0]


def fetch_chat_messages(limit: int | None = 200) -> list[dict]:
    """按时间顺序读取对话历史；limit 默认 200 条防止无限增长。"""
    if limit is None:
        return query("SELECT * FROM chat_messages ORDER BY id")
    return query("SELECT * FROM chat_messages ORDER BY id DESC LIMIT ?", (limit,))[::-1]


def clear_chat_messages() -> int:
    """清空对话历史，返回删除条数。"""
    return execute("DELETE FROM chat_messages")["rowcount"]


# ============ 学习记录（真实学习时长，用户主动录入） ============

def validate_study_session(
    minutes, studied_at: str | None = None, subject: str | None = None
) -> str | None:
    """校验学习记录字段，返回 None 表示通过。"""
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
        return "学习时长必须是正整数分钟"
    if minutes > 24 * 60:
        return "单次学习时长不能超过 1440 分钟"
    if studied_at is not None:
        if not isinstance(studied_at, str):
            return "学习日期必须是 YYYY-MM-DD"
        try:
            datetime.strptime(studied_at, "%Y-%m-%d")
        except ValueError:
            return "学习日期格式应为 YYYY-MM-DD"
    if subject is not None and not isinstance(subject, str):
        return "科目必须是文本"
    return None


def insert_study_session(
    minutes: int, studied_at: str, subject: str | None = None, note: str | None = None,
    task_id: int | None = None, course_id: int | None = None,
) -> dict:
    """录入一条真实学习记录，可关联任务/课程；返回含真实 id 的完整行。"""
    error = validate_study_session(minutes, studied_at, subject)
    if error:
        raise ValueError(error)
    with connect() as conn:
        if task_id is not None and conn.execute(
            "SELECT 1 FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone() is None:
            raise ValueError("关联的任务不存在")
        if course_id is not None and conn.execute(
            "SELECT 1 FROM courses WHERE course_id = ?", (course_id,)
        ).fetchone() is None:
            raise ValueError("关联的课程不存在")
        cur = conn.execute(
            "INSERT INTO study_sessions "
            "(minutes, studied_at, subject, note, created_at, task_id, course_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (minutes, studied_at, subject, note, _now(), task_id, course_id),
        )
        return dict(conn.execute(
            "SELECT * FROM study_sessions WHERE id = ?", (cur.lastrowid,)
        ).fetchone())


def fetch_study_sessions(
    date_from: str | None = None, date_to: str | None = None
) -> list[dict]:
    """查询学习记录，可按 studied_at 区间过滤（含两端），按日期升序。"""
    clauses, params = [], []
    if date_from:
        clauses.append("studied_at >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("studied_at <= ?")
        params.append(date_to)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    return query(
        f"SELECT * FROM study_sessions {where} ORDER BY studied_at, id", tuple(params)
    )


def delete_study_session(session_id: int) -> bool:
    """按 ID 删除学习记录，返回是否真删掉一行。"""
    if not isinstance(session_id, int) or session_id <= 0:
        raise ValueError("记录 ID 无效")
    return execute("DELETE FROM study_sessions WHERE id = ?", (session_id,))["rowcount"] > 0


# ============ 学习计时器（真实计时，结束才落库） ============

def _timer_row(conn) -> dict | None:
    row = conn.execute("SELECT * FROM study_timer WHERE id = 1").fetchone()
    return dict(row) if row else None


def _elapsed_seconds(timer: dict, now: datetime) -> int:
    """已累计秒数 = 暂停前累计 + 当前 running 段已走时间（不提前落库）。"""
    total = int(timer.get("accumulated_seconds") or 0)
    if timer.get("status") == "running" and timer.get("started_at"):
        start = datetime.fromisoformat(timer["started_at"])
        total += max(0, int((now - start).total_seconds()))
    return total


def _validate_timer_target(conn, task_id, course_id) -> None:
    if task_id is not None:
        if isinstance(task_id, bool) or not isinstance(task_id, int) or task_id <= 0:
            raise ValueError("关联任务无效")
        if conn.execute("SELECT 1 FROM tasks WHERE task_id = ?", (task_id,)).fetchone() is None:
            raise ValueError("关联的任务不存在")
    if course_id is not None:
        if isinstance(course_id, bool) or not isinstance(course_id, int) or course_id <= 0:
            raise ValueError("关联课程无效")
        if conn.execute("SELECT 1 FROM courses WHERE course_id = ?", (course_id,)).fetchone() is None:
            raise ValueError("关联的课程不存在")


def get_study_timer(now: datetime | None = None) -> dict | None:
    """读取当前计时器；idle 或无记录返回 None。elapsed_seconds 为实时估算值。"""
    now = now or datetime.now()
    with connect() as conn:
        timer = _timer_row(conn)
    if not timer or timer["status"] == "idle":
        return None
    timer["elapsed_seconds"] = _elapsed_seconds(timer, now)
    return timer


def start_study_timer(
    task_id: int | None = None, course_id: int | None = None,
    subject: str | None = None, note: str | None = None,
    now: datetime | None = None,
) -> dict:
    """开始一段学习计时；已有进行中/暂停的计时器时拒绝，避免重复计时。"""
    now = now or datetime.now()
    if subject is not None and not isinstance(subject, str):
        raise ValueError("科目必须是文本")
    with connect() as conn:
        timer = _timer_row(conn)
        if timer and timer["status"] != "idle":
            raise ValueError("已有学习计时在进行，请先结束或放弃")
        _validate_timer_target(conn, task_id, course_id)
        conn.execute(
            "INSERT INTO study_timer "
            "(id, status, started_at, accumulated_seconds, task_id, course_id, subject, note, updated_at) "
            "VALUES (1, 'running', ?, 0, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET status='running', started_at=excluded.started_at, "
            "accumulated_seconds=0, task_id=excluded.task_id, course_id=excluded.course_id, "
            "subject=excluded.subject, note=excluded.note, updated_at=excluded.updated_at",
            (now.isoformat(timespec="seconds"), task_id, course_id, subject or None, note or None,
             now.isoformat(timespec="seconds")),
        )
        return dict(conn.execute("SELECT * FROM study_timer WHERE id = 1").fetchone())


def pause_study_timer(now: datetime | None = None) -> dict:
    """暂停计时，把当前段真实秒数并入累计值。"""
    now = now or datetime.now()
    with connect() as conn:
        timer = _timer_row(conn)
        if not timer or timer["status"] != "running":
            raise ValueError("当前没有正在计时的学习")
        acc = _elapsed_seconds(timer, now)
        conn.execute(
            "UPDATE study_timer SET status='paused', started_at=NULL, "
            "accumulated_seconds=?, updated_at=? WHERE id = 1",
            (acc, now.isoformat(timespec="seconds")),
        )
        return dict(conn.execute("SELECT * FROM study_timer WHERE id = 1").fetchone())


def resume_study_timer(now: datetime | None = None) -> dict:
    """继续已暂停的计时。"""
    now = now or datetime.now()
    with connect() as conn:
        timer = _timer_row(conn)
        if not timer or timer["status"] != "paused":
            raise ValueError("当前没有已暂停的学习计时")
        conn.execute(
            "UPDATE study_timer SET status='running', started_at=?, updated_at=? WHERE id = 1",
            (now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds")),
        )
        return dict(conn.execute("SELECT * FROM study_timer WHERE id = 1").fetchone())


def _reset_timer(conn, now: datetime) -> None:
    conn.execute(
        "UPDATE study_timer SET status='idle', started_at=NULL, accumulated_seconds=0, "
        "task_id=NULL, course_id=NULL, subject=NULL, note=NULL, updated_at=? WHERE id = 1",
        (now.isoformat(timespec="seconds"),),
    )


def stop_study_timer(now: datetime | None = None) -> dict:
    """结束计时并生成真实学习记录。不足 1 分钟如实丢弃，不补 1 分钟。"""
    now = now or datetime.now()
    with connect() as conn:
        timer = _timer_row(conn)
        if not timer or timer["status"] == "idle":
            raise ValueError("当前没有学习计时")
        total_seconds = _elapsed_seconds(timer, now)
        minutes = total_seconds // 60
        result = {"seconds": total_seconds, "minutes": minutes, "session": None, "discarded": minutes < 1}
        if minutes >= 1:
            cur = conn.execute(
                "INSERT INTO study_sessions "
                "(minutes, studied_at, subject, note, created_at, task_id, course_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (minutes, now.date().isoformat(), timer.get("subject"), timer.get("note"),
                 now.isoformat(timespec="seconds"), timer.get("task_id"), timer.get("course_id")),
            )
            result["session"] = dict(conn.execute(
                "SELECT * FROM study_sessions WHERE id = ?", (cur.lastrowid,)
            ).fetchone())
        _reset_timer(conn, now)
        return result


def cancel_study_timer(now: datetime | None = None) -> bool:
    """放弃当前计时，不生成任何学习记录。"""
    now = now or datetime.now()
    with connect() as conn:
        timer = _timer_row(conn)
        if not timer or timer["status"] == "idle":
            return False
        _reset_timer(conn, now)
        return True


# ============ 用户设置（学习目标、单双周基准） ============

ALLOWED_SETTING_KEYS = ("weekly_study_goal_minutes", SEMESTER_START_KEY)


def get_setting(key: str, default: str | None = None) -> str | None:
    """读取白名单设置；未设置时返回 default。"""
    if key not in ALLOWED_SETTING_KEYS:
        raise ValueError("不支持的设置项")
    rows = query("SELECT value FROM app_settings WHERE key = ?", (key,))
    return rows[0]["value"] if rows else default


def set_setting(key: str, value: str | int | None) -> None:
    """写入白名单设置；value=None 表示删除该项。

    学习目标只接受 0-100000 的整数；学期第一周只接受 YYYY-MM-DD 的星期一。
    """
    if key not in ALLOWED_SETTING_KEYS:
        raise ValueError("不支持的设置项")
    if value is None:
        execute("DELETE FROM app_settings WHERE key = ?", (key,))
        return
    text = str(value)
    if key == SEMESTER_START_KEY:
        try:
            parsed = date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("学期第一周格式应为 YYYY-MM-DD（星期一）") from exc
        if parsed.weekday() != 0:
            raise ValueError("学期第一周必须是星期一")
    elif not text.isdigit() or int(text) > 100000:
        raise ValueError("设置值必须是 0 至 100000 的整数")
    execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, text),
    )


def get_semester_start() -> str | None:
    """读取学期第一周（YYYY-MM-DD 星期一）；未设置返回 None。"""
    return get_setting(SEMESTER_START_KEY)


def set_semester_start(value: str) -> None:
    """设置学期第一周；自动归一到那一周的星期一。"""
    try:
        parsed = date.fromisoformat(value) if isinstance(value, str) else value
    except (ValueError, TypeError) as exc:
        raise ValueError("学期第一周格式应为 YYYY-MM-DD（星期一）") from exc
    set_setting(SEMESTER_START_KEY, week_start_of(parsed))


def set_semester_start_if_absent(value: str) -> None:
    """首次出现单双周条目时自动建立基准，避免「设了却不生效」。"""
    if get_semester_start() is None:
        set_semester_start(value)


# ============ 导出与备份 ============

def export_json() -> str:
    """导出全部业务表为可读 JSON 字符串（完整备份见 services/data_transfer.py）。"""
    from services.data_transfer import build_snapshot

    return json.dumps(build_snapshot(), ensure_ascii=False, indent=2)


def backup_db(dest: str | Path | None = None) -> str:
    """用 sqlite3.Connection.backup 复制数据库，避免直接 copy 造成不一致。"""
    target = Path(dest) if dest else DB_PATH.with_suffix(".db.bak")
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB_PATH) as source, sqlite3.connect(target) as destination:
        source.backup(destination)
    return str(target)
