"""云端同步编排：本地临时 SQLite ⇄ GitHub 私有仓库 JSON。

设计原则：
- 只有已登录的云端用户才走同步；本地模式本模块不会被调用。
- 脏检查用「规范化快照摘要」：对将要上传的数据做哈希，行序无关，
  且排除 exported_at 与计时器在时间中的漂移，避免误判。
- 拉取失败绝不建立空数据会话，更不会把空库写回云端。
- 推送前比对远端 digest 是否仍等于 baseline；偏离则如实拒绝覆盖。
- push_if_dirty() 内部吞掉所有异常，绝不中断 Streamlit 的 rerun。
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import datetime
from pathlib import Path

from database import db
from services import cloud_auth, data_transfer as dt, github_store as gs

BASELINE_DIGEST = "_cm_baseline_digest"
BASELINE_SHA = "_cm_baseline_sha"
PUSH_BLOCKED = "_cm_push_blocked"


class SyncError(Exception):
    """同步失败（已脱敏，可直接展示给用户）。"""


def _session():
    import streamlit as st

    return st.session_state


def attach_user_db(key: str) -> Path:
    """把 db.DB_PATH 指向该用户的隔离临时库并建表，返回路径。"""
    if not key or ".." in key or "/" in key or "\\" in key:
        raise SyncError("用户标识不合法")
    root = Path(tempfile.gettempdir()) / "campusmate-cloud" / key
    target = root / "campusmate.db"
    db.DB_PATH = target
    db.init_db(target)
    return target


def _canonical_tables() -> dict[str, list[dict]]:
    """从当前库读原始表数据并按规范化 JSON 排序，供摘要与上传共用。"""
    with db.connect() as conn:
        tables: dict[str, list[dict]] = {}
        for table in dt.TABLES:
            columns = dt._table_columns(conn, table)
            rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table}").fetchall()
            normalized = [dict(row) for row in rows]
            normalized.sort(key=lambda row: json.dumps(
                row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
            ))
            tables[table] = normalized
    return tables


def compute_db_digest(tables: dict | None = None) -> str:
    """计算业务数据的稳定摘要；不含 exported_at，行序无关。"""
    tables = tables if tables is not None else _canonical_tables()
    payload = json.dumps(
        {name: tables[name] for name in dt.TABLES},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def record_digest(record: dict) -> str:
    """计算云端账号记录里 data 表的摘要，与本地 compute_db_digest 对齐。"""
    tables = (record.get("data") or {}).get("tables")
    if not isinstance(tables, dict):
        raise SyncError("云端数据格式错误")
    return compute_db_digest(tables)


def build_record(username: str, tables: dict | None = None) -> dict:
    """组装要写入 GitHub 的用户记录。"""
    from services import cloud_auth as ca

    tables = tables if tables is not None else _canonical_tables()
    return {
        "app": "CampusMate",
        "record_version": 1,
        "username": username,
        "key": ca.user_key(username),
        "data": {
            "app": "CampusMate",
            "bundle_version": dt.BUNDLE_VERSION,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "tables": tables,
        },
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }


def pull_into_local_db(record: dict) -> None:
    """把云端记录里的业务数据写入本地隔离库；校验失败直接抛错。"""
    data = record.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("tables"), dict):
        raise SyncError("云端数据格式错误，已拒绝覆盖本地数据")
    dt.import_snapshot(data, mode="replace")


def set_baseline(digest: str, sha: str) -> None:
    """记录已同步的基准摘要与 blob SHA。"""
    state = _session()
    state[BASELINE_DIGEST] = digest
    state[BASELINE_SHA] = sha
    state.pop(PUSH_BLOCKED, None)


def clear_baseline() -> None:
    state = _session()
    for key in (BASELINE_DIGEST, BASELINE_SHA, PUSH_BLOCKED):
        state.pop(key, None)


def _notify(kind: str, message: str) -> None:
    """用 Streamlit 原生提示，云端同步属于系统级反馈。"""
    try:
        import streamlit as st

        getattr(st, kind)(message)
    except Exception:
        pass


def push_now(force: bool = False) -> bool:
    """把本地变更写回 GitHub；成功返回 True。

    force=True 用于用户显式确认的强制覆盖（远端 digest 偏离 baseline 时）。
    """
    user = cloud_auth.get_current_user()
    if not user or not user.get("key"):
        raise SyncError("请先登录云端账号")
    state = _session()
    baseline = str(state.get(BASELINE_DIGEST) or "")
    current = compute_db_digest()
    if not force and current == baseline:
        return False  # 无变更，零网络请求

    remote, sha = gs.fetch_user_record(user["key"])
    remote_digest = record_digest(remote)
    if not force and remote_digest != baseline:
        state[PUSH_BLOCKED] = True
        raise SyncError("其他设备已更新云端数据，本次修改未保存。请刷新后重试，或在数据管理页确认强制覆盖。")

    table_snapshot = _canonical_tables()
    record = build_record(user["username"], table_snapshot)
    # 保留云端已有的认证字段，绝不能用本地数据覆盖它。
    for key in ("auth", "record_version"):
        if key in remote:
            record[key] = remote[key]

    for attempt in range(2):  # 409 冲突最多重试 2 次
        try:
            new_sha = gs.update_user_record(user["key"], record, sha)
            set_baseline(compute_db_digest(table_snapshot), new_sha)
            return True
        except gs.Conflict:
            if attempt == 1:
                raise SyncError("云端正被其他设备修改，本次未保存，请稍后重试。")
            remote, sha = gs.fetch_user_record(user["key"])
            remote_digest = record_digest(remote)
            if not force and remote_digest != baseline:
                raise SyncError("其他设备已更新云端数据，本次修改未保存，请刷新后重试。")
        except gs.StoreError as exc:
            raise SyncError(str(exc)) from exc
    return False


def push_if_dirty() -> None:
    """供入口 try/finally 调用：内部吞掉所有异常，绝不中断 rerun。"""
    try:
        if cloud_auth.detect_mode() != "cloud":
            return
        if not cloud_auth.get_current_user():
            return
        state = _session()
        if not state.get(BASELINE_DIGEST):
            return
        if push_now():
            _notify("toast", "已同步到云端")
    except Exception as exc:
        # 失败时保留 baseline 与本地数据，绝不声称已保存。
        _notify("error", "云端同步失败：" + str(exc))
