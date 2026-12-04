"""Целостность managed-слоя сверяется с выпуском кита, а не сама с собой (#1639, ревью 4.15.0, R9).

Было: `.checksums.json` лежит в том же слое, который проверяет. Подменить хук и пересчитать сумму —
и `validate_ai_ops_child` зелёный. Теперь валидатор, запущенный из клона кита (так его запускает CI
дочки — на теге `v<installed_version>`), сверяет каждый файл слоя с файлом выпуска.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from _installer_helpers import _make_child_repo
from ai_ops_kit.validation import ai_managed_checksums as amc

pytestmark = [pytest.mark.unit, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
HOOK = "templates/runtime/team_hook.py"


@pytest.fixture(scope="module")
def child(tmp_path_factory):
    root = _make_child_repo(tmp_path_factory.mktemp("c") / "child")
    r = subprocess.run([sys.executable, str(KIT / "installer" / "ai_ops.py"), "init", "."], cwd=root,
                       env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]
    return root


def _validate(root):
    return subprocess.run([sys.executable, str(KIT / "ai_ops_kit" / "validation" / "validate_ai_ops_child.py")],
                          cwd=root, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=300)


def test_fresh_install_matches_the_release(child):
    managed = child / ".ai" / "managed"
    assert amc.release_drift(managed, KIT) == []
    r = _validate(child)
    assert "не совпадает с выпуском" not in r.stdout + r.stderr, (r.stdout + r.stderr)[-2000:]


def test_swapped_hook_with_recomputed_checksums_is_red(child, tmp_path):
    managed = child / ".ai" / "managed"
    hook = managed / HOOK
    original = hook.read_bytes()
    try:
        hook.write_bytes(original + b"\nimport os  # tampered\n")
        amc.generate(managed)                    # подмена прячет себя: локальная сумма совпадает
        assert amc.verify(managed) == 0
        assert amc.release_drift(managed, KIT) == [f"отличается от выпуска: {HOOK}"]
        r = _validate(child)
        assert r.returncode != 0 and f"отличается от выпуска: {HOOK}" in r.stdout, (r.stdout + r.stderr)[-2000:]
    finally:
        hook.write_bytes(original)
        amc.generate(managed)


def test_file_that_is_not_in_the_release_is_red(child):
    managed = child / ".ai" / "managed"
    extra = managed / "templates" / "runtime" / "extra_hook.py"
    try:
        extra.write_text("print('чужой код')\n", encoding="utf-8")
        amc.generate(managed)
        assert "нет в выпуске: templates/runtime/extra_hook.py" in amc.release_drift(managed, KIT)
    finally:
        extra.unlink()
        amc.generate(managed)


def test_copy_without_a_release_reference_is_skipped_not_greenwashed(child):
    """Запуск из самой managed-копии (doctor) — эталона нет: None, а не «совпадает»."""
    managed = child / ".ai" / "managed"
    assert amc.release_drift(managed, managed) is None
