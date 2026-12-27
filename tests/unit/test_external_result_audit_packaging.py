"""Внешний отчёт не увеличивает child runtime: реальные init full/minimal."""
from __future__ import annotations

import builtins
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from _installer_helpers import _make_child_repo, _run_cli
from installer import aux_commands

KIT = Path(__file__).resolve().parents[2]
MODULE = "ai_ops_kit/cli/result_audit.py"


@pytest.fixture(scope="module", params=("full", "minimal"))
def real_child(request, tmp_path_factory):
    temp = tmp_path_factory.mktemp("external-audit-" + request.param)
    child = _make_child_repo(temp / "child")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "AI_OPS_INSTALL_PROFILE")}
    env.update(HOME=str(temp / "home"), CODEX_HOME=str(temp / "private-codex"),
               AI_OPS_HOME=str(temp / "no-external-checkout"), AI_OPS_PYTHON=sys.executable,
               PYTHONDONTWRITEBYTECODE="1", AI_OPS_INSTALL_PROFILE=request.param)
    install = _run_cli(child, "init", ".", env=env)
    assert install.returncode == 0, install.stdout + install.stderr
    return child, request.param, env, temp


def test_real_child_omits_external_audit_and_keeps_profile_runtime(real_child):
    child, profile, _, _ = real_child
    managed = child / ".ai/managed"
    assert managed.is_dir() and (managed / ".checksums.json").is_file()
    names = json.loads((managed / ".checksums.json").read_text())["files"]
    for module in (MODULE, "ai_ops_kit/cli/result_intake.py"):
        assert not (managed / module).exists()
        assert module not in names
    assert (managed / "ai_ops_kit/engine/ai_ops_run.py").exists() == (profile == "full")
    assert (managed / "ai_ops_kit/lifecycle/child_doctor.py").is_file()


def test_child_without_external_checkout_refuses_before_import(real_child):
    child, _, env, _ = real_child
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("shell entry point requires bash")
    run = subprocess.run([bash, str(child / "ai-ops"), "audit", "result", "--help"],
                         cwd=child, env=env, capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 2, run.stdout + run.stderr
    assert "Traceback" not in run.stdout + run.stderr
    assert any(word in run.stdout + run.stderr for word in ("исходник", "checkout", "AI_OPS_HOME"))


def test_child_without_external_checkout_returns_machine_refusal(real_child):
    child, _, env, _ = real_child
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("shell entry point requires bash")
    run = subprocess.run([bash, str(child / "ai-ops"), "audit", "result", "--json"],
                         cwd=child, env=env, capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 2, run.stdout + run.stderr
    report = json.loads(run.stdout)
    assert report["kind"] == "external-result-audit" and report["ready"] is False
    assert "external Kit checkout" in report["error"]


def test_managed_source_guard_refuses_before_any_import_or_path_change(real_child, monkeypatch, capsys):
    child, _, _, _ = real_child
    managed = child / ".ai/managed"
    assert managed.is_dir() and not (managed / MODULE).exists()
    monkeypatch.setattr(aux_commands, "_ao", lambda: SimpleNamespace(PKG=managed, REPO_ROOT=child))
    original_import = builtins.__import__
    attempts = []
    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "ai_ops_kit.cli.result_audit" or (
                name == "ai_ops_kit.cli" and "result_audit" in (fromlist or ())):
            attempts.append((name, fromlist))
            raise AssertionError("unavailable parent-only result_audit was imported")
        return original_import(name, globals, locals, fromlist, level)
    monkeypatch.setattr(builtins, "__import__", guarded_import)
    before = list(sys.path)
    code = aux_commands.cmd_audit(["ai-ops", "audit", "result", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert code == 2 and report["kind"] == "external-result-audit"
    assert report["ready"] is False and "checkout" in report["error"]
    assert not attempts
    assert sys.path == before


def test_explicit_external_checkout_still_reports_real_installed_project(real_child):
    child, _, env, temp = real_child
    requirements = temp / "criteria.md"
    requirements.write_text("- Preserve the existing addition function\n")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=child, text=True).strip()
    run = _run_cli(child, "audit", "result", "--requirements", str(requirements),
                   "--base", head, "--head", head, "--json", env=env)
    assert run.returncode == 1, run.stdout + run.stderr
    report = json.loads(run.stdout)
    assert report["kind"] == "external-result-audit" and report["head"] == head
    assert report["criteria"][0]["acceptance"]["status"] == "unknown"


def test_local_doctor_entry_stays_available_without_external_checkout(real_child):
    child, _, env, _ = real_child
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("shell entry point requires bash")
    run = subprocess.run([bash, str(child / "ai-ops"), "doctor"], cwd=child, env=env,
                         capture_output=True, encoding="utf-8", timeout=60)
    assert "Traceback" not in run.stdout + run.stderr
    assert "ModuleNotFoundError" not in run.stdout + run.stderr
    assert run.stdout + run.stderr


def test_plan_keeps_full_runtime_and_minimal_remains_explicitly_unsupported(real_child):
    child, profile, env, _ = real_child
    managed = child / ".ai/managed"
    cli = managed / "ai_ops_kit/cli/ai_ops_cli.py"
    if profile == "minimal":
        assert not cli.exists()
        return
    run = subprocess.run([sys.executable, str(cli), "plan", "Check addition", "--json"],
                         cwd=child, env={**env, "PYTHONPATH": str(managed)},
                         capture_output=True, encoding="utf-8", timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert json.loads(run.stdout)
