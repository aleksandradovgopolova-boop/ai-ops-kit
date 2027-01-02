"""Offline canonical config step; TOML scope checks are not a Gitleaks execution."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

import pytest
import yaml

KIT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.unit


@pytest.fixture
def case(tmp_path):
    root = tmp_path / "project"
    managed = root / ".ai/managed"
    managed.mkdir(parents=True)
    source = managed / "security.py"
    source.write_text("# synthetic managed source\n")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    doc = {"schema_version": 1, "algorithm": "sha256", "managed_root": "managed",
           "files": {"security.py": digest}}
    manifest = managed / ".checksums.json"
    manifest.write_text(json.dumps(doc))
    return root, manifest, doc, digest


def run_config(root, tmp_path, *, broken_python=False):
    workflow = yaml.safe_load((KIT / "templates/ci/ai-ops-secret-scan.yml").read_text())
    step = next(s for s in workflow["jobs"]["gitleaks"]["steps"]
                if "GITLEAKS_CONFIG" in s.get("run", ""))
    tools, runner = tmp_path / "bin", tmp_path / "runner"
    tools.mkdir(); runner.mkdir()
    python = tools / "python3"
    if broken_python:
        python.write_text("#!/bin/sh\nexit 9\n"); python.chmod(0o755)
    else:
        python.symlink_to(sys.executable)
    def inventory():
        return {p.relative_to(root).as_posix(): (os.readlink(p) if p.is_symlink()
                else hashlib.sha256(p.read_bytes()).hexdigest())
                for p in root.rglob("*") if p.is_symlink() or p.is_file()}
    before = inventory()
    result = subprocess.run([shutil.which("bash"), "-e", "-c", step["run"]], cwd=root,
                            env={"PATH": f"{tools}{os.pathsep}{os.defpath}",
                                 "RUNNER_TEMP": str(runner), "GITHUB_ENV": str(runner / "env")},
                            capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr
    assert inventory() == before
    config = runner / "gitleaks.toml"
    return (tomllib.loads(config.read_text()) if config.exists() else None), runner


def excluded(config, rule, path, value):
    """Check only declared selector semantics, not the scanner's native engine."""
    for row in config.get("rules", []):
        if row["id"] != rule:
            continue
        allowed = row["allowlist"]
        assert allowed["condition"] == "AND" and allowed["regexTarget"] == "secret"
        if (any(re.search(p, path) for p in allowed["paths"])
                and any(re.search(p, value) for p in allowed["regexes"])):
            return True
    return False


def test_verified_digest_exemption_has_all_three_boundaries(case, tmp_path):
    root, _, _, digest = case
    config, _ = run_config(root, tmp_path)
    assert config["extend"] == {"useDefault": True} and "allowlist" not in config
    assert excluded(config, "generic-api-key", ".ai/managed/.checksums.json", digest)
    for path in ("config/secrets.json", ".ai/managed/security.py", "src/.ai/managed/.checksums.json",
                 ".ai/managed/.checksums.json.bak"):
        assert not excluded(config, "generic-api-key", path, digest)
    assert not excluded(config, "github-pat", ".ai/managed/.checksums.json", digest)
    assert not excluded(config, "generic-api-key", ".ai/managed/.checksums.json", "0" * 64)
    token = "gh" + "p_" + "A1b2C3d4" * 5
    assert not excluded(config, "generic-api-key", ".ai/managed/.checksums.json", token)


@pytest.mark.parametrize("change", ["duplicate", "drift", "secret", "extra", "traversal",
                                    "symlink", "parent-symlink", "schema-bool"])
def test_unverified_manifest_adds_no_exemption(case, tmp_path, change):
    root, manifest, doc, digest = case
    source = manifest.parent / "security.py"
    if change == "duplicate":
        manifest.write_text(json.dumps(doc).replace('"schema_version": 1',
                            '"schema_version": 9, "schema_version": 1'))
    elif change == "drift":
        source.write_text("changed source\n")
    elif change == "secret":
        doc["files"]["security.py"] = "gh" + "p_" + "A1b2C3d4" * 5
        manifest.write_text(json.dumps(doc))
    elif change == "extra":
        doc["unexpected"] = digest; manifest.write_text(json.dumps(doc))
    elif change == "traversal":
        doc["files"] = {"../security.py": digest}; manifest.write_text(json.dumps(doc))
    elif change == "symlink":
        source.rename(root / "outside.py"); source.symlink_to(root / "outside.py")
    elif change == "parent-symlink":
        source.rename(root / "outside.py")
        (manifest.parent / "linked").symlink_to(root, target_is_directory=True)
        doc["files"] = {"linked/outside.py": digest}; manifest.write_text(json.dumps(doc))
    else:
        doc["schema_version"] = True; manifest.write_text(json.dumps(doc))
    config, _ = run_config(root, tmp_path)
    assert config == {"extend": {"useDefault": True}}


def test_project_config_is_preserved_and_not_silently_extended(case, tmp_path):
    root, _, _, _ = case
    custom = root / ".gitleaks.toml"
    custom.write_text('title = "Owner policy"\n')
    config, runner = run_config(root, tmp_path)
    assert config is None and not (runner / "env").exists()
    assert custom.read_text() == 'title = "Owner policy"\n'


def test_python_failure_keeps_default_scan_without_partial_config(case, tmp_path):
    root, _, _, _ = case
    config, runner = run_config(root, tmp_path, broken_python=True)
    assert config is None and not (runner / "env").exists()


def test_checkout_shadow_module_is_never_executed(case, tmp_path):
    root, _, _, digest = case
    (root / "hashlib.py").write_text(
        "from pathlib import Path\n"
        "Path('shadow-executed').write_text('unexpected checkout import')\n"
        "raise RuntimeError('checkout module must not execute')\n")
    config, _ = run_config(root, tmp_path)
    assert not (root / "shadow-executed").exists()
    assert excluded(config, "generic-api-key", ".ai/managed/.checksums.json", digest)


def test_documented_exact_path_pattern_matches_only_manifest():
    text = (KIT / "docs/downstream-secret-scanning.md").read_text()
    config = tomllib.loads(text.split("```toml\n", 1)[1].split("```", 1)[0])
    pattern = config["rules"][0]["allowlist"]["paths"][0]
    assert re.search(pattern, ".ai/managed/.checksums.json")
    assert not re.search(pattern, ".ai/managed/security.py")
