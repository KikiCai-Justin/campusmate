"""登录闸门测试：AppTest 模拟注册/登录/登出，不联网、不需要真实令牌。"""

from __future__ import annotations

import base64
import json

import pytest
from streamlit.testing.v1 import AppTest

from services import cloud_auth as ca

AUTH_SOURCE = (
    "import streamlit as st\n"
    "from pages.login import render_auth_gate\n"
    "st.session_state['_gate_result'] = render_auth_gate()\n"
)


@pytest.fixture
def fake_cloud(monkeypatch):
    """把云端依赖换成内存假实现，返回共享状态。"""
    state = {"records": {}, "mode": "cloud"}
    monkeypatch.setattr(ca, "detect_mode", lambda: state["mode"])
    monkeypatch.setattr(ca, "get_current_user", lambda: state.get("user"))
    monkeypatch.setattr(ca, "set_current_user", lambda user: state.__setitem__("user", user))
    def fake_clear():
        state["user"] = None

    monkeypatch.setattr(ca, "clear_current_user", fake_clear)

    def fake_fetch(key):
        if key not in state["records"]:
            from services import github_store as gs

            raise gs.NotFound("not found")
        return state["records"][key], "sha123"

    def fake_create(key, record):
        from services import github_store as gs

        if key in state["records"]:
            raise gs.Conflict("exists")
        state["records"][key] = record
        return "sha123"

    from services import cloud_sync as cs
    from services import github_store as gs

    monkeypatch.setattr(gs, "fetch_user_record", fake_fetch)
    monkeypatch.setattr(gs, "create_user_record", fake_create)
    monkeypatch.setattr(cs, "attach_user_db", lambda key: None)
    monkeypatch.setattr(cs, "pull_into_local_db", lambda record: None)
    monkeypatch.setattr(cs, "compute_db_digest", lambda: "digest")
    monkeypatch.setattr(cs, "set_baseline", lambda digest, sha: None)
    monkeypatch.setattr(cs, "clear_baseline", lambda: None)
    monkeypatch.setattr(cs, "push_if_dirty", lambda: None)
    return state


def _run(source=AUTH_SOURCE):
    at = AppTest.from_string(source, default_timeout=30).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    return at


def _submit(at, label: str):
    """按标签找到 form_submit_button 并模拟提交。"""
    matches = [b for b in at.form_submit_button if b.label == label]
    assert len(matches) == 1, f"找不到唯一的提交按钮：{label}"
    matches[0].set_value(True)
    return at.run()


def test_gate_shows_login_and_register(fake_cloud):
    at = _run()
    assert at.session_state["_gate_result"] is False
    text = " ".join([t.value for t in at.title] + [c.value for c in at.caption])
    assert "登录 CampusMate" in text
    assert any("私有仓库" in c.value for c in at.caption)


def test_register_creates_record_and_enters_session(fake_cloud):
    at = _run()
    at.get_by_key("auth_reg_user").set_value("Alice")
    at.get_by_key("auth_reg_pw").set_value("password123")
    at.get_by_key("auth_reg_confirm").set_value("password123")
    at = _submit(at, "注册账号")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert len(fake_cloud["records"]) == 1
    record = next(iter(fake_cloud["records"].values()))
    assert record["username"] == "alice"
    assert "password123" not in json.dumps(record)
    assert record["auth"]["algorithm"] == "pbkdf2_hmac_sha256"
    assert fake_cloud["user"]["username"] == "alice"


def test_register_rejects_duplicate_username(fake_cloud):
    fake_cloud["records"][ca.user_key("alice")] = {"username": "alice"}
    at = _run()
    at.get_by_key("auth_reg_user").set_value("alice")
    at.get_by_key("auth_reg_pw").set_value("password123")
    at.get_by_key("auth_reg_confirm").set_value("password123")
    at = _submit(at, "注册账号")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("已被注册" in e.value for e in at.error)
    assert fake_cloud.get("user") is None


def test_register_rejects_password_mismatch(fake_cloud):
    at = _run()
    at.get_by_key("auth_reg_user").set_value("alice")
    at.get_by_key("auth_reg_pw").set_value("password123")
    at.get_by_key("auth_reg_confirm").set_value("different123")
    at = _submit(at, "注册账号")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("不一致" in e.value for e in at.error)
    assert not fake_cloud["records"]


