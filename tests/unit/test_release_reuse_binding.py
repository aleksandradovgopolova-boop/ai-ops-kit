"""Normal release reuse entrypoint on immutable synthetic native API responses; no network."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest
import yaml

from ai_ops_kit.devtools import release_pr_gate as gate


pytestmark = pytest.mark.unit
KIT = Path(__file__).resolve().parents[2]
REPO = "example/kit"
SHA, HEAD, MERGE = "a" * 40, "b" * 40, "c" * 40
TREE, OTHER_TREE = "d" * 40, "e" * 40
NAMES = json.loads((KIT / "quality/premerge-checks.json").read_text())[gate.WORKFLOW]
GROUPS = gate.matrix_groups((KIT / ".github/workflows/package-quality.yml").read_text())


def jobs():
    return [dict(id=i, name=name, run_id=11, run_attempt=2, head_sha=HEAD,
                 status="completed", conclusion="success") for i, name in enumerate(NAMES, 1)]


def checkout_log(sha=MERGE):
    return ("2026-12-31T17:24:42.8610467Z [command]/usr/bin/git log -1 --format=%H\n"
            f"2026-12-31T17:24:42.8640854Z {sha}\n")


class NativeAPI:
    def __init__(self, monkeypatch, *, tested_tree=TREE, job_rows=None, log=None):
        self.calls = []
        self.tested_tree = tested_tree
        self.jobs = jobs() if job_rows is None else job_rows
        self.log = checkout_log() if log is None else log
        self.help = "--allow-escape-sequences"
        self.run = dict(id=11, run_number=3, run_attempt=2, status="completed",
                        conclusion="success", event="pull_request", head_sha=HEAD,
                        path=".github/workflows/package-quality.yml")
        self.runs = [self.run]
        self.total = len(self.jobs)
        monkeypatch.chdir(KIT)
        monkeypatch.setattr(gate, "_gh", self.api)
        monkeypatch.setattr(gate, "_out", self.out)

    def api(self, path):
        self.calls.append(path)
        if path == f"repos/{REPO}/commits/{SHA}/pulls":
            return [dict(number=7, merge_commit_sha=SHA, merged_at="2026-12-31T17:33:28Z")]
        if path == f"repos/{REPO}/pulls/7":
            return dict(head=dict(sha=HEAD), merged=True, merge_commit_sha=SHA)
        if "/actions/workflows/" in path:
            return dict(total_count=len(self.runs), workflow_runs=self.runs)
        if path.endswith("/jobs?per_page=100"):
            return dict(total_count=self.total, jobs=self.jobs)
        if path == f"repos/{REPO}/git/commits/{MERGE}":
            return dict(sha=MERGE, tree=dict(sha=self.tested_tree))
        raise AssertionError(f"unexpected read {path}")

    def out(self, *cmd):
        self.calls.append(cmd)
        if cmd == ("gh", "api", "--help"):
            return self.help
        if cmd[:2] == ("gh", "api") and cmd[-1].endswith("/logs"):
            return self.log
        if cmd == ("git", "rev-parse", f"{SHA}^{{tree}}"):
            return TREE
        if cmd[:2] == ("git", "fetch"):
            return ""
        if cmd == ("git", "rev-parse", "FETCH_HEAD"):
            return HEAD
        if cmd == ("git", "rev-parse", "FETCH_HEAD^{tree}"):
            return TREE
        raise AssertionError(f"unexpected command {cmd}")


@pytest.mark.parametrize("name", ["security-scan", "pipeline-e2e (3.12)", "delivered-footprint"])
def test_missing_non_matrix_job_requires_full_gate(name):
    rows = [j for j in jobs() if j["name"] != name]
    reuse, reason = gate.decide(main_tree=TREE, head_tree=TREE,
                               run=dict(id=11, status="completed", conclusion="success"), jobs=rows,
                               groups=GROUPS, required_jobs=set(NAMES), tested_tree=TREE)
    assert not reuse and name in reason


def test_normal_main_does_not_equate_head_tree_with_tested_tree(monkeypatch, capsys):
    api = NativeAPI(monkeypatch, tested_tree=OTHER_TREE)
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out
    assert f"repos/{REPO}/git/commits/{MERGE}" in api.calls


def test_normal_main_reuses_complete_exact_tested_tree(monkeypatch, capsys):
    api = NativeAPI(monkeypatch)
    assert gate.main(REPO, SHA) == 0
    assert "reuse=true" in capsys.readouterr().out
    # Side effect proof: evidence was actually read, not inferred from PR head.
    assert sum(isinstance(c, tuple) and c[:2] == ("gh", "api") and c[-1].endswith("/logs")
               for c in api.calls) == len(NAMES)
    assert f"repos/{REPO}/git/commits/{MERGE}" in api.calls
    assert not any(isinstance(c, tuple) and c[0] == "git" and c[1] in ("push", "checkout", "commit")
                   for c in api.calls)


@pytest.mark.parametrize("problem", ["missing", "duplicate-name", "duplicate-id", "wrong-attempt", "wrong-head", "truncated"])
def test_incomplete_or_ambiguous_jobs_never_read_checkout_logs(monkeypatch, capsys, problem):
    api = NativeAPI(monkeypatch)
    if problem == "missing":
        api.jobs.pop()
        api.total -= 1
    elif problem == "duplicate-name":
        api.jobs.append(dict(api.jobs[0], id=999))
        api.total += 1
    elif problem == "duplicate-id":
        api.jobs[0]["id"] = api.jobs[1]["id"]
    elif problem == "wrong-attempt":
        api.jobs[0]["run_attempt"] = 1
    elif problem == "wrong-head":
        api.jobs[0]["head_sha"] = "f" * 40
    else:
        api.total += 100
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out
    assert any(isinstance(c, str) and c.endswith("/jobs?per_page=100") for c in api.calls)
    assert not any(isinstance(c, tuple) and c[:2] == ("gh", "api") for c in api.calls)


@pytest.mark.parametrize("log", ["", "HEAD is now at abc\n", checkout_log() + checkout_log()])
def test_missing_or_ambiguous_native_checkout_means_full_gate(monkeypatch, capsys, log):
    NativeAPI(monkeypatch, log=log)
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out


def test_different_jobs_cannot_supply_different_tested_commits(monkeypatch, capsys):
    api = NativeAPI(monkeypatch)
    original = api.out

    def out(*cmd):
        if cmd[:2] == ("gh", "api") and cmd[-1] == f"repos/{REPO}/actions/jobs/2/logs":
            return checkout_log("f" * 40)
        return original(*cmd)

    monkeypatch.setattr(gate, "_out", out)
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out


def test_latest_pending_attempt_does_not_reuse_older_success(monkeypatch, capsys):
    api = NativeAPI(monkeypatch)
    api.runs.append(dict(api.run, id=12, status="in_progress", conclusion=None))
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out
    assert any(isinstance(c, str) and "/runs/12/attempts/2/jobs" in c for c in api.calls)
    assert not any(isinstance(c, tuple) and c[:2] == ("gh", "api") for c in api.calls)


def test_unavailable_native_log_falls_back_without_claiming_reuse(monkeypatch, capsys):
    api = NativeAPI(monkeypatch)
    original = api.out

    def unavailable(*cmd):
        if cmd[:2] == ("gh", "api"):
            raise subprocess.CalledProcessError(1, cmd)
        return original(*cmd)

    monkeypatch.setattr(gate, "_out", unavailable)
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out


@pytest.mark.parametrize("field,value", [("head_sha", "f" * 40), ("event", "push"), ("path", ".github/workflows/other.yml")])
def test_run_identity_mismatch_cannot_supply_release_proof(monkeypatch, capsys, field, value):
    api = NativeAPI(monkeypatch)
    api.run[field] = value
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out
    assert not any(isinstance(c, tuple) and c[:2] == ("gh", "api") for c in api.calls)


def test_returned_tree_must_belong_to_native_checkout_commit(monkeypatch, capsys):
    api = NativeAPI(monkeypatch)
    original = api.api

    def api_read(path):
        if path == f"repos/{REPO}/git/commits/{MERGE}":
            return dict(sha="f" * 40, tree=dict(sha=TREE))
        return original(path)

    monkeypatch.setattr(gate, "_gh", api_read)
    assert gate.main(REPO, SHA) == 0
    assert "reuse=false" in capsys.readouterr().out


@pytest.mark.parametrize("supports_flag", [True, False])
def test_native_logs_are_captured_without_rendering_terminal_sequences(monkeypatch, capsys, supports_flag):
    api = NativeAPI(monkeypatch, log=checkout_log() + "\x1b[31mfixture\x1b[0m\n")
    api.help = "--allow-escape-sequences" if supports_flag else ""
    assert gate.main(REPO, SHA) == 0
    output = capsys.readouterr().out
    assert "reuse=true" in output and "\x1b" not in output
    log_calls = [c for c in api.calls if isinstance(c, tuple) and c[-1].endswith("/logs")]
    assert len(log_calls) == len(NAMES)
    assert all(("--allow-escape-sequences" in c) == supports_flag for c in log_calls)


def test_canonical_policy_covers_current_workflow_jobs_without_another_list():
    workflow = yaml.safe_load((KIT / ".github/workflows/package-quality.yml").read_text())
    expected = set()
    for name, job in workflow["jobs"].items():
        if name == "quality":
            expected.update(f"quality ({r['group']}, {r['script']})" for r in job["strategy"]["matrix"]["include"])
        elif name == "pipeline-e2e":
            expected.update(f"pipeline-e2e ({v})" for v in job["strategy"]["matrix"]["python-version"])
        elif name not in gate.ADVISORY:
            expected.add(job.get("name", name))
    assert set(NAMES) == expected
