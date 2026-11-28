"""账号认证逻辑测试：不联网、不需要真实令牌。"""

from __future__ import annotations

import pytest

from services import cloud_auth as ca


def test_normalize_username_strips_and_casefolds():
    assert ca.normalize_username("  Alice  ") == "alice"
    assert ca.normalize_username("ＡＬＩＣＥ") == "alice"
    assert ca.normalize_username("小明") == "小明"


def test_normalize_username_rejects_non_string():
    assert ca.normalize_username(None) == ""
    assert ca.normalize_username(123) == ""


@pytest.mark.parametrize("name", ["", "  ", "ab", "a" * 33])
def test_validate_username_rejects_bad_length(name):
    assert ca.validate_username(name) is not None


def test_validate_username_accepts_normal_names():
    assert ca.validate_username("alice") is None
    assert ca.validate_username("小明_2026") is None
    assert ca.validate_username("a-b_c") is None


@pytest.mark.parametrize("name", ["bad name", "a@b.com", "a/b", "a!b", "😀😀😀"])
def test_validate_username_rejects_illegal_characters(name):
    assert ca.validate_username(name) is not None


@pytest.mark.parametrize("pw", ["", "short", "x" * 7, "x" * 129])
def test_validate_password_rejects_bad_length(pw):
    assert ca.validate_password(pw) is not None


def test_validate_password_accepts_normal_password():
    assert ca.validate_password("correct-horse-123") is None


def test_password_hash_is_salted_and_repeatable():
    first = ca.hash_password("same-password")
    second = ca.hash_password("same-password")
    assert first["algorithm"] == "pbkdf2_hmac_sha256"
    assert first["iterations"] == ca.PBKDF2_ITERATIONS
    assert first["salt_b64"] != second["salt_b64"]
    assert first["hash_b64"] != second["hash_b64"]
    assert "same-password" not in str(first)


def test_verify_password_accepts_correct_password():
    auth = ca.hash_password("my-secret-pw")
    assert ca.verify_password("my-secret-pw", auth) is True
    assert ca.verify_password("wrong-pw", auth) is False


def test_verify_password_uses_constant_time_compare(monkeypatch):
    """校验通过 hmac.compare_digest，避免计时侧信道。"""
    real_compare = ca.hmac.compare_digest
    calls = []

    def spy_compare(a, b):
        calls.append((a, b))
        return real_compare(a, b)

    monkeypatch.setattr(ca.hmac, "compare_digest", spy_compare)
    auth = ca.hash_password("pw12345678", iterations=1000)
    assert ca.verify_password("pw12345678", auth) is True
    assert len(calls) == 1
    assert len(calls[0][0]) == len(calls[0][1])


@pytest.mark.parametrize("auth", [
    {},
    {"algorithm": "md5", "iterations": 1000, "salt_b64": "AAAA", "hash_b64": "AAAA"},
    {"algorithm": "pbkdf2_hmac_sha256", "iterations": 0, "salt_b64": "AAAA", "hash_b64": "AAAA"},
    {"algorithm": "pbkdf2_hmac_sha256", "iterations": 1000, "salt_b64": "!!!", "hash_b64": "AAAA"},
    {"algorithm": "pbkdf2_hmac_sha256", "iterations": 1000, "salt_b64": "AAAA"},
    None,
])
def test_verify_password_rejects_malformed_auth(auth):
    assert ca.verify_password("whatever", auth) is False


def test_user_key_is_stable_and_hides_username():
    key1 = ca.user_key("Alice")
    key2 = ca.user_key("  alice ")
    assert key1 == key2
    assert len(key1) == ca.USER_KEY_LENGTH
    assert "alice" not in key1
    assert ca.user_key("Bob") != key1


def test_detect_mode_local_without_secrets(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {}, raising=False)
    assert ca.detect_mode() == "local"


def test_detect_mode_local_with_empty_token(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {"CAMPUSMATE_GITHUB_TOKEN": "  "}, raising=False)
    assert ca.detect_mode() == "local"


def test_detect_mode_cloud_with_token(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {"CAMPUSMATE_GITHUB_TOKEN": "github_pat_fake"}, raising=False)
    assert ca.detect_mode() == "cloud"


def test_session_state_roundtrip_and_clear():
    from streamlit.testing.v1 import AppTest

    source = (
        "import streamlit as st\n"
        "from services import cloud_auth as ca\n"
        "user = {'key': 'abc123', 'username': 'alice', 'password': 'secret'}\n"
        "ca.set_current_user(user)\n"
        "st.session_state['_captured'] = ca.get_current_user()\n"
        "ca.clear_current_user()\n"
        "st.session_state['_cleared'] = ca.get_current_user()\n"
    )
    at = AppTest.from_string(source, default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert at.session_state["_captured"] == {"key": "abc123", "username": "alice"}
    assert at.session_state["_cleared"] is None