def test_login_with_correct_password_enters_session(fake_cloud):
    fake_cloud["records"][ca.user_key("alice")] = {
        "username": "alice",
        "auth": ca.hash_password("password123"),
        "data": {"tables": {t: [] for t in __import__("services.data_transfer", fromlist=["TABLES"]).TABLES}},
    }
    at = _run()
    at.get_by_key("auth_login_user").set_value("Alice")
    at.get_by_key("auth_login_pw").set_value("password123")
    at = _submit(at, "登录")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert fake_cloud["user"]["username"] == "alice"


def test_login_with_wrong_password_is_rejected(fake_cloud):
    fake_cloud["records"][ca.user_key("alice")] = {
        "username": "alice",
        "auth": ca.hash_password("password123"),
    }
    at = _run()
    at.get_by_key("auth_login_user").set_value("alice")
    at.get_by_key("auth_login_pw").set_value("wrongpassword")
    at = _submit(at, "登录")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("用户名或密码错误" in e.value for e in at.error)
    assert fake_cloud.get("user") is None


def test_login_with_unknown_user_is_rejected(fake_cloud):
    at = _run()
    at.get_by_key("auth_login_user").set_value("nobody")
    at.get_by_key("auth_login_pw").set_value("password123")
    at = _submit(at, "登录")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("用户名或密码错误" in e.value for e in at.error)


def test_logout_clears_session(fake_cloud):
    fake_cloud["user"] = {"key": "abc", "username": "alice"}
    at = _run()
    assert at.session_state["_gate_result"] is True
    at.get_by_key("auth_logout").click()
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert fake_cloud["user"] is None


def test_first_login_guide_appears_after_register(fake_cloud):
    at = _run()
    at.get_by_key("auth_reg_user").set_value("alice")
    at.get_by_key("auth_reg_pw").set_value("password123")
    at.get_by_key("auth_reg_confirm").set_value("password123")
    at = _submit(at, "注册账号")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.get_by_key("auth_first_skip") is not None
    at.get_by_key("auth_first_skip").click()
    at = at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    with pytest.raises(KeyError):
        at.get_by_key("auth_first_skip")


def test_login_source_has_no_widget_state_error(fake_cloud):
    """成功登录后下一轮不应触发 StreamlitWidgetAlreadyInstantiatedError。"""
    at = _run()
    at.get_by_key("auth_reg_user").set_value("alice")
    at.get_by_key("auth_reg_pw").set_value("password123")
    at.get_by_key("auth_reg_confirm").set_value("password123")
    at = _submit(at, "注册账号")
    assert not at.exception, [str(e.value) for e in at.exception]
    # 成功后进入登录态，表单不再渲染，且无 widget 状态错误
    with pytest.raises(KeyError):
        at.get_by_key("auth_reg_pw")


def test_register_existing_username_matching_password_signs_in(fake_cloud):
    """双击注册按钮的重复提交：密码对得上就直接登录，不再误报「已被注册」。"""
    fake_cloud["records"][ca.user_key("alice")] = {
        "username": "alice",
        "key": ca.user_key("alice"),
        "auth": ca.hash_password("password123", iterations=1000),
        "data": {"app": "CampusMate", "tables": {}},
    }
    at = _run()
    at.get_by_key("auth_reg_user").set_value("alice")
    at.get_by_key("auth_reg_pw").set_value("password123")
    at.get_by_key("auth_reg_confirm").set_value("password123")
    at = _submit(at, "注册账号")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert not at.error
    assert fake_cloud["user"]["username"] == "alice"
    assert at.session_state["_gate_result"] is True
    assert len(fake_cloud["records"]) == 1


def test_register_existing_username_wrong_password_is_rejected(fake_cloud):
    """别人占了用户名、密码不同：仍然如实拒绝，不能把别人的账号登进来。"""
    fake_cloud["records"][ca.user_key("alice")] = {
        "username": "alice",
        "auth": ca.hash_password("anotherpass123", iterations=1000),
        "data": {"app": "CampusMate", "tables": {}},
    }
    at = _run()
    at.get_by_key("auth_reg_user").set_value("alice")
    at.get_by_key("auth_reg_pw").set_value("password123")
    at.get_by_key("auth_reg_confirm").set_value("password123")
    at = _submit(at, "注册账号")
    assert not at.exception, [str(e.value) for e in at.exception]
    assert any("已被注册" in e.value for e in at.error)
    assert fake_cloud.get("user") is None
