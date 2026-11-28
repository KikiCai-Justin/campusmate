"""云端认证与模式判定：用户名 + 加盐密码哈希。

设计原则：
- 密码只以 PBKDF2-HMAC-SHA256 加盐哈希形式存云端，绝不明文。
- 哈希参数与记录一起保存，便于将来提高迭代次数时兼容旧账号。
- 本地没有 secrets 时自动进入免登录模式，本地行为完全不变。
- 会话只存 st.session_state，令牌不进任何会话字段。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
import unicodedata

USER_KEY_LENGTH = 16
PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 128
USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 32
PBKDF2_ITERATIONS = 200_000
_USERNAME_RE = re.compile(r"^[\w\u4e00-\u9fff-]+$", re.UNICODE)

SESSION_USER_KEY = "_cm_cloud_user"


def detect_mode() -> str:
    """返回 'cloud' 或 'local'：只有配置了 GitHub 令牌才进入云端模式。"""
    try:
        import streamlit as st

        secrets_obj = st.secrets
        token = str(secrets_obj.get("CAMPUSMATE_GITHUB_TOKEN", "") or "").strip()
        return "cloud" if token else "local"
    except Exception:
        return "local"


def normalize_username(raw: str) -> str:
    """归一化用户名：去首尾空白、NFKC、大小写折叠。"""
    if not isinstance(raw, str):
        return ""
    return unicodedata.normalize("NFKC", raw).strip().casefold()


def validate_username(raw: str) -> str | None:
    """返回中文错误说明或 None。"""
    name = normalize_username(raw)
    if not name:
        return "用户名不能为空"
    if len(name) < USERNAME_MIN_LENGTH or len(name) > USERNAME_MAX_LENGTH:
        return f"用户名长度需为 {USERNAME_MIN_LENGTH} 至 {USERNAME_MAX_LENGTH} 个字符"
    if not _USERNAME_RE.fullmatch(name):
        return "用户名只能包含字母、数字、下划线、连字符或中文"
    return None


def validate_password(raw: str) -> str | None:
    """返回中文错误说明或 None。"""
    if not isinstance(raw, str):
        return "密码不能为空"
    if len(raw) < PASSWORD_MIN_LENGTH or len(raw) > PASSWORD_MAX_LENGTH:
        return f"密码长度需为 {PASSWORD_MIN_LENGTH} 至 {PASSWORD_MAX_LENGTH} 个字符"
    return None


def hash_password(password: str, iterations: int = PBKDF2_ITERATIONS) -> dict:
    """生成加盐哈希记录；相同密码每次结果都不同。"""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return {
        "algorithm": "pbkdf2_hmac_sha256",
        "iterations": int(iterations),
        "salt_b64": base64.b64encode(salt).decode("ascii"),
        "hash_b64": base64.b64encode(digest).decode("ascii"),
    }


def verify_password(password: str, auth: dict) -> bool:
    """用 constant-time 比较校验密码；任何格式异常都返回 False。"""
    try:
        if not isinstance(auth, dict) or auth.get("algorithm") != "pbkdf2_hmac_sha256":
            return False
        iterations = int(auth["iterations"])
        if iterations <= 0 or iterations > 10_000_000:
            return False
        salt = base64.b64decode(auth["salt_b64"], validate=True)
        expected = base64.b64decode(auth["hash_b64"], validate=True)
    except (KeyError, TypeError, ValueError, binascii.Error):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def user_key(username: str) -> str:
    """把归一化用户名映射为稳定的文件标识，避免明文用户名出现在路径里。"""
    normalized = normalize_username(username)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:USER_KEY_LENGTH]


def get_current_user() -> dict | None:
    """读取当前会话的登录用户；未登录返回 None。"""
    try:
        import streamlit as st

        value = st.session_state.get(SESSION_USER_KEY)
        return dict(value) if isinstance(value, dict) else None
    except Exception:
        return None


def set_current_user(user: dict) -> None:
    """设置登录用户（只存公开字段，不存令牌或密码）。"""
    import streamlit as st

    safe = {
        "key": str(user.get("key") or ""),
        "username": str(user.get("username") or ""),
    }
    st.session_state[SESSION_USER_KEY] = safe


def clear_current_user() -> None:
    """清除登录态，不动任何 widget 键。"""
    try:
        import streamlit as st

        st.session_state.pop(SESSION_USER_KEY, None)
    except Exception:
        pass
