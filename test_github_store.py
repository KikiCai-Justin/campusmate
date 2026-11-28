"""GitHub 存储层测试：用假 urllib 拦截请求，不联网、不需要真实令牌。"""

from __future__ import annotations

import base64
import io
import json
import urllib.error

import pytest

from services import github_store as gs


class FakeResponse:
    def __init__(self, payload: dict, headers: dict | None = None):
        self._raw = json.dumps(payload).encode("utf-8")
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@pytest.fixture
def fake_secrets(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(
        st,
        "secrets",
        {
            "CAMPUSMATE_GITHUB_TOKEN": "github_pat_secrettoken123456",
            "CAMPUSMATE_DATA_REPO": "tester/private-data",
            "CAMPUSMATE_DATA_BRANCH": "main",
        },
        raising=False,
    )


@pytest.fixture
def recorded(monkeypatch, fake_secrets):
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append({"req": req, "timeout": timeout})
        if req.get_method() == "GET":
            return FakeResponse({"content": "", "encoding": "base64", "sha": "oldsha"})
        return FakeResponse({"content": {"sha": "newsha123"}, "sha": "newsha123"})

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    return calls


def test_config_reads_secrets_with_defaults(fake_secrets):
    token, repo, branch = gs._config()
    assert token == "github_pat_secrettoken123456"
    assert repo == "tester/private-data"
    assert branch == "main"


def test_config_missing_token_raises(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {}, raising=False)
    with pytest.raises(gs.StoreError, match="未配置云端同步令牌"):
        gs._config()


def test_config_rejects_bad_repo(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(
        st,
        "secrets",
        {"CAMPUSMATE_GITHUB_TOKEN": "x", "CAMPUSMATE_DATA_REPO": "badrepo"},
        raising=False,
    )
    with pytest.raises(gs.StoreError, match="格式应为"):
        gs._config()


def test_get_file_decodes_base64_and_returns_sha(monkeypatch, fake_secrets):
    content = base64.b64encode("你好".encode("utf-8")).decode("ascii")

    def fake_urlopen(req, timeout=None):
        return FakeResponse({"content": content, "encoding": "base64", "sha": "abc123"})

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    result = gs.get_file("users/abc.json")
    assert result == {"content": "你好".encode("utf-8"), "sha": "abc123"}


def test_get_file_handles_base64_with_newlines(monkeypatch, fake_secrets):
    content = base64.b64encode(b"hello world").decode("ascii")
    wrapped = "\n".join(content[i:i + 8] for i in range(0, len(content), 8))

    def fake_urlopen(req, timeout=None):
        return FakeResponse({"content": wrapped, "encoding": "base64", "sha": "sha"})

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    assert gs.get_file("users/abc.json")["content"] == b"hello world"


def test_get_file_rejects_wrong_encoding(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        return FakeResponse({"content": "raw", "encoding": "none", "sha": "sha"})

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError, match="格式不符合预期"):
        gs.get_file("users/abc.json")


def test_get_file_rejects_missing_sha(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        return FakeResponse({"content": "aGVsbG8=", "encoding": "base64", "sha": ""})

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError, match="版本标识"):
        gs.get_file("users/abc.json")


@pytest.mark.parametrize("code,expected", [
    (404, gs.NotFound),
    (409, gs.Conflict),
    (412, gs.Conflict),
    (401, gs.StoreError),
    (403, gs.StoreError),
    (500, gs.StoreError),
])
def test_http_error_classification(monkeypatch, fake_secrets, code, expected):
    def fake_urlopen(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, code, "error", {}, io.BytesIO())

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(expected):
        gs.get_file("users/abc.json")


def test_network_timeout_becomes_store_error(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        raise TimeoutError("timed out")

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError, match="连接 GitHub 失败"):
        gs.get_file("users/abc.json")


def test_request_headers_are_safe(recorded):
    gs.get_file("users/abc.json")
    req = recorded[0]["req"]
    headers = {key.lower(): value for key, value in req.header_items()}
    assert headers["authorization"] == "Bearer github_pat_secrettoken123456"
    assert headers["user-agent"] == "CampusMate"
    assert headers["x-github-api-version"] == "2022-11-28"
    assert "github_pat_" not in req.full_url
    assert recorded[0]["timeout"] == gs.TIMEOUT_SECONDS


def test_put_file_sends_base64_and_branch(recorded):
    gs.put_file("users/abc.json", "你好".encode("utf-8"), "commit message")
    req = recorded[0]["req"]
    body = json.loads(req.data.decode("utf-8"))
    assert base64.b64decode(body["content"]) == "你好".encode("utf-8")
    assert body["message"] == "commit message"
    assert body["branch"] == "main"
    assert "sha" not in body


def test_put_file_with_sha_sends_optimistic_lock(recorded):
    gs.put_file("users/abc.json", b"data", "update", sha="oldsha")
    body = json.loads(recorded[0]["req"].data.decode("utf-8"))
    assert body["sha"] == "oldsha"


def test_create_user_record_sends_if_none_match_after_absent_check(monkeypatch, fake_secrets):
    """确认文件不存在后再写，写入仍带 If-None-Match 作为并发保护。"""
    put_headers = []

    def fake_urlopen(req, timeout=None):
        if req.get_method() == "GET":
            raise urllib.error.HTTPError(
                req.full_url, 404, "nf", {}, io.BytesIO(b'{"message":"Not Found"}')
            )
        put_headers.append({key.lower(): value for key, value in req.header_items()})
        return FakeResponse({"content": {"sha": "newsha"}, "sha": "newsha"})

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    gs.create_user_record("key123", {"username": "alice"})
    assert put_headers[0].get("if-none-match") == "*"


def test_update_user_record_returns_new_sha(recorded):
    sha = gs.update_user_record("key123", {"username": "alice"}, "oldsha")
    body = json.loads(recorded[0]["req"].data.decode("utf-8"))
    assert body["sha"] == "oldsha"
    assert sha == "newsha123"


def test_fetch_user_record_parses_json(monkeypatch, fake_secrets):
    record = {"username": "alice", "auth": {"iterations": 1000}}

    def fake_urlopen(req, timeout=None):
        return FakeResponse({
            "content": base64.b64encode(json.dumps(record).encode("utf-8")).decode("ascii"),
            "encoding": "base64",
            "sha": "remote-sha",
        })

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    loaded, sha = gs.fetch_user_record("key123")
    assert loaded == record
    assert sha == "remote-sha"


def test_fetch_user_record_rejects_broken_json(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        return FakeResponse({
            "content": base64.b64encode(b"not json").decode("ascii"),
            "encoding": "base64",
            "sha": "sha",
        })

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError, match="记录损坏"):
        gs.fetch_user_record("key123")


def test_sanitize_error_hides_token(monkeypatch, fake_secrets):
    text = gs.sanitize_error(Exception("failed with github_pat_secrettoken123456 in url"))
    assert "github_pat_secrettoken123456" not in text
    assert "<已隐藏>" in text


def test_sanitize_error_hides_token_when_config_missing(monkeypatch):
    import streamlit as st

    monkeypatch.setattr(st, "secrets", {}, raising=False)
    text = gs.sanitize_error(Exception("failed with ghp_abcdefghijklmnopqrstuvwxyz"))
    assert "ghp_abcdefghijklmnopqrstuvwxyz" not in text


def test_rejects_unsafe_path(fake_secrets):
    with pytest.raises(gs.StoreError, match="文件路径不合法"):
        gs.get_file("../secrets.json")
    with pytest.raises(gs.StoreError, match="文件路径不合法"):
        gs.get_file("/users/abc.json")


def test_put_file_rejects_oversized_content(fake_secrets):
    with pytest.raises(gs.StoreError, match="超过 5 MB"):
        gs.put_file("users/abc.json", b"x" * (5 * 1024 * 1024 + 1), "big")


def _raise_http(code: int, body: dict | str | None, req):
    raw = body if isinstance(body, str) else json.dumps(body or {})
    raise urllib.error.HTTPError(
        req.full_url, code, "error", {}, io.BytesIO(raw.encode("utf-8"))
    )


def test_422_branch_missing_gives_actionable_hint(monkeypatch, fake_secrets):
    """422 且原因是不存在的分支时，提示要告诉用户去改分支名。"""

    def fake_urlopen(req, timeout=None):
        _raise_http(422, {"message": "Branch main not found"}, req)

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError) as excinfo:
        gs.put_file("users/abc.json", b"{}", "msg")
    text = str(excinfo.value)
    assert "422" in text
    assert "Branch main not found" in text
    assert "分支名不存在" in text
    assert "CAMPUSMATE_DATA_BRANCH" in text


def test_422_other_reason_mentions_repo_config(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        _raise_http(422, {"message": "Invalid request"}, req)

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError) as excinfo:
        gs.put_file("users/abc.json", b"{}", "msg")
    text = str(excinfo.value)
    assert "Invalid request" in text
    assert "CAMPUSMATE_DATA_REPO" in text


def test_error_message_surfaces_validation_details(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        _raise_http(
            422,
            {"message": "Validation Failed", "errors": [{"message": "sha does not match"}]},
            req,
        )

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError, match="sha does not match"):
        gs.put_file("users/abc.json", b"{}", "msg")


def test_error_message_handles_non_json_body(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        _raise_http(500, "upstream exploded", req)

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError, match="upstream exploded"):
        gs.put_file("users/abc.json", b"{}", "msg")


def test_403_hints_token_permission(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        _raise_http(403, {"message": "Resource not accessible by personal access token"}, req)

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError) as excinfo:
        gs.put_file("users/abc.json", b"{}", "msg")
    assert "权限不足" in str(excinfo.value)


def test_put_404_becomes_store_error_with_repo_hint(monkeypatch, fake_secrets):
    """写文件时 404 说明仓库或分支不存在，不能当作「文件还没创建」静默通过。"""

    def fake_urlopen(req, timeout=None):
        _raise_http(404, {"message": "Not Found"}, req)

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError) as excinfo:
        gs.put_file("users/abc.json", b"{}", "msg")
    text = str(excinfo.value)
    assert "仓库" in text
    assert "tester/private-data" in text
    assert "main" in text


