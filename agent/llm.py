"""LLM 双模式：Mock（离线可测）与 OpenAI 兼容 API（支持中文与工具调用）。

统一返回 LLMResponse，把「文本回复 / 工具调用 / 错误」三类结果分开，
调用方无需关心底层是模拟还是真实 API。

安全约定：
- API Key 只从参数、环境变量、.env 或 Streamlit secrets 读取，绝不写死在代码里。
- 本模块绝不打印或返回 API Key 本身，只返回错误类别与可展示的中文提示。
- describe_config() 只返回「是否已配置」和来源，不返回任何密钥片段。
- openai / python-dotenv 均为可选依赖：未安装时 Mock 模式仍可运行。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .extract import parse_tool_arguments

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 构建标识：改一次代码就更新一次，用于一眼确认云端跑的是不是最新版本
BUILD_TAG = "2026-11-30a"

# 服务商预设：填 CAMPUSMATE_PROVIDER 即可切换，端点与默认模型不用手抄
PROVIDERS: dict[str, dict[str, str]] = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "key_field": "CAMPUSMATE_DEEPSEEK_API_KEY",
    },
    "zhipu": {
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-plus",
        "key_field": "CAMPUSMATE_ZHIPU_API_KEY",
    },
    "qwen": {
        "label": "通义千问",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "key_field": "CAMPUSMATE_QWEN_API_KEY",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "key_field": "CAMPUSMATE_OPENAI_API_KEY",
    },
}
CUSTOM_PROVIDER = "custom"


@dataclass
class LLMResponse:
    """一次模型调用的结果。三选一：text / tool_calls / error。"""

    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    error: str | None = None          # 面向用户的中文说明
    error_kind: str = ""              # config/auth/network/protocol/invalid/unknown

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def has_tool_call(self) -> bool:
        return bool(self.tool_calls)


class BaseLLM:
    """所有 LLM 实现的统一接口。"""

    mode = "base"

    def chat(
        self,
        system: str,
        messages: list[dict],
        tools: list[dict] | None = None,
    ) -> LLMResponse:
        raise NotImplementedError


class MockLLM(BaseLLM):
    """离线模拟：无需网络、无需 API Key，用于测试与演示。

    responses 可预设脚本，每项是一个 dict（会被包装成 LLMResponse）
    或字符串（当作纯文本回复）。预设用尽后走内置规则。
    """

    mode = "mock"

    def __init__(self, responses: list[Any] | None = None):
        self.responses = list(responses or [])
        self.calls: list[dict] = []   # 记录调用，便于测试断言

    def _scripted(self) -> LLMResponse | None:
        if not self.responses:
            return None
        item = self.responses.pop(0)
        if isinstance(item, LLMResponse):
            return item
        if isinstance(item, dict):
            return LLMResponse(
                text=item.get("text", ""),
                tool_calls=item.get("tool_calls", []),
                error=item.get("error"),
                error_kind=item.get("error_kind", ""),
            )
        return LLMResponse(text=str(item))

    def chat(self, system, messages, tools=None) -> LLMResponse:
        self.calls.append({"system": system, "messages": messages, "tools": tools})
        scripted = self._scripted()
        if scripted is not None:
            return scripted

        # 规则式兜底：取最后一条用户消息
        last = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                last = str(m.get("content", ""))
                break

        from .extract import looks_like_task_request

        # Agent 演示：工具清单里有 Agent 的 6 个工具时，走简单的规则式多步模拟
        tool_names = {
            t.get("function", {}).get("name", "")
            for t in (tools or [])
            if isinstance(t, dict)
        }
        if "get_tasks" in tool_names and "get_free_time" in tool_names:
            return _mock_agent_step(last, self.calls, tool_names)

        if looks_like_task_request(last) and tools:
            tool_call = {
                "name": "extract_task_info",
                "arguments": {
                    "title": last.strip()[:40],
                    "description": "",
                    "deadline": "",
                    "priority": "medium",
                },
            }
            return LLMResponse(
                tool_calls=[tool_call],
                text="我已从你的描述中识别出任务信息，请在页面确认。",
            )
        return LLMResponse(text=f"（模拟回复）我收到你的消息了：{last[:60]}")


def _mock_agent_step(text: str, calls: list[dict], tool_names: set[str]) -> LLMResponse:
    """Agent 演示用的确定性规则：查任务 → 查课表 → 算空闲 → 收集划 → 总结。

    每次调用看 history 里已注入的工具结果数，决定下一步，形成多步闭环。
    """
    history = calls[-1]["messages"] if calls else []
    observed = [m["content"] for m in history if "【工具执行结果" in m.get("content", "")]
    count = len(observed)
    # 写操作已在确认后执行完毕 → 直接收尾，不再继续调工具
    if any("【工具执行结果 add_task" in m or "【工具执行结果 update_task" in m
           for m in observed):
        return LLMResponse(text="任务已按你的要求处理完成，数据已真实写入本地数据库。")
    if count == 0:
        import re
        create_words = ("加个", "创建", "新建", "记一下", "提醒我", "添加", "加一个", "建个")
        if any(w in text for w in create_words):
            title = re.sub(r"^(帮我|请|给)?(加个|加一个|创建|新建|记一下|提醒我|添加|建个)(一个)?", "", text).strip()[:40] or "新任务"
            return LLMResponse(
                text="我来帮你创建这个任务。",
                tool_calls=[{"name": "add_task", "arguments": {
                    "title": title, "deadline": "", "priority": "medium",
                }}],
            )
        return LLMResponse(
            text="先看一下你当前的待办任务。",
            tool_calls=[{"name": "get_tasks", "arguments": {}}],
        )
    if count == 1:
        return LLMResponse(
            text="再查一下今天的课程安排。",
            tool_calls=[{"name": "get_calendar", "arguments": {}}],
        )
    if count == 2:
        return LLMResponse(
            text="基于课表计算一下空闲时间。",
            tool_calls=[{"name": "get_free_time", "arguments": {"date": _today_str()}}],
        )
    if count == 3:
        return LLMResponse(
            text="根据空闲时间生成一份学习计划。",
            tool_calls=[{"name": "create_study_plan", "arguments": {
                "goal": "按你的需求安排学习", "date": _today_str(),
            }}],
        )
    return LLMResponse(
        text=(
            f"我帮你梳理了一下：先查了任务与课程，再算了今天的空闲时间并生成学习计划。"
            f"所有数据都来自本地数据库的真实查询结果，没有虚构内容。"
        )
    )


def _today_str() -> str:
    from datetime import date
    return date.today().isoformat()


class OpenAICompatibleLLM(BaseLLM):
    """OpenAI 兼容 SDK：可接 OpenAI / DeepSeek / 通义 / 智谱等支持工具调用的端点。"""

    mode = "real"

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
        provider: str | None = None,
    ):
        # 优先级：显式参数 > 统一配置（Streamlit secrets > 环境变量 > .env）> 服务商预设
        cfg = _read_config()
        self.provider = _resolve_provider(cfg, provider)
        preset = PROVIDERS.get(self.provider, {})

        # 服务商专用 Key 优先，其次兼容旧的通用 CAMPUSMATE_API_KEY
        fallback_key = (
            cfg.get(preset.get("key_field", ""), "")
            or cfg.get("CAMPUSMATE_API_KEY", "")
        )
        self.api_key = (api_key or fallback_key).strip()
        # 选定服务商后以预设端点为准，避免通用 BASE_URL 把请求发错地方；
        # 想用自定义端点就把 provider 设为 custom 并显式传 base_url。
        self.base_url = (
            base_url
            or preset.get("base_url", "")
            or cfg.get("CAMPUSMATE_BASE_URL", "")
            or "https://api.openai.com/v1"
        ).strip()
        self.model = (
            model
            or cfg.get("CAMPUSMATE_MODEL", "")
            or preset.get("model", "")
            or "gpt-4o-mini"
        ).strip()
        self.timeout = timeout
        self._client = None

    @property
    def provider_label(self) -> str:
        return PROVIDERS.get(self.provider, {}).get("label", "自定义端点")

    def ping(self) -> LLMResponse:
        """最小化连通性验证：单句、无工具、不触碰任何业务数据。"""
        return self.chat(
            "你是连通性测试助手，只回复「正常」两个字，不要说别的。",
            [{"role": "user", "content": "连通性测试，请按系统提示回复。"}],
        )

    def _get_client(self):
        """懒加载 SDK：只在真实调用时 import，Mock 模式不需要安装。"""
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise _LLMError("config", "尚未配置 API Key，请在 .env 或 Streamlit secrets 中设置")
        try:
            from openai import OpenAI
        except ImportError:
            raise _LLMError(
                "config",
                "未安装 openai 库，请运行：pip install openai python-dotenv",
            )
        self._client = OpenAI(api_key=self.api_key, base_url=self.base_url, timeout=self.timeout)
        return self._client

    def chat(self, system, messages, tools=None) -> LLMResponse:
        try:
            client = self._get_client()
        except _LLMError as exc:
            return LLMResponse(error=exc.message, error_kind=exc.kind)

        payload = [{"role": "system", "content": system}] + [
            {"role": m.get("role", "user"), "content": m.get("content", "")}
            for m in messages
            if m.get("role") in ("user", "assistant")
        ]
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": payload,
            "temperature": 0.3,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        try:
            response = client.chat.completions.create(**kwargs)
        except Exception as exc:  # SDK 异常类型多，统一在这里分类
            kind, message = _classify_api_error(exc)
            return LLMResponse(error=message, error_kind=kind)

        try:
            choice = response.choices[0]
            message = choice.message
        except (AttributeError, IndexError, TypeError):
            return LLMResponse(
                error="模型返回内容格式异常，请稍后重试或换一个模型",
                error_kind="invalid",
            )

        tool_calls = []
        for call in getattr(message, "tool_calls", None) or []:
            try:
                tool_calls.append({
                    "name": call.function.name,
                    "arguments": parse_tool_arguments(call.function.arguments),
                })
            except (AttributeError, TypeError):
                tool_calls.append({"name": "", "arguments": {}})

        text = getattr(message, "content", "") or ""
        if not text and not tool_calls:
            return LLMResponse(
                error="模型没有返回有效内容，请换个说法再试一次",
                error_kind="invalid",
            )
        return LLMResponse(text=text, tool_calls=tool_calls)


class _LLMError(Exception):
    def __init__(self, kind: str, message: str):
        self.kind = kind
        self.message = message
        super().__init__(message)


def _read_dotenv() -> dict[str, str]:
    """读项目根目录 .env，不覆盖已有环境变量；未装 dotenv 时用极简解析。"""
    path = PROJECT_ROOT / ".env"
    if not path.exists():
        return {}
    result: dict[str, str] = {}
    try:
        from dotenv import dotenv_values
        result = {k: (v or "") for k, v in dotenv_values(path).items()}
    except ImportError:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                result[k.strip()] = v.strip().strip('"').strip("'")
    return result


def _read_streamlit_secrets() -> dict[str, str]:
    """读 Streamlit secrets（本地 .streamlit/secrets.toml 或云端注入）。"""
    try:
        import streamlit as st
        secrets = st.secrets
        keys = (
            "CAMPUSMATE_LLM", "CAMPUSMATE_PROVIDER",
            "CAMPUSMATE_API_KEY", "CAMPUSMATE_BASE_URL", "CAMPUSMATE_MODEL",
            *(meta["key_field"] for meta in PROVIDERS.values()),
        )
        return {key: str(secrets[key]).strip() for key in keys if key in secrets}
    except Exception:
        return {}


_CFG_KEYS = (
    "CAMPUSMATE_LLM", "CAMPUSMATE_PROVIDER",
    "CAMPUSMATE_API_KEY", "CAMPUSMATE_BASE_URL", "CAMPUSMATE_MODEL",
    *(meta["key_field"] for meta in PROVIDERS.values()),
)


def _read_config() -> dict[str, str]:
    """统一读取配置，优先级：Streamlit secrets > 环境变量 > .env。

    只收集 CAMPUSMATE_* 白名单字段，绝不把无关环境变量带进客户端。
    """
    from_dotenv = {k: v.strip() for k, v in _read_dotenv().items() if k in _CFG_KEYS}
    from_env = {k: v.strip() for k, v in os.environ.items() if k in _CFG_KEYS}
    from_secrets = {k: v for k, v in _read_streamlit_secrets().items() if k in _CFG_KEYS}
    merged = {**from_dotenv, **from_env, **from_secrets}
    return {k: v for k, v in merged.items() if v}


def _resolve_provider(cfg: dict[str, str], override: str | None = None) -> str:
    """确定当前服务商；显式 override > 配置 > 默认 custom。"""
    raw = (override or cfg.get("CAMPUSMATE_PROVIDER") or CUSTOM_PROVIDER).strip().lower()
    return raw if raw in PROVIDERS or raw == CUSTOM_PROVIDER else CUSTOM_PROVIDER


def describe_config(override: str | None = None) -> dict:
    """给页面用的脱敏配置摘要：不含任何密钥明文或片段。

    返回字段：mode / provider / provider_label / base_url / model /
    key_configured / key_source / available_providers / build_tag。
    """
    cfg = _read_config()
    mode = (cfg.get("CAMPUSMATE_LLM") or "mock").strip().lower()
    if mode not in ("mock", "real"):
        mode = "mock"
    provider = _resolve_provider(cfg, override)
    preset = PROVIDERS.get(provider, {})

    from_env: dict[str, str] = {
        k: v.strip() for k, v in os.environ.items()
        if k in _CFG_KEYS and v.strip()
    }
    from_dotenv = _read_dotenv()
    from_secrets = _read_streamlit_secrets()

    key_field = preset.get("key_field", "CAMPUSMATE_API_KEY")

    def _source(field: str) -> str:
        if from_secrets.get(field):
            return "Streamlit secrets"
        if from_env.get(field):
            return "环境变量"
        if from_dotenv.get(field):
            return ".env 文件"
        return "未配置"

    configured = [
        name for name, meta in PROVIDERS.items()
        if any(src.get(meta["key_field"]) for src in (from_secrets, from_env, from_dotenv))
    ]
    if not preset and (from_secrets.get("CAMPUSMATE_API_KEY")
                       or from_env.get("CAMPUSMATE_API_KEY")
                       or from_dotenv.get("CAMPUSMATE_API_KEY")):
        configured.append(CUSTOM_PROVIDER)

    sources = (from_secrets, from_env, from_dotenv)
    specific = any(src.get(key_field) for src in sources)
    generic = any(src.get("CAMPUSMATE_API_KEY") for src in sources)
    has_key = specific or generic
    return {
        "mode": mode,
        "provider": provider,
        "provider_label": preset.get("label", "自定义端点"),
        # 与 OpenAICompatibleLLM 一致：选定服务商后以预设端点为准
        "base_url": preset.get("base_url") or cfg.get("CAMPUSMATE_BASE_URL")
                     or "https://api.openai.com/v1",
        "model": cfg.get("CAMPUSMATE_MODEL") or preset.get("model") or "gpt-4o-mini",
        "key_configured": has_key,
        "key_source": _source(key_field if specific else "CAMPUSMATE_API_KEY")
                       if has_key else "未配置",
        "available_providers": configured,
        "build_tag": BUILD_TAG,
    }


def test_connection(provider: str | None = None, timeout: float = 15.0) -> tuple[bool, str]:
    """真实调用一次模型验证连通性；返回 (是否成功, 可展示的中文说明)。

    不读取也不写入任何业务数据，密钥不会出现在返回值里。
    """
    cfg = _read_config()
    mode = (cfg.get("CAMPUSMATE_LLM") or "mock").strip().lower()
    if mode != "real":
        return False, "当前是 Mock 离线模式，请先把 CAMPUSMATE_LLM 设为 real"
    llm = OpenAICompatibleLLM(provider=provider, timeout=timeout)
    if not llm.api_key:
        return False, f"尚未配置 {llm.provider_label} 的 API Key，请在 .env 或 Streamlit secrets 中设置"
    response = llm.ping()
    if not response.ok:
        return False, f"{llm.provider_label} 连接失败（{response.error_kind}）：{response.error}"
    brief = (response.text or "").strip().replace("\n", " ")[:40]
    return True, f"{llm.provider_label} 连通成功，模型 `{llm.model}` 已响应" + (f"：{brief}" if brief else "")


def _sanitize_error_text(text: str) -> str:
    """脱敏异常文本：擦除密钥、Bearer 令牌、Authorization 头，防止回显到界面/日志。"""
    if not text:
        return ""
    # sk-xxx、各类形似 key 的长串（OpenAI/DeepSeek/通义/智谱等常见前缀）
    text = re.sub(r"\b(sk|pk)-[A-Za-z0-9_\-]{8,}", r"\1-***", text, flags=re.I)
    # Bearer <token>
    text = re.sub(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{8,}", "Bearer ***", text)
    # api_key=xxx / api-key: xxx / Authorization: xxx
    text = re.sub(
        r"(?i)\b(api[_-]?key|authorization|token)\s*[:=]\s*['\"]?[A-Za-z0-9._\-]{6,}",
        r"\1=***",
        text,
    )
    return text


def _classify_api_error(exc: Exception) -> tuple[str, str]:
    """把 SDK 异常映射为错误类别与中文提示（不暴露 Key 或请求头）。"""
    name = type(exc).__name__.lower()
    text = str(exc)
    if "authentication" in name or "permission" in name or "401" in text or "403" in text:
        return "auth", "API Key 无效或没有权限，请检查配置后重试"
    if "timeout" in name or "connection" in name or "network" in name or "apiconnection" in name:
        return "network", "网络连接失败或请求超时，请检查网络后重试"
    if "ratelimit" in name or "429" in text:
        return "network", "调用过于频繁，请稍后再试"
    if "badrequest" in name or "400" in text:
        return "invalid", "请求参数有误，请换一个说法或检查模型是否支持工具调用"
    # 兜底分支也必须脱敏：未知异常可能带出请求头里的密钥
    return "unknown", f"模型调用失败：{_sanitize_error_text(text)[:120]}"


def build_llm(provider: str | None = None) -> BaseLLM:
    """按 CAMPUSMATE_LLM 选择模式；未配置时默认 mock（零成本、可离线）。

    provider 可临时覆盖配置里的服务商，用于页面上的手动切换。
    """
    mode = _read_config().get("CAMPUSMATE_LLM", "mock").strip().lower()
    if mode == "real":
        return OpenAICompatibleLLM(provider=provider)
    return MockLLM()
