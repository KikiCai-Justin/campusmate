"""云端登录闸门：注册 / 登录 / 首登数据迁移。

只在云端模式（配置了 GitHub 令牌）显示；本地运行完全不经过本页。
密码用 PBKDF2 加盐哈希后写入 GitHub 私有仓库，绝不明文传输或存储。
"""

from __future__ import annotations

import json
from datetime import datetime

import streamlit as st

from pages.ui import inject_css, notify_error, notify_success
from services import cloud_auth as ca
from services import cloud_sync as cs
from services import data_transfer as dt
from services import github_store as gs

RECORD_VERSION = 1
RESET_FLAG = "_cm_auth_reset"


def _build_record(username: str, password: str) -> dict:
    """新建账号记录：只含业务数据空快照与密码哈希。"""
    empty = {"app": "CampusMate", "bundle_version": dt.BUNDLE_VERSION,
             "exported_at": datetime.now().isoformat(timespec="seconds"),
             "tables": {table: [] for table in dt.TABLES}}
    now = datetime.now().isoformat(timespec="seconds")
    return {
        "app": "CampusMate",
        "record_version": RECORD_VERSION,
        "username": username,
        "key": ca.user_key(username),
        "auth": ca.hash_password(password),
        "data": empty,
        "updated_at": now,
    }


def _enter_session(record: dict) -> None:
    """登录成功后设置隔离库、导入数据、建立同步基准。"""
    key = ca.user_key(record["username"])
    cs.attach_user_db(key)
    cs.pull_into_local_db(record)
    digest = cs.compute_db_digest()
    cs.set_baseline(digest, "")
    ca.set_current_user({"key": key, "username": record["username"]})


def _finish_signin(record: dict, sha: str, message: str) -> None:
    """载入账号数据、建立基准、写入登录态并跳转。"""
    try:
        _enter_session(record)
    except (cs.SyncError, ValueError) as exc:
        notify_error("登录", "云端数据加载失败：" + str(exc))
        return
    cs.set_baseline(cs.compute_db_digest(), sha)
    st.session_state[RESET_FLAG] = True
    notify_success("登录", message)
    st.rerun()


def _register_hits_existing(normalized: str, password: str) -> None:
    """注册撞到已存在账号：密码对得上就直接登录，避免重复提交被误报成失败。

    浏览器双击提交、或刷新后重试时都会走到这里。真实的重名（别人占了用户名、
    密码不同）仍然如实提示，不会把别人的账号登进来。
    """
    key = ca.user_key(normalized)
    try:
        existing, sha = gs.fetch_user_record(key)
    except (gs.NotFound, gs.StoreError):
        notify_error("注册", "该用户名已被注册，请换一个")
        return
    if not ca.verify_password(password, existing.get("auth") or {}):
        notify_error("注册", "该用户名已被注册，请换一个")
        return
    username = str(existing.get("username") or normalized)
    _finish_signin(existing, sha, f"账号已存在，已直接登录（{username}）")


def _render_register() -> None:
    with st.form("cloud_register", clear_on_submit=False):
        username = st.text_input("用户名", key="auth_reg_user", max_chars=ca.USERNAME_MAX_LENGTH)
        password = st.text_input("密码", type="password", key="auth_reg_pw")
        confirm = st.text_input("确认密码", type="password", key="auth_reg_confirm")
        submitted = st.form_submit_button("注册账号", type="primary")
    if not submitted:
        return
    error = ca.validate_username(username)
    if error:
        notify_error("注册", error)
        return
    error = ca.validate_password(password)
    if error:
        notify_error("注册", error)
        return
    if password != confirm:
        notify_error("注册", "两次输入的密码不一致")
        return
    normalized = ca.normalize_username(username)
    key = ca.user_key(normalized)
    record = _build_record(normalized, password)
    try:
        sha = gs.create_user_record(key, record)
    except gs.Conflict:
        # 可能是双击导致的重复提交：密码对得上就当成登录，不误报失败。
        _register_hits_existing(normalized, password)
        return
    except gs.StoreError as exc:
        notify_error("注册", str(exc))
        return
    cs.attach_user_db(key)
    cs.set_baseline(cs.compute_db_digest(), sha)
    ca.set_current_user({"key": key, "username": normalized})
    st.session_state["_cm_just_registered"] = True
    st.session_state[RESET_FLAG] = True
    notify_success("注册", "账号已创建，数据会保存在你的 GitHub 私有仓库")
    st.rerun()


