"""Живые вызовы xAI — только с XAI_API_KEY (см. tests/live/README.md)."""
from __future__ import annotations

import os

import pytest

from ai_ops_kit.providers import provider_calls

pytestmark = [pytest.mark.live]

_HAS_KEY = bool(os.environ.get("XAI_API_KEY", "").strip())


@pytest.mark.skipif(not _HAS_KEY, reason="XAI_API_KEY не задан — живой smoke пропущен")
def test_xai_grok_4_fast_minimal_roundtrip():
    prompt = "Ответь одним словом: ping"
    provider = provider_calls.make_provider("xai", model="grok-4-fast")
    shape = getattr(provider, "shape", {})
    assert shape.get("provider") == "xai"
    out = provider(prompt)
    assert isinstance(out, str) and out.strip(), "пустой ответ от api.x.ai"