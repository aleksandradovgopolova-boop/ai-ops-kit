"""Dogfood sync Grok/Cursor на parent-репозитории."""
from __future__ import annotations

from pathlib import Path

import pytest

from ai_ops_kit.devtools import kit_grok_sync

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_sync_refuses_managed_copy(tmp_path):
    (tmp_path / ".ai" / "managed").mkdir(parents=True)
    (tmp_path / ".ai-ops.yaml").write_text("runtimes: {configured: [grok]}\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="managed"):
        kit_grok_sync.sync_kit_grok_layer(tmp_path)


@pytest.mark.unit
def test_sync_requires_grok_runtime(tmp_path, monkeypatch):
    (tmp_path / ".ai-ops.yaml").write_text(
        "runtimes:\n  configured: [claude-code]\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(kit_grok_sync, "_pkg_root", lambda _r: ROOT)
    with pytest.raises(SystemExit, match="grok"):
        kit_grok_sync.sync_kit_grok_layer(tmp_path)


@pytest.mark.unit
def test_kit_repo_has_dogfood_config():
    cfg = ROOT / ".ai-ops.yaml"
    assert cfg.is_file()
    text = cfg.read_text(encoding="utf-8")
    assert "grok" in text and "configured" in text


@pytest.mark.unit
def test_sync_kit_grok_layer_on_repo_root():
    out = kit_grok_sync.sync_kit_grok_layer(ROOT)
    assert out["materialize"].get("cursor_commands", 0) > 0
    assert (ROOT / ".cursor" / "commands" / "ai-engineering.md").is_file()
    agents = ROOT / "AGENTS.md"
    assert "AI-OPS-COMMUNICATION-POLICY:BEGIN" in agents.read_text(encoding="utf-8")


@pytest.mark.unit
def test_validate_ai_ops_child_skips_parent_dogfood(capsys):
    from ai_ops_kit.validation import validate_ai_ops_child

    assert (ROOT / ".ai-ops.yaml").is_file()
    rc = validate_ai_ops_child.main()
    out = capsys.readouterr().out
    assert rc == 0, out
    assert "own-medicine" in out