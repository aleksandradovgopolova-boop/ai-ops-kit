"""Трассировка квалификации xAI к регрессиям (bundle.json)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = ROOT / "qualification/xai-provider-live-2026-12-10/bundle.json"


def _automated_nodeids() -> list[str]:
    data = json.loads(BUNDLE.read_text(encoding="utf-8"))
    out = []
    for claim in (data.get("claims") or {}).values():
        out.extend(claim.get("automated") or [])
    return sorted(set(out))


@pytest.mark.parametrize("nodeid", _automated_nodeids())
def test_qualification_regression_exists(nodeid):
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", nodeid],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    tail = nodeid.split("::")[-1]
    assert tail in proc.stdout or nodeid in proc.stdout