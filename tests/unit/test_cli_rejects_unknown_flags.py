"""Мутирующие команды отвергают неизвестные флаги до любых действий (#1637, ревью 4.15.0, R11).

Было: `./ai-ops update --dry-run` молча выполнял НАСТОЯЩЕЕ обновление — человек хотел посмотреть,
а получил изменённый репозиторий. Отказ стоит и в обёртке дочки (до клона кита), и в ядре
установщика (прямой вызов). `setup` и `run` разбирают флаги argparse и уже отвечают кодом 2.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2]
INSTALLER = PKG / "installer" / "ai_ops.py"
ENTRY = PKG / "templates" / "runtime" / "ai-ops-entry.sh"
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}


def _installer(tmp_path, *args):
    return subprocess.run([sys.executable, str(INSTALLER), *args], cwd=tmp_path, env=ENV,
                          capture_output=True, text=True, encoding="utf-8", timeout=120)


def _snapshot(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


@pytest.mark.parametrize("flags", [["--dry-run"], ["-x"], ["--in-place", "--dryrun"]])
def test_installer_update_refuses_unknown_flag_before_any_action(tmp_path, flags):
    before = _snapshot(tmp_path)
    r = _installer(tmp_path, "update", *flags)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "ОТКАЗ" in r.stderr and "ничего не изменено" in r.stderr
    assert _snapshot(tmp_path) == before


def test_installer_core_refuses_in_process_without_touching_anything(tmp_path, monkeypatch, capsys):
    """Тот же отказ при вызове ядра установщика в процессе: до чтения конфига и любых записей."""
    monkeypatch.syspath_prepend(str(PKG / "installer"))
    monkeypatch.chdir(tmp_path)
    spec = importlib.util.spec_from_file_location("ai_ops_flags_under_test", PKG / "installer" / "ai_ops.py")
    ai_ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ai_ops)
    assert ai_ops.main(["ai_ops.py", "update", "--dry-run", "--in-place"]) == 2
    err = capsys.readouterr().err
    assert "не знает --dry-run" in err and "--in-place" not in err.split("не знает")[1].split("—")[0]
    assert list(tmp_path.iterdir()) == []


def test_dry_run_is_refused_with_a_way_to_look_without_changes(tmp_path):
    r = _installer(tmp_path, "update", "--dry-run")
    assert "managed-дифф" in r.stderr and "python3 /путь/к/проверенному-киту/installer/ai_ops.py diff" in r.stderr
    assert "check-update" not in r.stderr and r.returncode == 2


def test_installer_init_does_not_take_a_flag_for_a_path(tmp_path):
    r = _installer(tmp_path, "init", "--dry-run")
    assert r.returncode == 2 and "ОТКАЗ" in r.stderr
    assert not (tmp_path / "--dry-run").exists()


def test_setup_and_run_already_refuse_unknown_flags(tmp_path):
    r = _installer(tmp_path, "setup", str(tmp_path), "--bogus")
    assert r.returncode == 2 and "unrecognized arguments" in r.stderr
    r = subprocess.run([sys.executable, "-m", "ai_ops_kit.cli.ai_ops_cli", "run", "--bogus", "x"],
                       cwd=PKG, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert r.returncode == 2 and "unrecognized arguments" in r.stderr


@pytest.mark.skipif(shutil.which("bash") is None, reason="нужен bash")
def test_child_wrapper_refuses_unknown_update_flag_before_cloning(tmp_path):
    wrapper = tmp_path / "ai-ops"
    shutil.copyfile(ENTRY, wrapper)
    r = subprocess.run(["bash", str(wrapper), "update", "--dry-run"], cwd=tmp_path, env=ENV,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 2 and "ОТКАЗ" in r.stderr and "managed-дифф" in r.stderr
    assert "AI_OPS_HOME=/путь/к/проверенному-киту ./ai-ops diff" in r.stderr and "check-update" not in r.stderr
    # Известные флаги проходят разбор дальше (здесь — до «не установлен»: managed нет).
    r = subprocess.run(["bash", str(wrapper), "update", "--in-place"], cwd=tmp_path, env=ENV,
                       capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert "ОТКАЗ" not in r.stderr and "не установлен" in r.stderr


@pytest.mark.parametrize("args", [("--help",), ("new-project", "-h")])
def test_init_help_describes_optional_preset_without_installing(tmp_path, args):
    result = _installer(tmp_path, "init", *args)
    assert result.returncode == 0, result.stderr
    assert "ai-ops init" in result.stdout and "[--preset" in result.stdout
    assert _snapshot(tmp_path) == []


@pytest.mark.skipif(shutil.which("sh") is None, reason="нужен sh")
def test_child_init_help_before_installer_lookup(tmp_path):
    wrapper = tmp_path / "ai-ops"
    shutil.copyfile(ENTRY, wrapper)
    result = subprocess.run(["sh", str(wrapper), "init", "new-project", "--help"],
                            cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 0 and "./ai-ops init" in result.stdout
    assert _snapshot(tmp_path) == ["ai-ops"]


def test_init_installs_into_help_named_project_after_option_terminator(tmp_path):
    project = tmp_path / "--help"
    project.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=project, check=True)
    result = _installer(tmp_path, "init", "--preset", "dashboard", "--", "--help")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (project / ".ai-ops.yaml").is_file()


@pytest.mark.skipif(shutil.which("sh") is None, reason="нужен sh")
def test_child_init_preserves_literal_help_after_option_terminator(tmp_path):
    wrapper = tmp_path / "ai-ops"
    shutil.copyfile(ENTRY, wrapper)
    result = subprocess.run(["sh", str(wrapper), "init", "--preset", "dashboard", "--", "--help"],
                            cwd=tmp_path, env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=10)
    assert result.returncode == 2 and "не установлен" in result.stderr
