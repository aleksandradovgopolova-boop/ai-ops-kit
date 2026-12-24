"""Паритет чтения policy из дочернего конфига: выбор файла, дефолт, отсутствие записи."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from ai_ops_kit.checks import environment_map
from ai_ops_kit.engops import branch_policy, commit_policy
from ai_ops_kit.engine import living_status
from ai_ops_kit.gates import deploy_readiness, economic_preflight, evidence_collector, gate_evidence
from ai_ops_kit.providers import cost_account

CONFIG = """engineering_operating_model:
  branch: {enforce: block}
  commit: {max_files: 7}
  economics: {require_estimate: true, human_attention_cost_per_intervention_usd: 1.25}
  environments: [stage, {name: prod, kind: production}]
  deploy: {deploy_command: run-deploy}
protected_paths: [secure/]
living_status: {doc: status.md}
standard: {lint: required}
gates: {risk_calibrated_enforcement: false}
"""
READERS = (branch_policy.policy_from_config, commit_policy.policy_from_config,
           economic_preflight.policy_from_config, deploy_readiness._deploy_config,
           commit_policy.protected_from_config, living_status._config_doc_rel,
           environment_map._declared, gate_evidence.risk_calibrated_config,
           cost_account.human_attention_cost)
EXPECTED = ({"enforce": "block"}, {"max_files": 7}, {"require_estimate": True, "human_attention_cost_per_intervention_usd": 1.25},
            {"deploy_command": "run-deploy"}, ["secure/"], "status.md",
            {"stage": {"name": "stage"}, "prod": {"name": "prod", "kind": "production"}},
            False, 1.25, ("required", "required"))
DEFAULTS = ({}, {}, {}, {}, [], None, {}, None, None, ("advisory", None))


@pytest.mark.unit
@pytest.mark.parametrize("primary,alternate,expected", [
    (None, None, DEFAULTS), (None, CONFIG, EXPECTED),
    (CONFIG, "{}", EXPECTED), ("{broken", CONFIG, DEFAULTS),
    ("", CONFIG, DEFAULTS), ("DIRECTORY", CONFIG, EXPECTED),
])
def test_optional_policy_readers_preserve_precedence(tmp_path, primary, alternate, expected):
    for name, content in ((".ai-ops.yaml", primary), (".ai-ops.yml", alternate)):
        if content == "DIRECTORY":
            (tmp_path / name).mkdir()
        elif content is not None:
            (tmp_path / name).write_text(content, encoding="utf-8")
    before = {p.name: p.read_bytes() if p.is_file() else None for p in tmp_path.iterdir()}
    assert (branch_policy.policy_from_config(tmp_path),
            commit_policy.policy_from_config(tmp_path),
            economic_preflight.policy_from_config(tmp_path),
            deploy_readiness._deploy_config(tmp_path),
            commit_policy.protected_from_config(tmp_path),
            living_status._config_doc_rel(tmp_path),
            environment_map._declared(tmp_path),
            gate_evidence.risk_calibrated_config(tmp_path),
            cost_account.human_attention_cost(tmp_path),
            evidence_collector.lint_policy(tmp_path)) == expected
    assert {p.name: p.read_bytes() if p.is_file() else None for p in tmp_path.iterdir()} == before


@pytest.mark.unit
@pytest.mark.parametrize("reader", READERS)
def test_optional_policy_readers_keep_invalid_mapping_visible(tmp_path, reader):
    (tmp_path / ".ai-ops.yaml").write_text("[wrong, type]", encoding="utf-8")
    with pytest.raises(AttributeError):
        reader(tmp_path)


@pytest.mark.unit
@pytest.mark.parametrize("text", ["[wrong, type]", "standard: [wrong, type]"])
def test_lint_policy_defends_non_mapping_sections(tmp_path, text):
    (tmp_path / ".ai-ops.yaml").write_text(text, encoding="utf-8")
    assert evidence_collector.lint_policy(tmp_path) == ("advisory", None)


@pytest.mark.unit
def test_optional_readers_preserve_decode_error_boundary(tmp_path):
    (tmp_path / ".ai-ops.yaml").write_bytes(b"\xff")
    (tmp_path / ".ai-ops.yml").write_text(CONFIG, encoding="utf-8")
    assert environment_map._declared(tmp_path) == {}
    with pytest.raises(UnicodeDecodeError):
        gate_evidence.risk_calibrated_config(tmp_path)
    with pytest.raises(UnicodeDecodeError):
        cost_account.human_attention_cost(tmp_path)
    with pytest.raises(UnicodeDecodeError):
        evidence_collector.lint_policy(tmp_path)


@pytest.mark.unit
def test_optional_readers_keep_primary_on_io_error(tmp_path, monkeypatch):
    primary = tmp_path / ".ai-ops.yaml"
    primary.touch()
    (tmp_path / ".ai-ops.yml").write_text(CONFIG, encoding="utf-8")
    read_text = Path.read_text

    def fail_primary(path, *args, **kwargs):
        if path == primary:
            raise PermissionError("denied")
        return read_text(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_primary)
    assert environment_map._declared(tmp_path) == {}
    assert gate_evidence.risk_calibrated_config(tmp_path) is None
    assert cost_account.human_attention_cost(tmp_path) is None
    assert evidence_collector.lint_policy(tmp_path) == ("advisory", None)


@pytest.mark.unit
@pytest.mark.parametrize("reader", (*READERS, evidence_collector.lint_policy))
def test_optional_readers_do_not_swallow_is_file_failure(tmp_path, monkeypatch, reader):
    def fail_exists(path):
        raise PermissionError("probe denied")

    monkeypatch.setattr(Path, "is_file", fail_exists)
    with pytest.raises(PermissionError, match="probe denied"):
        reader(tmp_path)


@pytest.mark.unit
@pytest.mark.parametrize("script,extra_files,args", [
    ("checks/environment_map.py", (), ("--json",)),
    ("engops/commit_policy.py", ("shared/secret_formats.py",),
     ("--files", "src/app.py", "--message", "feat: WI-12 proof selftest", "--workitem", "WI-12", "--json")),
])
def test_direct_policy_cli_leaves_managed_tree_clean(tmp_path, script, extra_files, args):
    """R-39: прямые скрипты не пишут байткод в checksummed managed даже без env-флага."""
    pkg = Path(__file__).resolve().parents[2] / "ai_ops_kit"
    managed = tmp_path / ".ai/managed/ai_ops_kit"
    for rel in ("__init__.py", script, "shared/__init__.py", "shared/child_config.py", *extra_files):
        dest = managed / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(pkg / rel, dest)
    (tmp_path / ".ai-ops.yaml").write_text(CONFIG, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
    before = {p.relative_to(managed): p.read_bytes() for p in managed.rglob("*") if p.is_file()}
    result = subprocess.run([sys.executable, str(managed / script), str(tmp_path), *args],
                            cwd=tmp_path, env=env, text=True, capture_output=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    if script == "checks/environment_map.py":
        assert report["counts"]["declared"] == 2
    else:
        assert report["allowed"] is True
    assert {p.relative_to(managed): p.read_bytes() for p in managed.rglob("*") if p.is_file()} == before
