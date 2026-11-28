"""GitHub 私有仓库文件存储：云端数据的持久层。

设计原则：
- 唯一接触网络的模块，其他模块不直接发 HTTP 请求。
- 只用标准库 urllib.request，不新增依赖（requirements.txt 无 requests）。
- 令牌只从 Streamlit secrets 读取，放在 HTTP header，不进 URL、日志或返回值。
- 所有异常文本都经过脱敏，绝不把令牌回显到页面或终端。
- 每个文件读写都带 blob SHA（乐观锁），防止覆盖其他设备的更新。
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from typing import Any

DEFAULT_DATA_REPO = "KikiCai-Justin/campusmate-data"
DEFAULT_BRANCH = "main"
API_ROOT = "https://api.github.com"
TIMEOUT_SECONDS = 10


class NotFound(Exception):
    """仓库中不存在该文件（HTTP 404）。"""


class Conflict(Exception):
    """写入冲突：远端已被其他设备更新（HTTP 409 / 412）。"""


class StoreError(Exception):
    """其他 GitHub API 或网络错误（已脱敏）。"""


def _read_error_message(exc: urllib.error.HTTPError) -> str:
    """读取 GitHub 错误响应体里的 message，作为排错依据。"""
    try:
        raw = exc.read().decode("utf-8", "replace").strip()
    except Exception:
        return ""
    if not raw:
        return ""
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw[:200]
    if isinstance(parsed, dict):
        message = str(parsed.get("message") or "").strip()
        errors = parsed.get("errors")
        if isinstance(errors, list) and errors and isinstance(errors[0], dict):
            extra = errors[0].get("message") or errors[0].get("code")
            if extra and message:
                return f"{message}（{extra}）"[:200]
        if message:
            return message[:200]
    return raw[:200]


def _explain_http_error(code: int, detail: str) -> str:
    """把 GitHub 状态码翻译成新手能看懂的中文排错建议。"""
    base = f"GitHub API 返回 {code}"
    if detail:
        base += f"：{detail}"
    low = detail.lower()
    if code == 422 and "branch" in low:
        base += (
            "｜原因：分支名不存在。去你的私有仓库首页看默认分支是 main 还是 master，"
            "把 Secrets 里 CAMPUSMATE_DATA_BRANCH 改成那个名字；"
            "或直接删掉这一行，程序默认用 main。"
        )
    elif code == 422:
        base += (
            "｜GitHub 拒绝了这个写入请求。常见原因是分支名不对或文件状态冲突，"
            "请核对 Secrets 里的 CAMPUSMATE_DATA_REPO 与 CAMPUSMATE_DATA_BRANCH。"
        )
    elif code == 403:
        base += "｜原因：令牌权限不足。请确认令牌对该私有仓库有 Contents 的 Read and write 权限。"
    elif code == 401:
        base += "｜原因：令牌无效或已过期，请重新生成并更新 Secrets。"
    return base


def _config() -> tuple[str, str, str]:
    """读取令牌与仓库配置；缺配置时抛出中文提示。"""
    try:
        import streamlit as st

        secrets = st.secrets
        token = str(secrets.get("CAMPUSMATE_GITHUB_TOKEN", "") or "").strip()
        repo = str(secrets.get("CAMPUSMATE_DATA_REPO", "") or "").strip() or DEFAULT_DATA_REPO
        branch = str(secrets.get("CAMPUSMATE_DATA_BRANCH", "") or "").strip() or DEFAULT_BRANCH
    except Exception:
        token, repo, branch = "", DEFAULT_DATA_REPO, DEFAULT_BRANCH
    if not token:
        raise StoreError("未配置云端同步令牌，请在 Streamlit Cloud 的 Secrets 中配置 CAMPUSMATE_GITHUB_TOKEN")
    if "/" not in repo:
        raise StoreError("CAMPUSMATE_DATA_REPO 格式应为 用户名/仓库名")
    return token, repo, branch


def sanitize_error(exc: BaseException) -> str:
    """把异常转成不含令牌的安全中文说明。"""
    token = ""
    try:
        token = _config()[0]
    except StoreError:
        pass
    text = str(exc)
    if token:
        text = text.replace(token, "<已隐藏>")
    # 即使配置读取失败，也兜底遮蔽常见令牌前缀。
    import re

    text = re.sub(r"github_pat_[A-Za-z0-9_]+", "<已隐藏>", text)
    text = re.sub(r"gh[pousr]_[A-Za-z0-9_]+", "<已隐藏>", text)
    return text.strip() or exc.__class__.__name__


def _request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[Any, dict[str, str]]:
    """发起一次 GitHub API 请求，返回 (JSON 响应, 响应头)。"""
    token, _, _ = _config()
    url = API_ROOT + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "CampusMate")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            raw = resp.read().decode("utf-8")
            payload = json.loads(raw) if raw else {}
            return payload, dict(resp.headers)
    except urllib.error.HTTPError as exc:
        detail = _read_error_message(exc)
        if exc.code == 404 and "repository" not in detail.lower():
            raise NotFound("云端还没有这个文件") from exc
        if exc.code in (409, 412):
            raise Conflict("云端数据已被其他设备更新") from exc
        raise StoreError(_explain_http_error(exc.code, detail)) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise StoreError("连接 GitHub 失败：" + sanitize_error(exc)) from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StoreError("GitHub API 返回内容无法解析：" + sanitize_error(exc)) from exc


def _contents_path(repo: str, branch: str, file_path: str) -> str:
    """构造 contents API 路径，file_path 必须是简单相对路径。"""
    if not file_path or file_path.startswith("/") or ".." in file_path.split("/"):
        raise StoreError("文件路径不合法")
    return f"/repos/{repo}/contents/{file_path}?ref={branch}"


def get_file(file_path: str) -> dict:
    """读取文件，返回 {"content": bytes, "sha": str}。"""
    _, repo, branch = _config()
    payload, _ = _request("GET", _contents_path(repo, branch, file_path))
    if not isinstance(payload, dict) or payload.get("encoding") != "base64":
        raise StoreError("GitHub 文件内容格式不符合预期")
    try:
        content = base64.b64decode(payload.get("content", ""))
    except (ValueError, TypeError) as exc:
        raise StoreError("GitHub 文件内容解码失败") from exc
    sha = str(payload.get("sha") or "")
    if not sha:
        raise StoreError("GitHub 文件缺少版本标识")
    return {"content": content, "sha": sha}


def put_file(
    file_path: str,
    content: bytes,
    message: str,
    sha: str | None = None,
    only_if_absent: bool = False,
) -> dict:
    """创建或更新文件。sha 为 None 表示新建；only_if_absent 用 412 防重名。"""
    _, repo, branch = _config()
    if not isinstance(content, bytes):
        raise StoreError("文件内容必须是字节")
    if len(content) > 5 * 1024 * 1024:
        raise StoreError("文件超过 5 MB，已拒绝写入")
    body: dict[str, Any] = {
        "message": message,
        "content": base64.b64encode(content).decode("ascii"),
        "branch": branch,
    }
    if sha:
        body["sha"] = sha
    headers = {"If-None-Match": "*"} if only_if_absent else None
    try:
        payload, _ = _request("PUT", _contents_path(repo, branch, file_path), body, headers)
    except NotFound as exc:
        raise StoreError(
            f"写入失败：仓库 {repo} 或分支 {branch} 不存在。"
            "请核对 Secrets 里的 CAMPUSMATE_DATA_REPO（用户名/仓库名）与 CAMPUSMATE_DATA_BRANCH。"
        ) from exc
    new_sha = str((payload.get("content") or {}).get("sha") or "")
    return {"sha": new_sha, "content": payload}


def fetch_user_record(key: str) -> tuple[dict, str]:
    """读取用户记录，返回 (记录 dict, blob sha)。"""
    raw = get_file(f"users/{key}.json")
    try:
        record = json.loads(raw["content"].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StoreError("云端账号记录损坏，请管理员检查") from exc
    if not isinstance(record, dict):
        raise StoreError("云端账号记录格式错误")
    return record, raw["sha"]


def _is_duplicate_write(exc: BaseException) -> bool:
    """判断异常是否表示「文件已存在」：GitHub 对无 sha 的覆盖写入回 422。"""
    text = str(exc).lower()
    if "already exists" in text:
        return True
    return "sha" in text and "supplied" in text


def create_user_record(key: str, record: dict) -> str:
    """新建用户记录；重名时抛 Conflict。

    GitHub 的 Contents API 不认 If-None-Match，对已存在的文件不带 sha 写入会返回
    422（'"sha" wasn't supplied'）。所以重名必须靠先读一次判断，422 只作并发兜底。
    """
    path = f"users/{key}.json"
    try:
        get_file(path)
    except NotFound:
        pass
    else:
        raise Conflict("该用户名已被注册")
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    try:
        result = put_file(path, payload, f"CampusMate 注册用户 {key}", only_if_absent=True)
    except Conflict:
        raise
    except StoreError as exc:
        if _is_duplicate_write(exc):
            raise Conflict("该用户名已被注册") from exc
        raise
    return result["sha"]


def update_user_record(key: str, record: dict, sha: str) -> str:
    """带 blob SHA 更新用户记录，防止覆盖其他设备的修改。"""
    payload = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    result = put_file(f"users/{key}.json", payload, f"CampusMate 同步用户 {key}", sha=sha)
    return result["sha"]
