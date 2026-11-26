"""数据层：连接管理、建表与迁移、参数化 CRUD、输入验证。

设计约定：
- 所有 SQL 参数化，禁止字符串拼接用户输入。
- 时间统一 ISO8601 TEXT：'YYYY-MM-DDTHH:MM:SS'；created_at 用本地时间。
- 写操作统一走 connect() 上下文，自动 commit / rollback。
- 验证在数据层完成，网页层和脚本调用共享同一套规则。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "campusmate.db"
SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

# 白名单：update_task_by_id 只允许更新这些字段，防止任意列被写。
TASK_UPDATABLE_FIELDS = ("title", "description", "deadline", "priority", "status")
VALID_PRIORITIES = ("low", "medium", "high")
VALID_STATUSES = ("todo", "done")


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
        # 索引在迁移之后建，避免旧库缺列时 executescript 里的索引创建失败
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_completed ON tasks(completed_at)")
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


def fetch_schedule(weekday: int | None = None, kind: str | None = None) -> list[dict]:
    """查询课程与日程，可按星期(1-7)与 kind(course/event)过滤。"""
    clauses, params = [], []
    if weekday is not None:
        clauses.append("weekday = ?")
        params.append(weekday)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    return query(
        f"SELECT * FROM courses {where} ORDER BY weekday, start_time, course_id",
        tuple(params),
    )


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
    minutes: int, studied_at: str, subject: str | None = None, note: str | None = None
) -> dict:
    """录入一条真实学习记录，返回含真实 id 的完整行；校验失败抛 ValueError。"""
    error = validate_study_session(minutes, studied_at, subject)
    if error:
        raise ValueError(error)
    cur = execute(
        "INSERT INTO study_sessions (minutes, studied_at, subject, note, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (minutes, studied_at, subject, note, _now()),
    )
    rows = query("SELECT * FROM study_sessions WHERE id = ?", (cur["lastrowid"],))
    return rows[0]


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


# ============ 导出与备份（TODO，保持骨架） ============

def export_json() -> str:
    """导出两张表为 JSON 字符串（防数据锁死）。TODO"""
    raise NotImplementedError


def backup_db(dest: str | Path | None = None) -> str:
    """用 sqlite3.Connection.backup 复制数据库，避免直接 copy 不一致。TODO"""
    raise NotImplementedError
