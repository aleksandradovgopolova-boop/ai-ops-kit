"""Ядро установщика не понижает версию без явного флага (#1638, ревью 4.15.0, R13).

Было: защита от отката стояла только в обёртке дочки (#1623); прямой вызов установщика понижал
версию без предупреждения. Теперь отказ — в `cmd_update`, до блокировки и любых записей.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from _installer_helpers import _make_child_repo

pytestmark = [pytest.mark.unit, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}


def _installed(tmp_path, version):
    root = _make_child_repo(tmp_path / "child")
    r = subprocess.run([sys.executable, str(KIT / "installer" / "ai_ops.py"), "init", "."], cwd=root,
                       env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    cfg = root / ".ai-ops.yaml"
    data = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    data["parent"]["installed_version"] = version
    data["parent"]["allowed_version_range"] = ">=0.0.1 <999.0.0"
    cfg.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return root


def _update(root, *flags):
    return subprocess.run([sys.executable, str(KIT / "installer" / "ai_ops.py"), "update", "--in-place", *flags],
                          cwd=root, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=600)


def test_direct_installer_call_refuses_a_downgrade_and_changes_nothing(tmp_path):
    root = _installed(tmp_path, "99.0.0")
    cfg_before = (root / ".ai-ops.yaml").read_bytes()
    managed_before = sorted(p.relative_to(root).as_posix() for p in (root / ".ai/managed").rglob("*"))
    r = _update(root)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "Это откат, ничего не изменено" in r.stderr and "--allow-downgrade" in r.stderr
    assert (root / ".ai-ops.yaml").read_bytes() == cfg_before
    assert sorted(p.relative_to(root).as_posix() for p in (root / ".ai/managed").rglob("*")) == managed_before


def test_explicit_flag_lets_the_owner_downgrade(tmp_path):
    root = _installed(tmp_path, "99.0.0")
    r = _update(root, "--allow-downgrade")
    assert "Это откат" not in r.stderr, r.stderr
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    assert yaml.safe_load((root / ".ai-ops.yaml").read_text(encoding="utf-8"))["parent"]["installed_version"] != "99.0.0"


def test_same_or_newer_source_is_not_a_downgrade(tmp_path):
    version = (KIT / "VERSION").read_text(encoding="utf-8").strip()
    root = _installed(tmp_path, version)
    r = _update(root)
    assert "Это откат" not in r.stderr and r.returncode == 0, (r.stdout + r.stderr)[-1500:]


def test_core_refuses_in_process_before_taking_the_lock(tmp_path, monkeypatch, capsys):
    """Тот же отказ при вызове ядра в процессе — без обёртки и без подпроцесса."""
    root = _installed(tmp_path, "99.0.0")
    monkeypatch.chdir(root)
    monkeypatch.syspath_prepend(str(KIT / "installer"))
    spec = importlib.util.spec_from_file_location("ai_ops_downgrade_under_test", KIT / "installer" / "ai_ops.py")
    ai_ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ai_ops)
    assert ai_ops.main(["ai_ops.py", "update", "--in-place"]) == 2
    assert "Это откат" in capsys.readouterr().err
    assert not list((root / ".ai").glob("**/*.lock"))
