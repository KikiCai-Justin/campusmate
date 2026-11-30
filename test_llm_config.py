"""多服务商 LLM 配置与自检测试：预设、优先级、脱敏、连通性守卫。

测试全部使用假密钥，并通过 monkeypatch 隔离环境变量 / .env / secrets，
不会读到本机真实配置，也不会发起任何网络请求。
"""

from __future__ import annotations

import pytest

from agent import llm as llm_mod
from agent.llm import (
    BUILD_TAG,
    PROVIDERS,
    MockLLM,
    OpenAICompatibleLLM,
    _CFG_KEYS,
    _classify_api_error,
    _sanitize_error_text,
    build_llm,
    describe_config,
    test_connection as ping_llm,
)

FAKE_KEY = "sk-fake-1234567890abcdef"


@pytest.fixture
def clean_cfg(monkeypatch):
    """清空所有 CAMPUSMATE_* 环境变量与文件配置，保证断言不受本机影响。"""
    for key in _CFG_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(llm_mod, "_read_dotenv", lambda: {})
    monkeypatch.setattr(llm_mod, "_read_streamlit_secrets", lambda: {})
    return monkeypatch


def test_provider_presets_are_complete():
    """四家预设都必须有端点、模型、独立密钥字段，且端点走 HTTPS。"""
    assert set(PROVIDERS) == {"deepseek", "zhipu", "qwen", "openai"}
    for meta in PROVIDERS.values():
        assert meta["base_url"].startswith("https://")
        assert meta["model"]
        assert meta["key_field"].startswith("CAMPUSMATE_")


def test_describe_config_defaults_to_mock_without_key(clean_cfg):
    cfg = describe_config()
    assert cfg["mode"] == "mock"
    assert cfg["key_configured"] is False
    assert cfg["key_source"] == "未配置"
    assert cfg["available_providers"] == []
    assert cfg["build_tag"] == BUILD_TAG


def test_describe_config_never_leaks_key(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_LLM", "real")
    clean_cfg.setenv("CAMPUSMATE_PROVIDER", "deepseek")
    clean_cfg.setenv("CAMPUSMATE_DEEPSEEK_API_KEY", FAKE_KEY)
    cfg = describe_config()

    assert cfg["mode"] == "real"
    assert cfg["provider"] == "deepseek"
    assert cfg["provider_label"] == "DeepSeek"
    assert cfg["base_url"] == "https://api.deepseek.com/v1"
    assert cfg["model"] == "deepseek-chat"
    assert cfg["key_configured"] is True
    assert cfg["key_source"] == "环境变量"
    assert cfg["available_providers"] == ["deepseek"]
    assert FAKE_KEY not in repr(cfg)
    assert "1234567890" not in repr(cfg)


def test_describe_config_lists_all_configured_providers(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_ZHIPU_API_KEY", FAKE_KEY)
    clean_cfg.setenv("CAMPUSMATE_QWEN_API_KEY", FAKE_KEY)
    cfg = describe_config()
    assert set(cfg["available_providers"]) == {"zhipu", "qwen"}


def test_override_takes_priority_over_config(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_PROVIDER", "deepseek")
    cfg = describe_config("qwen")
    assert cfg["provider"] == "qwen"
    assert cfg["base_url"] == PROVIDERS["qwen"]["base_url"]


def test_config_priority_secrets_over_env(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_LLM", "mock")
    clean_cfg.setattr(
        llm_mod, "_read_streamlit_secrets",
        lambda: {"CAMPUSMATE_LLM": "real", "CAMPUSMATE_PROVIDER": "zhipu"},
    )
    assert describe_config()["mode"] == "real"
    assert describe_config()["provider"] == "zhipu"


def test_invalid_mode_and_provider_fall_back_safely(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_LLM", "not-a-mode")
    clean_cfg.setenv("CAMPUSMATE_PROVIDER", "not-a-provider")
    cfg = describe_config()
    assert cfg["mode"] == "mock"
    assert cfg["provider"] == "custom"
    assert isinstance(build_llm(), MockLLM)


def test_real_llm_uses_provider_preset_and_specific_key(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_LLM", "real")
    clean_cfg.setenv("CAMPUSMATE_PROVIDER", "zhipu")
    clean_cfg.setenv("CAMPUSMATE_ZHIPU_API_KEY", FAKE_KEY)
    # 通用 BASE_URL 故意写错，验证选定服务商后不会被它带偏
    clean_cfg.setenv("CAMPUSMATE_BASE_URL", "https://wrong.example/v1")

    instance = build_llm()
    assert isinstance(instance, OpenAICompatibleLLM)
    assert instance.provider == "zhipu"
    assert instance.base_url == "https://open.bigmodel.cn/api/paas/v4"
    assert instance.model == "glm-4-plus"
    assert instance.api_key == FAKE_KEY


def test_custom_provider_uses_generic_base_url(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_LLM", "real")
    clean_cfg.setenv("CAMPUSMATE_PROVIDER", "custom")
    clean_cfg.setenv("CAMPUSMATE_API_KEY", FAKE_KEY)
    clean_cfg.setenv("CAMPUSMATE_BASE_URL", "https://my-endpoint.example/v1")
    clean_cfg.setenv("CAMPUSMATE_MODEL", "my-model")

    instance = build_llm()
    assert instance.provider == "custom"
    assert instance.base_url == "https://my-endpoint.example/v1"
    assert instance.model == "my-model"


def test_generic_key_still_works_as_fallback(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_LLM", "real")
    clean_cfg.setenv("CAMPUSMATE_PROVIDER", "qwen")
    clean_cfg.setenv("CAMPUSMATE_API_KEY", FAKE_KEY)
    instance = build_llm()
    assert instance.api_key == FAKE_KEY
    assert describe_config()["key_configured"] is True


def test_build_llm_defaults_to_mock(clean_cfg):
    assert isinstance(build_llm(), MockLLM)


def test_ping_refuses_in_mock_mode_without_network(clean_cfg):
    ok, message = ping_llm()
    assert ok is False
    assert "Mock" in message


def test_ping_reports_missing_key_without_network(clean_cfg):
    clean_cfg.setenv("CAMPUSMATE_LLM", "real")
    clean_cfg.setenv("CAMPUSMATE_PROVIDER", "deepseek")
    ok, message = ping_llm("deepseek")
    assert ok is False
    assert "尚未配置" in message
    assert FAKE_KEY not in message


def test_sanitize_error_text_removes_key_and_bearer_token():
    raw = (
        "401 unauthorized: api_key=sk-live-abcdef123456 "
        "Authorization: Bearer abcdef1234567890 sk-abcdef1234567890"
    )
    cleaned = _sanitize_error_text(raw)
    assert "abcdef123456" not in cleaned
    assert "sk-live" not in cleaned
    assert "***" in cleaned


def test_error_classification_maps_to_chinese_hints():
    class AuthenticationError(Exception):
        pass

    class APIConnectionError(Exception):
        pass

    assert _classify_api_error(AuthenticationError("nope"))[0] == "auth"
    assert _classify_api_error(APIConnectionError("nope"))[0] == "network"
    kind, message = _classify_api_error(RuntimeError(f"boom {FAKE_KEY}"))
    assert kind == "unknown"
    assert FAKE_KEY not in message
