"""Cursor/Grok runtime: materialize команд и доставка path A (AGENTS.md + rules)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from ai_ops_kit.shared.generate_runtime import RUNTIMES, generate
from installer import delivery_ops

_INSTALLER_DIR = Path(delivery_ops.__file__).resolve().parent
if str(_INSTALLER_DIR) not in sys.path:
    sys.path.insert(0, str(_INSTALLER_DIR))


@pytest.mark.unit
def test_registry_includes_cursor_and_grok_runtimes():
    assert "cursor" in RUNTIMES
    assert "grok" in RUNTIMES


@pytest.mark.unit
def test_materialize_runtime_uses_child_config_not_cwd(tmp_path, monkeypatch):
    """Parent dogfood (cwd grok-only) не должен обнулять claude-команды при init в child."""
    (tmp_path / ".ai-ops.yaml").write_text(
        "parent:\n  installed_version: \"4.0.0\"\nruntimes:\n  default: claude-code\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        delivery_ops,
        "_child_cfg_data",
        lambda: {"runtimes": {"configured": ["grok"]}},
    )
    out = delivery_ops.materialize_runtime(tmp_path)
    assert out["claude_commands"] >= 14


@pytest.mark.unit
def test_materialize_cursor_commands_when_configured(tmp_path):
    (tmp_path / ".ai-ops.yaml").write_text(
        "parent:\n  installed_version: \"4.0.0\"\nruntimes:\n  configured: [cursor]\n",
        encoding="utf-8",
    )
    delivery_ops.materialize_runtime(tmp_path)
    dst = tmp_path / ".cursor" / "commands" / "ai-engineering.md"
    assert dst.is_file(), "команды должны материализоваться в .cursor/commands/"
    text = dst.read_text(encoding="utf-8")
    assert "requirements-writer" in text


@pytest.mark.unit
def test_cursor_adapter_skipped_without_runtime(tmp_path, monkeypatch):
    import ai_ops
    import cursor_runtime_setup

    monkeypatch.setattr(cursor_runtime_setup, "_cursor_runtime_layer_active", lambda: False)
    res = ai_ops._core()._install_cursor_runtime_adapter(tmp_path)
    assert res.get("skipped") == "runtime-not-configured"


@pytest.mark.unit
def test_cursor_adapter_writes_agents_and_rules(tmp_path, monkeypatch):
    import ai_ops
    import cursor_runtime_setup

    # Вызов через рабочий фасад заново привязывает контекст установщика. Прямой
    # импорт под-хаба наследует PKG временного установщика из предыдущего теста.
    monkeypatch.setattr(cursor_runtime_setup, "_cursor_runtime_layer_active", lambda: True)
    res = ai_ops._core()._install_cursor_runtime_adapter(tmp_path)
    assert res.get("skipped") is None
    agents = tmp_path / "AGENTS.md"
    assert agents.is_file()
    body = agents.read_text(encoding="utf-8")
    assert "AI-OPS-COMMUNICATION-POLICY:BEGIN" in body
    assert "AI Ops: как разговаривать с человеком" in body
    rules = tmp_path / ".cursor" / "rules" / "ai-ops-kit.mdc"
    assert rules.is_file()
    assert "alwaysApply: true" in rules.read_text(encoding="utf-8")


@pytest.mark.unit
def test_xai_provider_resolves():
    from ai_ops_kit.providers import provider_calls

    assert "xai" in provider_calls.OPENAI_COMPATIBLE_VENDORS
    p = provider_calls.make_provider("xai", model=None)
    assert getattr(p, "shape", {})["provider"] == "xai"


@pytest.mark.unit
def test_generate_filter_cursor_only(tmp_path):
    only = generate(tmp_path, verbose=False, runtimes=["grok"])
    assert all("grok" in str(p) for p in only)
    assert not any("claude-code" in str(p) for p in only)