def _render_login() -> None:
    with st.form("cloud_login", clear_on_submit=False):
        username = st.text_input("用户名", key="auth_login_user", max_chars=ca.USERNAME_MAX_LENGTH)
        password = st.text_input("密码", type="password", key="auth_login_pw")
        submitted = st.form_submit_button("登录", type="primary")
    if not submitted:
        return
    error = ca.validate_username(username)
    if error:
        notify_error("登录", error)
        return
    normalized = ca.normalize_username(username)
    key = ca.user_key(normalized)
    try:
        record, sha = gs.fetch_user_record(key)
    except gs.NotFound:
        notify_error("登录", "用户名或密码错误")
        return
    except gs.StoreError as exc:
        notify_error("登录", str(exc))
        return
    if not ca.verify_password(password, record.get("auth") or {}):
        notify_error("登录", "用户名或密码错误")
        return
    _finish_signin(record, sha, f"欢迎回来，{normalized}")


def _render_first_login_guide() -> None:
    """首次注册后引导把本地备份导入云端账号。"""
    st.info("账号已创建，云端数据目前是空的。如果有本地备份包，可以在下面导入。")
    if st.button("暂时跳过，开始使用", key="auth_first_skip"):
        st.session_state.pop("_cm_just_registered", None)
        st.rerun()
    uploaded = st.file_uploader("选择本地 CampusMate 备份包（可选）", type=["zip"], key="auth_first_upload")
    if uploaded is None:
        return
    try:
        preview = dt.preview_bundle(uploaded.getvalue())
    except ValueError as exc:
        notify_error("读取备份包", str(exc))
        return
    st.caption(f"包内数据：{preview['total']} 条记录，导出于 {preview['exported_at']}")
    if st.button("导入到我的云端账号", type="primary", key="auth_first_import"):
        try:
            result = dt.import_bundle(uploaded.getvalue(), mode="replace")
        except Exception as exc:
            notify_error("导入", str(exc))
            return
        st.session_state.pop("_cm_just_registered", None)
        notify_success("导入", f"已导入 {result['total_inserted']} 条记录，正在同步到云端")
        st.rerun()


def render_auth_gate() -> bool:
    """返回 True 表示已登录可继续；未登录时渲染闸门并返回 False。"""
    inject_css()
    # 成功提交后，在下轮 widget 实例化前清空密码框（避免 Streamlit 状态时序错误）
    if st.session_state.pop(RESET_FLAG, False):
        for key in ("auth_reg_user", "auth_reg_pw", "auth_reg_confirm", "auth_login_user", "auth_login_pw"):
            st.session_state.pop(key, None)

    if ca.get_current_user():
        st.sidebar.caption(f"当前账号：{ca.get_current_user()['username']}")
        if st.sidebar.button("退出登录", key="auth_logout"):
            cs.push_if_dirty()  # 先同步未推送的变更
            ca.clear_current_user()
            cs.clear_baseline()
            st.rerun()
        if st.session_state.get("_cm_just_registered"):
            _render_first_login_guide()
        return True

    st.title("登录 CampusMate")
    st.caption("账号数据保存在你的 GitHub 私有仓库，重新部署也不会丢失。")
    tab_login, tab_register = st.tabs(["登录", "注册"])
    with tab_login:
        _render_login()
    with tab_register:
        _render_register()
    return False
