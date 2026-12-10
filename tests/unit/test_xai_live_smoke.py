"""Офлайн-контур smoke xAI (без сети)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ai_ops_kit.devtools import xai_live_smoke

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_smoke_exits_without_key_when_not_dry(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    assert xai_live_smoke.main(["--json"]) == xai_live_smoke.EXIT_NO_KEY


@pytest.mark.unit
def test_run_smoke_skipped_without_key(monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    body = xai_live_smoke.run_smoke(model="grok-4-fast", prompt="ping")
    assert body["status"] == "skipped"


@pytest.mark.unit
def test_run_smoke_uses_provider(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "test-key-not-used")
    calls = []

    def fake_make(name, model=None, contract=None):
        assert name == "xai"
        fn = lambda prompt: calls.append(prompt) or "pong"  # noqa: E731
        fn.shape = {"provider": "xai", "model": model or "grok-4-fast", "mode": "not_requested"}
        return fn

    monkeypatch.setattr(xai_live_smoke.provider_calls, "make_provider", fake_make)
    body = xai_live_smoke.run_smoke(model=None, prompt="ping")
    assert body["status"] == "ok"
    assert body["response_preview"] == "pong"
    assert calls == ["ping"]


@pytest.mark.unit
def test_bundle_json_parseable():
    path = ROOT / "qualification/xai-provider-live-2026-12-10/bundle.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["claims"]["registry_and_factory"]["automated"]


@pytest.mark.unit
def test_smoke_cli_module_invokes():
    proc = subprocess.run(
        [sys.executable, "-m", "ai_ops_kit.devtools.xai_live_smoke", "--json"],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        env={k: v for k, v in __import__("os").environ.items() if k != "XAI_API_KEY"},
    )
    assert proc.returncode == xai_live_smoke.EXIT_NO_KEY