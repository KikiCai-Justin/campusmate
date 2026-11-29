"""数据导出与导入：在本地与云端之间迁移真实业务数据。

设计原则：
- 白名单：只处理业务数据表，绝不触碰 .env / secrets / API Key。
- 可读：data.json 是明文 JSON，用户可自行审查后再导入。
- 可校验：manifest 带 SHA256，传输损坏或人为篡改会被拒绝。
- 不伪造：导出时把「运行中」计时器冻结为暂停并结算已走秒数，
  避免导入后把传输/上传时间也算进学习时长。
- 事务安全：导入前完整校验，写入失败时由 db.connect() 整体回滚。
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import date, datetime
from pathlib import Path

from database import db

BUNDLE_VERSION = 1
MANIFEST_NAME = "manifest.json"
DATA_NAME = "data.json"
README_NAME = "README.txt"
MAX_BUNDLE_BYTES = 20 * 1024 * 1024
MAX_FILE_BYTES = 20 * 1024 * 1024

# 白名单：只迁移业务数据，不包含任何配置、密钥或缓存。
TABLES = (
    "tasks", "courses", "chat_messages", "study_sessions", "study_timer", "app_settings",
)

# 导出列（与 schema.sql 对齐）；旧库缺列时以实际列为准，由 _table_columns 取交集。
TABLE_COLUMNS = {
    "tasks": (
        "task_id", "title", "description", "deadline", "priority", "status",
        "created_at", "completed_at",
    ),
    "courses": (
        "course_id", "kind", "name", "weekday", "start_time", "end_time",
        "location", "note", "week_start", "week_parity",
    ),
    "chat_messages": ("id", "role", "content", "kind", "intent", "created_at"),
    "study_sessions": (
        "id", "minutes", "studied_at", "subject", "note", "created_at", "task_id", "course_id",
    ),
    "study_timer": (
        "id", "status", "started_at", "accumulated_seconds", "task_id", "course_id",
        "subject", "note", "updated_at",
    ),
    "app_settings": ("key", "value"),
}

_PRIMARY_KEY = {
    "tasks": "task_id",
    "courses": "course_id",
    "chat_messages": "id",
    "study_sessions": "id",
    "study_timer": "id",
    "app_settings": "key",
}

_README = (
    "CampusMate 数据备份包\n"
    "====================\n\n"
    "manifest.json  校验信息（版本、导出时间、各表条数、SHA256）\n"
    "data.json      全部业务数据（明文，可在导入前自行查看）\n\n"
    "本包只包含应用业务数据，不含 API Key、环境变量或任何密钥文件。\n"
    "但对话记录属于个人隐私，请妥善保管，不要公开发布。\n\n"
    "导入方式：打开 CampusMate →「数据管理」→ 上传此文件 → 确认导入。\n"
    "注意：Streamlit Cloud 重新部署后数据库会清空，导入的数据不会永久保留。\n"
)


# ============ 导出 ============

def _table_columns(conn, table: str) -> list[str]:
    """返回表中真实存在且属于白名单的列，兼容旧库缺列。"""
    actual = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    return [name for name in TABLE_COLUMNS[table] if name in actual]


def _to_naive(value: datetime) -> datetime:
    """带时区的时间转为本地无时区时间，避免相减时报类型错误。"""
    if value.tzinfo is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


def build_snapshot(now: datetime | None = None) -> dict:
    """读取全部业务表快照，并把运行中的计时器冻结为暂停状态。"""
    now = now or datetime.now()
    with db.connect() as conn:
        tables: dict[str, list[dict]] = {}
        for table in TABLES:
            columns = _table_columns(conn, table)
            rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall()
            tables[table] = [dict(row) for row in rows]

    # 冻结计时器：running 段的真实秒数在导出时刻结算，之后状态改为 paused。
    for timer in tables["study_timer"]:
        if timer.get("status") == "running" and timer.get("started_at"):
            try:
                started = _to_naive(datetime.fromisoformat(timer["started_at"]))
            except (TypeError, ValueError):
                # 时间异常时不猜秒数：只冻结状态，不改动累计值。
                timer["status"] = "paused"
                timer["started_at"] = None
                continue
            elapsed = max(0, int((_to_naive(now) - started).total_seconds()))
            timer["accumulated_seconds"] = int(timer.get("accumulated_seconds") or 0) + elapsed
            timer["status"] = "paused"
            timer["started_at"] = None
            timer["updated_at"] = now.isoformat(timespec="seconds")

    return {
        "app": "CampusMate",
        "bundle_version": BUNDLE_VERSION,
        "exported_at": now.isoformat(timespec="seconds"),
        "tables": tables,
    }


def _build_manifest(snapshot: dict) -> tuple[dict, bytes]:
    payload = json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    manifest = {
        "app": "CampusMate",
        "bundle_version": BUNDLE_VERSION,
        "exported_at": snapshot["exported_at"],
        "sha256": hashlib.sha256(payload).hexdigest(),
        "tables": {name: len(snapshot["tables"][name]) for name in TABLES},
        "note": "仅含业务数据，不含 API Key / 环境变量 / 密钥文件",
    }
    return manifest, payload


def create_bundle_bytes(snapshot: dict | None = None) -> tuple[bytes, str]:
    """生成 zip 字节与推荐文件名，供网页下载按钮直接使用。"""
    snapshot = snapshot if snapshot is not None else build_snapshot()
    manifest, payload = _build_manifest(snapshot)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
        archive.writestr(DATA_NAME, payload)
        archive.writestr(README_NAME, _README)
    filename = f"campusmate_backup_{datetime.now():%Y%m%d_%H%M%S}.zip"
    return buffer.getvalue(), filename


def create_bundle(dest: str | Path | None = None) -> Path:
    """把数据包写到磁盘，返回文件路径；默认写在当前目录。"""
    raw, filename = create_bundle_bytes()
    target = Path(dest) if dest else Path.cwd() / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(raw)
    return target


# ============ 解析与校验 ============

def _is_positive_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_optional_text(value) -> bool:
    return value is None or isinstance(value, str)


def _validate_row(table: str, row: dict) -> str | None:
    """逐行校验字段，返回中文错误说明或 None。"""
    unknown = set(row) - set(TABLE_COLUMNS[table])
    if unknown:
        return "未知字段：" + ", ".join(sorted(unknown))

    if table != "app_settings":
        pk = _PRIMARY_KEY[table]
        if not _is_positive_int(row.get(pk)):
            return f"{pk} 必须是正整数"

    if table == "tasks":
        return db.validate_task(
            row.get("title"), row.get("deadline"), row.get("priority", "medium"),
            row.get("description"), row.get("status"),
        )
    if table == "courses":
        # 旧备份包没有 week_parity，按「每周」兼容，保证老数据能导入新库
        return db.validate_schedule(
            row.get("kind"), row.get("name"), row.get("weekday"),
            row.get("start_time"), row.get("end_time"), row.get("location"),
            row.get("note"), row.get("week_start"),
            row.get("week_parity") or "all",
        )
    if table == "chat_messages":
        if row.get("role") not in ("user", "assistant"):
            return "role 必须是 user 或 assistant"
        if row.get("kind") not in ("text", "task_draft"):
            return "kind 必须是 text 或 task_draft"
        if not isinstance(row.get("content"), str) or not row["content"].strip():
            return "消息内容不能为空"
        if not _is_optional_text(row.get("intent")):
            return "intent 必须是文本或空"
        if not isinstance(row.get("created_at"), str):
            return "created_at 必须是文本"
        return None
    if table == "study_sessions":
        error = db.validate_study_session(
            row.get("minutes"), row.get("studied_at"), row.get("subject")
        )
        if error:
            return error
        if not _is_optional_text(row.get("note")):
            return "备注必须是文本或空"
        if not isinstance(row.get("created_at"), str):
            return "created_at 必须是文本"
        for key in ("task_id", "course_id"):
            value = row.get(key)
            if value is not None and not _is_positive_int(value):
                return f"{key} 必须是正整数或空"
        return None
    if table == "study_timer":
        if row.get("id") != 1:
            return "计时器 id 必须为 1"
        if row.get("status") not in ("idle", "running", "paused"):
            return "计时器状态无效"
        acc = row.get("accumulated_seconds")
        if isinstance(acc, bool) or not isinstance(acc, int) or acc < 0:
            return "累计秒数必须是非负整数"
        for key in ("task_id", "course_id"):
            value = row.get(key)
            if value is not None and not _is_positive_int(value):
                return f"{key} 必须是正整数或空"
        for key in ("subject", "note", "started_at", "updated_at"):
            if not _is_optional_text(row.get(key)):
                return f"{key} 必须是文本或空"
        return None
    if table == "app_settings":
        key, value = row.get("key"), row.get("value")
        if key not in db.ALLOWED_SETTING_KEYS:
            return "不支持的设置项：" + str(key)
        if not isinstance(value, str):
            return "设置值必须是文本"
        if key == db.SEMESTER_START_KEY:
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                return "学期第一周格式应为 YYYY-MM-DD（星期一）"
            return None if parsed.weekday() == 0 else "学期第一周必须是星期一"
        if not value.isdigit() or int(value) > 100000:
            return "设置值必须是 0 至 100000 的整数"
        return None
    return "未知数据表：" + table


def _validate_snapshot(tables: dict) -> str | None:
    """校验整份数据，包括表结构与外键关联一致性。"""
    if set(tables) != set(TABLES):
        return "数据包包含的数据表与当前版本不一致"
    for table in TABLES:
        rows = tables[table]
        if not isinstance(rows, list):
            return f"数据表 {table} 格式错误"
        for index, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                return f"{table} 第 {index} 条记录格式错误"
            error = _validate_row(table, row)
            if error:
                return f"{table} 第 {index} 条：{error}"

    task_ids = {row["task_id"] for row in tables["tasks"]}
    course_ids = {row["course_id"] for row in tables["courses"]}
    for index, row in enumerate(tables["study_sessions"], 1):
        if row.get("task_id") is not None and row["task_id"] not in task_ids:
            return f"学习记录第 {index} 条关联的任务不存在"
        if row.get("course_id") is not None and row["course_id"] not in course_ids:
            return f"学习记录第 {index} 条关联的课程不存在"
    for timer in tables["study_timer"]:
        if timer.get("task_id") is not None and timer["task_id"] not in task_ids:
            return "学习计时器关联的任务不存在"
        if timer.get("course_id") is not None and timer["course_id"] not in course_ids:
            return "学习计时器关联的课程不存在"
    return None


def read_bundle(raw: bytes) -> dict:
    """解析并校验 zip，返回快照 dict；任何异常都转成中文 ValueError。"""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ValueError("压缩包内容为空")
    raw = bytes(raw)
    if len(raw) > MAX_BUNDLE_BYTES:
        raise ValueError("压缩包超过 20 MB，已拒绝")

    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = archive.namelist()
            if set(names) != {MANIFEST_NAME, DATA_NAME, README_NAME}:
                raise ValueError("压缩包内文件不符合 CampusMate 备份格式")
            for name in names:
                if name.startswith("/") or "\\" in name or ".." in Path(name).parts:
                    raise ValueError("压缩包包含非法路径，已拒绝")
                if archive.getinfo(name).file_size > MAX_FILE_BYTES:
                    raise ValueError("压缩包内单个文件超过 20 MB，已拒绝")
            manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
            payload = archive.read(DATA_NAME)
    except zipfile.BadZipFile as exc:
        raise ValueError("不是有效的 zip 压缩包") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("备份文件内容损坏或不是合法 JSON") from exc

    if not isinstance(manifest, dict):
        raise ValueError("校验信息格式错误")
    if manifest.get("app") != "CampusMate":
        raise ValueError("这不是 CampusMate 数据备份包")
    if manifest.get("bundle_version") != BUNDLE_VERSION:
        raise ValueError(
            f"备份包版本不兼容（当前支持版本 {BUNDLE_VERSION}）"
        )
    expected = manifest.get("sha256")
    if not isinstance(expected, str) or hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("SHA256 校验失败：文件可能已损坏或被修改")

    try:
        snapshot = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("数据文件内容损坏或不是合法 JSON") from exc
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("tables"), dict):
        raise ValueError("数据文件结构错误")
    error = _validate_snapshot(snapshot["tables"])
    if error:
        raise ValueError(error)
    return snapshot


def preview_bundle(raw: bytes) -> dict:
    """只读取校验信息供界面预览，不写入数据库。"""
    snapshot = read_bundle(raw)
    return {
        "exported_at": snapshot["exported_at"],
        "tables": {table: len(snapshot["tables"][table]) for table in TABLES},
        "total": sum(len(snapshot["tables"][table]) for table in TABLES),
    }


# ============ 导入 ============

def import_snapshot(snapshot: dict, mode: str = "replace") -> dict:
    """把已校验的快照 dict 写入当前数据库（云端同步与 zip 导入共用）。

    mode='replace'：先清空业务表再按原主键导入，适合云端空库恢复。
    mode='merge'：只补入当前库不存在的记录，已有记录保持不变。
    调用方负责校验快照内容；本函数只做模式校验与事务写入。
    """
    if mode not in ("replace", "merge"):
        raise ValueError("导入模式必须是 replace 或 merge")
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("tables"), dict):
        raise ValueError("快照结构错误")
    tables = snapshot["tables"]
    error = _validate_snapshot(tables)
    if error:
        raise ValueError(error)

    with db.connect() as conn:
        if mode == "replace":
            for table in TABLES:
                conn.execute(f"DELETE FROM {table}")

        inserted: dict[str, int] = {}
        skipped: dict[str, int] = {}
        for table in TABLES:
            rows = tables[table]
            pk = _PRIMARY_KEY[table]
            added = 0
            ignored = 0
            for row in rows:
                if mode == "merge":
                    exists = conn.execute(
                        f"SELECT 1 FROM {table} WHERE {pk} = ?", (row[pk],)
                    ).fetchone()
                    if exists:
                        ignored += 1
                        continue
                columns = list(row)
                placeholders = ", ".join("?" for _ in columns)
                conn.execute(
                    f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
                    tuple(row[name] for name in columns),
                )
                added += 1
            inserted[table] = added
            skipped[table] = ignored

    return {
        "mode": mode,
        "exported_at": snapshot.get("exported_at", ""),
        "inserted": inserted,
        "skipped": skipped,
        "total_inserted": sum(inserted.values()),
    }


def import_bundle(raw: bytes, mode: str = "replace") -> dict:
    """把 zip 数据包写入当前数据库（薄封装：解析校验后转调 import_snapshot）。

    签名与返回值保持不变，供 data_center.py 和既有测试继续使用。
    """
    snapshot = read_bundle(raw)
    return import_snapshot(snapshot, mode=mode)
