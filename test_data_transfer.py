"""数据导出/导入测试：备份包结构、校验、事务导入、云端恢复与隐私边界。

使用 tmp_path + monkeypatch 替换 db.DB_PATH，不污染主库。
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from database import db
from services import data_transfer as dt


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    path = tmp_path / "source.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


def _seed() -> tuple[dict, dict]:
    task = db.insert_task("高数作业", "2026-11-30T20:00:00", "high", "第三章")
    course = db.insert_schedule("微积分A1", 1, "09:55", "12:30", "course", "教三")
    db.insert_chat_message("user", "帮我看看今天有什么课")
    db.insert_study_session(45, "2026-11-27", "高数", task_id=task["task_id"])
    db.set_setting("weekly_study_goal_minutes", 300)
    db.start_study_timer(
        task_id=task["task_id"], subject="高数", now=datetime(2026, 11, 27, 20, 0, 0)
    )
    return task, course


def _repack(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _read_files(raw: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def _tamper_payload(raw: bytes, mutate) -> bytes:
    """修改 data.json 并同步重算 SHA256，用于测试内容级校验。"""
    files = _read_files(raw)
    snapshot = json.loads(files["data.json"])
    mutate(snapshot)
    payload = json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    manifest = json.loads(files["manifest.json"])
    manifest["sha256"] = hashlib.sha256(payload).hexdigest()
    files["data.json"] = payload
    files["manifest.json"] = json.dumps(manifest).encode("utf-8")
    return _repack(files)


# ============ 导出 ============

def test_bundle_has_expected_files_and_counts(testdb):
    _seed()
    raw, filename = dt.create_bundle_bytes()
    assert filename.startswith("campusmate_backup_") and filename.endswith(".zip")
    assert set(_read_files(raw)) == {"manifest.json", "data.json", "README.txt"}
    manifest = json.loads(_read_files(raw)["manifest.json"])
    assert manifest["app"] == "CampusMate"
    assert manifest["bundle_version"] == dt.BUNDLE_VERSION
    assert manifest["tables"]["tasks"] == 1
    assert manifest["tables"]["courses"] == 1
    assert manifest["tables"]["chat_messages"] == 1
    assert manifest["tables"]["study_sessions"] == 1
    assert manifest["tables"]["app_settings"] == 1


def test_snapshot_freezes_running_timer(testdb):
    """运行中的计时器必须在导出时刻结算，避免导入后凭空多算。"""
    _seed()
    snapshot = dt.build_snapshot(now=datetime(2026, 11, 27, 20, 30, 0))
    timer = snapshot["tables"]["study_timer"][0]
    assert timer["status"] == "paused"
    assert timer["started_at"] is None
    assert timer["accumulated_seconds"] == 1800


def test_bundle_contains_no_secrets(testdb):
    _seed()
    raw, _ = dt.create_bundle_bytes()
    content = b"".join(_read_files(raw).values())
    assert b"CAMPUSMATE_API_KEY" not in content
    assert b"sk-" not in content
    assert "不含 API Key".encode("utf-8") in content  # 仅说明文字出现


def test_create_bundle_writes_file(testdb, tmp_path):
    _seed()
    target = dt.create_bundle(tmp_path / "manual.zip")
    assert target.exists() and target.stat().st_size > 0


# ============ 导入：恢复与模式 ============

def test_import_restores_all_tables_with_relations(testdb, tmp_path, monkeypatch):
    task, course = _seed()
    raw, _ = dt.create_bundle_bytes()

    cloud = tmp_path / "cloud.db"
    monkeypatch.setattr(db, "DB_PATH", cloud)
    db.init_db(cloud)
    result = dt.import_bundle(raw, mode="replace")

    assert result["total_inserted"] == 6
    assert [row["title"] for row in db.fetch_tasks()] == ["高数作业"]
    assert [row["name"] for row in db.fetch_schedule()] == ["微积分A1"]
    assert [row["content"] for row in db.fetch_chat_messages()] == ["帮我看看今天有什么课"]
    session = db.fetch_study_sessions()[0]
    assert session["task_id"] == task["task_id"]
    assert session["minutes"] == 45
    assert db.get_setting("weekly_study_goal_minutes") == "300"
    timer = db.get_study_timer(now=datetime(2026, 11, 28, 9, 0, 0))
    assert timer["status"] == "paused"
    assert timer["task_id"] == task["task_id"]
    assert course["course_id"] == 1


def test_replace_clears_old_data(testdb, tmp_path, monkeypatch):
    _seed()
    raw, _ = dt.create_bundle_bytes()

    cloud = tmp_path / "cloud.db"
    monkeypatch.setattr(db, "DB_PATH", cloud)
    db.init_db(cloud)
    db.insert_task("云端旧任务")
    db.insert_study_session(10, "2026-11-26", "旧记录")

    dt.import_bundle(raw, mode="replace")
    assert [row["title"] for row in db.fetch_tasks()] == ["高数作业"]
    assert [row["minutes"] for row in db.fetch_study_sessions()] == [45]


def test_merge_keeps_existing_and_adds_missing(testdb, tmp_path, monkeypatch):
    db.insert_task("包内任务1")
    db.insert_task("包内任务2")
    raw, _ = dt.create_bundle_bytes()

    cloud = tmp_path / "cloud.db"
    monkeypatch.setattr(db, "DB_PATH", cloud)
    db.init_db(cloud)
    db.insert_task("云端已有")  # 占用主键 1，与「包内任务1」冲突

    result = dt.import_bundle(raw, mode="merge")
    titles = [row["title"] for row in db.fetch_tasks()]
    assert titles == ["云端已有", "包内任务2"]
    assert result["inserted"]["tasks"] == 1
    assert result["skipped"]["tasks"] == 1


def test_preview_does_not_write(testdb):
    _seed()
    raw, _ = dt.create_bundle_bytes()
    preview = dt.preview_bundle(raw)
    assert preview["tables"]["tasks"] == 1
    assert preview["total"] == 6
    assert len(db.fetch_tasks()) == 1  # 源库未被改动


def test_invalid_mode_rejected(testdb):
    raw, _ = dt.create_bundle_bytes()
    with pytest.raises(ValueError, match="导入模式"):
        dt.import_bundle(raw, mode="delete")


# ============ 导入：损坏与非法数据 ============

def test_reject_non_zip(testdb):
    with pytest.raises(ValueError, match="有效的 zip"):
        dt.read_bundle(b"not a zip file")


def test_reject_empty_bundle(testdb):
    with pytest.raises(ValueError, match="内容为空"):
        dt.read_bundle(b"")


def test_reject_tampered_payload(testdb):
    _seed()
    raw, _ = dt.create_bundle_bytes()
    files = _read_files(raw)
    files["data.json"] = files["data.json"].replace("高数作业".encode(), "被改坏".encode())
    with pytest.raises(ValueError, match="SHA256"):
        dt.read_bundle(_repack(files))


def test_reject_foreign_app(testdb):
    raw, _ = dt.create_bundle_bytes()
    files = _read_files(raw)
    manifest = json.loads(files["manifest.json"])
    manifest["app"] = "OtherApp"
    files["manifest.json"] = json.dumps(manifest).encode()
    with pytest.raises(ValueError, match="CampusMate"):
        dt.read_bundle(_repack(files))


def test_reject_incompatible_version(testdb):
    raw, _ = dt.create_bundle_bytes()
    files = _read_files(raw)
    manifest = json.loads(files["manifest.json"])
    manifest["bundle_version"] = 999
    files["manifest.json"] = json.dumps(manifest).encode()
    with pytest.raises(ValueError, match="版本不兼容"):
        dt.read_bundle(_repack(files))


def test_reject_illegal_zip_path(testdb):
    raw, _ = dt.create_bundle_bytes()
    files = _read_files(raw)
    files["../evil.txt"] = b"bad"
    with pytest.raises(ValueError):
        dt.read_bundle(_repack(files))


def test_reject_invalid_field_value(testdb):
    _seed()
    raw, _ = dt.create_bundle_bytes()

    def mutate(snapshot):
        snapshot["tables"]["tasks"][0]["priority"] = "urgent"

    with pytest.raises(ValueError, match="优先级"):
        dt.read_bundle(_tamper_payload(raw, mutate))


def test_reject_dangling_relation(testdb):
    _seed()
    raw, _ = dt.create_bundle_bytes()

    def mutate(snapshot):
        snapshot["tables"]["study_sessions"][0]["task_id"] = 999

    with pytest.raises(ValueError, match="关联的任务不存在"):
        dt.read_bundle(_tamper_payload(raw, mutate))


def test_failed_import_leaves_no_data(testdb, tmp_path, monkeypatch):
    """建连接就失败时不能留下半截数据。"""
    _seed()
    raw, _ = dt.create_bundle_bytes()

    cloud = tmp_path / "cloud.db"
    monkeypatch.setattr(db, "DB_PATH", cloud)
    db.init_db(cloud)

    original_connect = db.sqlite3.connect

    def boom(*args, **kwargs):
        raise RuntimeError("模拟写入失败")

    monkeypatch.setattr(db.sqlite3, "connect", boom)
    with pytest.raises(RuntimeError, match="模拟写入失败"):
        dt.import_bundle(raw, mode="replace")
    # 原连接函数未被 patch，用它独立确认没有写入任何一行。
    with original_connect(cloud) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


# ============ 数据层工具函数 ============

def test_export_json_and_backup_db(testdb, tmp_path):
    _seed()
    text = db.export_json()
    assert "高数作业" in text
    target = db.backup_db(tmp_path / "copy.db")
    assert Path(target).exists()
    with db.connect(target) as conn:
        assert conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1


# ============ 页面渲染 ============

def test_data_center_page_renders(testdb):
    source = (
        "import streamlit as st\n"
        "from pages.data_center import data_center_page\n"
        "data_center_page()\n"
    )
    at = AppTest.from_string(source, default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    text = "\n".join(
        [t.value for t in at.title]
        + [m.value for m in at.markdown]
        + [c.value for c in at.caption]
        + [s.value for s in at.subheader]
        + [i.value for i in at.info]
    )
    assert "数据管理" in text
    assert "导出数据压缩包" in text
    assert not at.success  # 未上传文件时不应出现成功提示


def test_import_button_does_not_break_widget_state(testdb, tmp_path, monkeypatch):
    """回归：导入成功后不能在按钮回调里改 checkbox 的 session_state。

    旧实现会在写入后抛 StreamlitWidgetAlreadyInstantiatedError（云端实测）。
    正确做法是设置普通标记，在下一轮 rerun 的 widget 实例化之前重置。
    """
    _seed()
    raw, _ = dt.create_bundle_bytes()

    cloud = tmp_path / "cloud_app.db"
    monkeypatch.setattr(db, "DB_PATH", cloud)
    db.init_db(cloud)

    source = (
        "import streamlit as st\n"
        "from pages.data_center import data_center_page\n"
        "data_center_page()\n"
    )
    at = AppTest.from_string(source, default_timeout=30).run()
    assert not at.exception, [str(e.value) for e in at.exception]

    at.file_uploader[0].set_value(("backup.zip", raw, "application/zip"))
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]

    at.checkbox[0].set_value(True)
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]

    at.button[0].click()
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert [row["title"] for row in db.fetch_tasks()] == ["高数作业"]
    # 重置标记已在下一轮被消费，确认勾选也已撤销
    assert not at.session_state["dc_confirm"]
    assert "dc_reset_confirm" not in at.session_state
