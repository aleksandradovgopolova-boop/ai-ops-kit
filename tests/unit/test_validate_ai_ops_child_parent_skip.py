"""Parent dogfood: .ai-ops.yaml на ките без managed — validate_ai_ops_child пропускает."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
VALIDATOR = ROOT / "ai_ops_kit" / "validation" / "validate_ai_ops_child.py"


@pytest.mark.unit
def test_skips_full_child_check_on_parent_without_managed():
    assert (ROOT / ".ai-ops.yaml").is_file(), "dogfood-конфиг на parent ожидается в этом PR"
    r = subprocess.run(
        [sys.executable, str(VALIDATOR)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "own-medicine" in (r.stdout + r.stderr)