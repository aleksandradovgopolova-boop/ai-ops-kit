"""Штатный shell из CI-шаблона: реальный локальный кандидат, push только заглушён."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess

import pytest
import yaml


KIT = Path(__file__).resolve().parents[2]
KIT_SHA = "a" * 40


def _run_update_pr(tmp_path, push_error=""):
    project = tmp_path / "project"
    project.mkdir()
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls = tmp_path / "calls.log"
    summary = tmp_path / "summary.md"
    real_git = shutil.which("git")
    assert real_git
    env = {"PATH": os.environ["PATH"], "LANG": "C.UTF-8",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull,
           "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": ""}

    def git(*args):
        return subprocess.run([real_git, *args], cwd=project, env=env, check=True,
                              capture_output=True, text=True, timeout=20).stdout.strip()

    git("init", "-b", "main")
    workflow = project / ".github/workflows/check.yml"
    workflow.parent.mkdir(parents=True)
    workflow.write_text("name: old\n", encoding="utf-8")
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", "initial")
    base = git("rev-parse", "HEAD")
    workflow.write_text("name: updated\n", encoding="utf-8")
    (stubs / "git").write_text(
        '#!/bin/sh\nif [ "$1" = push ]; then\n'
        '  echo "git $*" >> "$CALL_LOG"\n'
        '  if [ -n "$PUSH_ERROR_TEXT" ]; then\n'
        '    printf "%s\\n" "$PUSH_ERROR_TEXT" >&2; exit 7\n'
        '  fi\n  exit 0\nfi\n'
        f'exec {shlex.quote(real_git)} "$@"\n', encoding="utf-8")
    (stubs / "gh").write_text(
        '#!/bin/sh\necho "gh $*" >> "$CALL_LOG"\n'
        '[ "$1 $2" = "pr list" ] && echo 0\nexit 0\n', encoding="utf-8")
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    doc = yaml.safe_load((KIT / "templates/ci/ai-ops-update.yml").read_text(encoding="utf-8"))
    script = next(s["run"] for s in doc["jobs"]["update"]["steps"]
                  if s.get("name") == "Открыть PR с обновлением")
    # Изолируем только фиксированный scratch-файл тела PR, не меняя команды/ветвления.
    script = script.replace("/tmp/pr-body.md", str(tmp_path / "pr-body.md"))
    result = subprocess.run(
        ["bash", "-e", "-c", script], cwd=project,
        env={**env, "PATH": f"{stubs}{os.pathsep}{env['PATH']}",
             "CALL_LOG": str(calls), "PUSH_ERROR_TEXT": push_error,
             "HAS_PAT": "true", "FROM": "4.18.1", "TO": "4.22.1",
             "KIT_SHA": KIT_SHA, "GITHUB_STEP_SUMMARY": str(summary),
             "RUNNER_TEMP": str(tmp_path), "GH_TOKEN": "fixture-only"},
        capture_output=True, text=True, timeout=30)
    return {"result": result, "calls": calls.read_text(encoding="utf-8"),
            "summary": summary.read_text(encoding="utf-8") if summary.exists() else "",
            "base": base, "head": git("rev-parse", "HEAD"),
            "tree": git("rev-parse", "HEAD^{tree}"),
            "changed": git("diff", "--name-only", base, "HEAD"),
            "status": git("status", "--porcelain"),
            "branch": git("branch", "--show-current"),
            "temp_logs": list(tmp_path.glob("ai-ops-update-push.*"))}


@pytest.mark.unit
def test_update_push_success_still_creates_pr(tmp_path):
    proof = _run_update_pr(tmp_path)
    assert proof["head"] != proof["base"]
    assert proof["changed"] == ".github/workflows/check.yml"
    assert proof["result"].returncode == 0, proof["result"].stderr
    assert "gh pr create" in proof["calls"]
    assert "не опубликован" not in proof["summary"]
    assert proof["status"] == "" and proof["temp_logs"] == []


@pytest.mark.unit
@pytest.mark.parametrize("rejection", [
    "refusing to allow a GitHub App to create or update workflow `.github/workflows/check.yml` without `workflows` permission",
    "refusing to allow a Personal Access Token to create or update workflow `.github/workflows/check.yml` without `workflow` scope",
])
def test_update_workflow_push_rejection_hands_off_exact_candidate(tmp_path, rejection):
    proof = _run_update_pr(tmp_path, rejection)
    # Сначала доказываем, что отказ относится к настоящему непустому кандидату.
    assert proof["head"] != proof["base"]
    assert proof["changed"] == ".github/workflows/check.yml"
    assert proof["branch"] == f"ai-ops/update-v4.22.1-{KIT_SHA}"
    assert proof["result"].returncode == 7
    assert "git push" in proof["calls"] and "gh " not in proof["calls"]
    assert "изменение workflow" in proof["summary"]
    assert "не опубликован" in proof["summary"]
    for identity in (KIT_SHA, proof["base"], proof["head"], proof["tree"], "4.18.1", "4.22.1"):
        assert identity in proof["summary"]
    assert "отдельном чистом клоне" in proof["summary"]
    assert "автослияние" in proof["summary"]
    assert rejection in proof["result"].stderr
    assert proof["status"] == "" and proof["temp_logs"] == []


@pytest.mark.unit
def test_other_push_failure_does_not_claim_workflow_permission_problem(tmp_path):
    proof = _run_update_pr(tmp_path, "fatal: could not resolve host: example.invalid")
    assert proof["head"] != proof["base"]
    assert proof["result"].returncode == 7
    assert "gh " not in proof["calls"]
    assert proof["head"] in proof["summary"]
    assert "GitHub запретил изменение workflow" not in proof["summary"]
    assert "Публикация кандидата" in proof["summary"] and "не подтверждена" in proof["summary"]
    assert "не опубликован" not in proof["summary"]
    assert "Перед повтором проверьте фактическое состояние удалённой ветки" in proof["summary"]
    assert proof["temp_logs"] == []