def test_put_404_repository_missing_keeps_reason(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        _raise_http(404, {"message": "Repository not found"}, req)

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError, match="Repository not found"):
        gs.put_file("users/abc.json", b"{}", "msg")


def test_create_user_record_rejects_duplicate_before_writing(monkeypatch, fake_secrets):
    """文件已存在时直接报「已被注册」，不发多余的 PUT。"""
    methods = []

    def fake_urlopen(req, timeout=None):
        methods.append(req.get_method())
        return FakeResponse(
            {"content": base64.b64encode(b'{"username":"alice"}').decode("ascii"),
             "encoding": "base64", "sha": "existingsha"}
        )

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.Conflict, match="已被注册"):
        gs.create_user_record("abc123", {"username": "alice"})
    assert methods == ["GET"]


def test_create_user_record_creates_when_absent(monkeypatch, fake_secrets):
    methods = []

    def fake_urlopen(req, timeout=None):
        methods.append(req.get_method())
        if req.get_method() == "GET":
            raise urllib.error.HTTPError(
                req.full_url, 404, "nf", {}, io.BytesIO(b'{"message":"Not Found"}')
            )
        return FakeResponse({"content": {"sha": "newsha"}, "sha": "newsha"})

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    assert gs.create_user_record("abc123", {"username": "alice"}) == "newsha"
    assert methods == ["GET", "PUT"]


