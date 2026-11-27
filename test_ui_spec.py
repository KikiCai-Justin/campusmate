"""UI 统一规范测试：设计令牌、类名兼容、幂等注入、单页样式、组件复用。

只做字符串/元素级断言，不依赖真实浏览器 CSS 渲染。
使用 tmp_path + monkeypatch 替换 db.DB_PATH，不污染主库。
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from database import db
from pages import report, ui

ROOT = Path(__file__).resolve().parent


@pytest.fixture
def testdb(tmp_path, monkeypatch):
    path = tmp_path / "ui_spec.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db(path)
    return path


def _style_count(at) -> int:
    return sum(1 for m in at.markdown if "<style>" in m.value)


# 入口先自增 run seq，再让页面连续调用两次 inject_css（模拟「入口 + 页面」双调用）
_SEQ_SOURCE = """
import streamlit as st
from pages.ui import inject_css
st.session_state["_cm_run_seq"] = st.session_state.get("_cm_run_seq", 0) + 1
inject_css()
inject_css()
"""


# ============ 设计令牌 ============

def test_css_has_root_variables():
    assert ":root" in ui._CSS
    required = (
        "cm-primary", "cm-primary-soft", "cm-primary-border", "cm-primary-deep",
        "cm-text", "cm-text-strong", "cm-muted", "cm-muted-2",
        "cm-white", "cm-surface", "cm-border", "cm-border-soft",
        "cm-radius-sm", "cm-radius-md", "cm-radius-lg", "cm-radius-xl",
        "cm-radius-chip", "cm-radius-pill",
        "cm-shadow-1", "cm-shadow-2", "cm-shadow-hover",
        "cm-fs-xs", "cm-fs-sm", "cm-fs-base", "cm-fs-md", "cm-fs-lg",
        "cm-fs-xl", "cm-fs-title", "cm-content-width", "cm-bp-mobile",
    )
    missing = [name for name in required if f"--{name}:" not in ui._CSS]
    assert not missing, missing


def test_primary_hex_only_defined_once():
    """主色字面量只在 :root 出现一次，其余全部走变量。"""
    assert ui._CSS.count("#4F46E5") == 1
    assert ui._CSS.count("var(--cm-primary)") >= 12


def test_all_cm_classes_preserved():
    """页面用到的 cm- 类名必须仍被 _CSS 定义，防止变量化时误删。"""
    used: set[str] = set()
    for path in (ROOT / "pages").glob("*.py"):
        if path.name == "ui.py":
            continue
        source = path.read_text(encoding="utf-8")
        # (?<!-) 排除 CSS 变量名里的 --cm-*，只取类名
        used.update(re.findall(r"(?<!-)cm-[a-z][a-z0-9-]*", source))
    assert used
    missing = sorted(name for name in used if name not in ui._CSS)
    assert not missing, missing


def test_new_helper_classes_exist():
    assert ".cm-card--accent" in ui._CSS
    assert ".cm-draft-title" in ui._CSS
    assert "[data-testid=\"stNotification\"]" in ui._CSS


# ============ 幂等注入 ============

def test_inject_css_idempotent_single_run():
    at = AppTest.from_string(_SEQ_SOURCE, default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert _style_count(at) == 1


def test_inject_css_survives_rerun():
    """rerun 后仍要注入一次：防「永久布尔」导致样式丢失。"""
    at = AppTest.from_string(_SEQ_SOURCE, default_timeout=20).run()
    at.run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert _style_count(at) == 1


@pytest.mark.parametrize(
    "module,func",
    [
        ("pages.home", "home_page"),
        ("pages.data_center", "data_center_page"),
        ("pages.schedule", "schedule_page"),
        ("pages.tasks_center", "tasks_center_page"),
        ("pages.chat", "chat_page"),
        ("pages.report", "report_page"),
    ],
)
def test_single_page_has_css(testdb, module, func):
    """单页直跑（没有入口）也必须自带全局样式。"""
    source = f"from {module} import {func}\n{func}()\n"
    at = AppTest.from_string(source, default_timeout=30).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    assert _style_count(at) == 1


# ============ 组件与文案统一 ============

def test_notify_helpers_keep_prefixes():
    source = (
        "from pages.ui import notify_success, notify_error\n"
        "notify_success('保存')\n"
        "notify_error('导入', '文件损坏')\n"
    )
    at = AppTest.from_string(source, default_timeout=20).run()
    assert not at.exception, [str(e.value) for e in at.exception]
    # AppTest 会把反馈条的 emoji 图标剥离，因此这里断言文案，再回源码确认前缀。
    assert any("保存成功" in s.value for s in at.success)
    assert any("导入失败：文件损坏" in e.value for e in at.error)
    ui_source = inspect.getsource(ui)
    assert 'f"✅ {action}成功"' in ui_source
    assert 'f"❌ {action}失败：{error}"' in ui_source


def test_report_card_is_shared_component():
    assert report._card is ui.card


def test_form_submit_buttons_primary():
    source = inspect.getsource(report)
    assert 'st.form_submit_button("保存记录", type="primary")' in source
    assert 'st.form_submit_button("保存目标", type="primary")' in source


def test_accent_class_replaces_inline_style():
    for name in ("pages/chat.py", "pages/report.py"):
        source = (ROOT / name).read_text(encoding="utf-8")
        assert "border-left:4px solid #4F46E5" not in source
        assert "cm-card--accent" in source


def test_report_titles_have_no_emoji():
    source = (ROOT / "pages/report.py").read_text(encoding="utf-8")
    assert "📊 学习复盘" not in source
    assert "⏱️ 学习计时器" not in source
    assert 'st.title("学习复盘")' in source
