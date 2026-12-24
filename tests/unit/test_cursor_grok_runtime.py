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

@pytest.fixture(params=["CLAUDE.md", "AGENTS.md"])
def communication_adapter(request, tmp_path, monkeypatch):
    import ai_ops
    import asset_ops
    import cursor_runtime_setup
    import delivery_ops as flat_delivery
    from ai_ops_kit.validation import own_medicine_checks as checks

    name = request.param
    core = ai_ops._core()
    source = tmp_path / "templates" / "runtime"
    source.mkdir(parents=True)
    for template in ("claude-communication.md", "cursor-communication.md", "cursor-ai-ops-rules.mdc"):
        (source / template).write_text("new managed policy\n", encoding="utf-8")
    monkeypatch.setattr(asset_ops, "_delivery_source", lambda *rel: tmp_path.joinpath(*rel))
    monkeypatch.setattr(cursor_runtime_setup, "_cursor_runtime_layer_active", lambda: True)
    monkeypatch.setattr(flat_delivery, "_configured_runtimes", lambda: ["cursor"])

    def deliver(dry=False):
        if name == "CLAUDE.md":
            return {"communication_adapter": core._install_communication_adapter(tmp_path, dry=dry)}
        return {"cursor_runtime_adapter": core._install_cursor_runtime_adapter(tmp_path, dry=dry)}

    def observed(assets):
        return (assets["communication_adapter"] if name == "CLAUDE.md"
                else assets["cursor_runtime_adapter"]["communication"])

    def status():
        if name == "CLAUDE.md":
            return checks.check_communication_adapter(tmp_path, ai_ops)[0]
        return checks.check_cursor_runtime_adapter(tmp_path, ai_ops)[0]

    return (tmp_path / name, deliver, observed, status, core)


@pytest.mark.unit
@pytest.mark.parametrize("malformed", ["reverse", "begin-only", "end-only", "duplicate"])
def test_policy_adapter_refuses_ambiguous_markers_without_overwriting(communication_adapter, malformed):
    dst, deliver, observed, status, core = communication_adapter
    begin, end = core.COMM_MARK_BEGIN, core.COMM_MARK_END
    markers = {"reverse": end + "\n" + begin, "begin-only": begin,
               "end-only": end, "duplicate": begin + "\n" + end + "\n" + begin + "\n" + end}
    original = ("owner prefix\n" + markers[malformed] + "\nowner tail\n").encode()
    dst.write_bytes(original)
    before = deliver(dry=True)
    result = deliver()
    assert observed(before) == observed(result)
    assert observed(result)["action"] == "blocked"
    assert dst.read_bytes() == original
    assert "не обновлена" in core._assets_report_line(result)
    assert status() == "not_applied"
    if dst.name == "AGENTS.md":
        assert result["cursor_runtime_adapter"]["rules"]["action"] == "created"
        assert (dst.parent / ".cursor/rules/ai-ops-kit.mdc").is_file()


@pytest.mark.unit
@pytest.mark.parametrize("sep", ["\n", "\r\n", "mixed"])
def test_policy_adapter_updates_only_valid_block_and_preserves_blank_lines(communication_adapter, sep):
    dst, deliver, observed, status, core = communication_adapter
    begin, end = core.COMM_MARK_BEGIN, core.COMM_MARK_END
    managed_sep = "\r\n" if sep == "mixed" else sep
    prefix = "owner prefix\n" if sep == "mixed" else "owner prefix" + sep
    suffix = "\r\n\n\r\nowner tail\n" if sep == "mixed" else sep * 3 + "owner tail" + sep
    original = (prefix + managed_sep.join((begin, "old", end)) + suffix).encode()
    dst.write_bytes(original)
    assert observed(deliver(dry=True))["action"] == "updated"
    assert dst.read_bytes() == original
    assert not (dst.parent / ".cursor").exists()
    assert observed(deliver())["action"] == "updated"
    assert dst.read_bytes() == original.replace(
        (managed_sep + "old" + managed_sep).encode(),
        (managed_sep + "new managed policy" + managed_sep).encode())
    assert observed(deliver())["action"] == "unchanged"
    assert status() == "applied"


@pytest.mark.unit
def test_policy_adapter_appends_without_changing_existing_owner_bytes(communication_adapter):
    dst, deliver, observed, status, core = communication_adapter
    original = b"owner prefix\r\n\r\n\r\n"
    dst.write_bytes(original)
    assert observed(deliver())["action"] == "updated"
    assert dst.read_bytes().startswith(original + core.COMM_MARK_BEGIN.encode())
    assert observed(deliver())["action"] == "unchanged"
    assert status() == "applied"