def test_create_user_record_turns_sha_422_into_conflict(monkeypatch, fake_secrets):
    """并发下两人同时注册同名账号，GitHub 的 sha 类 422 要翻译成「已被注册」。"""

    def fake_urlopen(req, timeout=None):
        if req.get_method() == "GET":
            raise urllib.error.HTTPError(
                req.full_url, 404, "nf", {}, io.BytesIO(b'{"message":"Not Found"}')
            )
        raise urllib.error.HTTPError(
            req.full_url,
            422,
            "bad",
            {},
            io.BytesIO(
                json.dumps({"message": 'Invalid request.\n\n"sha" wasn\'t supplied.'}).encode("utf-8")
            ),
        )

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.Conflict, match="已被注册"):
        gs.create_user_record("abc123", {"username": "alice"})


def test_create_user_record_keeps_other_422_as_store_error(monkeypatch, fake_secrets):
    def fake_urlopen(req, timeout=None):
        if req.get_method() == "GET":
            raise urllib.error.HTTPError(
                req.full_url, 404, "nf", {}, io.BytesIO(b'{"message":"Not Found"}')
            )
        _raise_http(422, {"message": "Branch nope not found"}, req)

    monkeypatch.setattr(gs.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(gs.StoreError) as excinfo:
        gs.create_user_record("abc123", {"username": "alice"})
    assert not isinstance(excinfo.value, gs.Conflict)
    assert "分支名不存在" in str(excinfo.value)
