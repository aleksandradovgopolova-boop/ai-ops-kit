"""Паритет чтения policy из дочернего конфига: выбор файла, дефолт, отсутствие записи."""
from __future__ import annotations

import pytest

from ai_ops_kit.engops import branch_policy, commit_policy
from ai_ops_kit.engine import living_status
from ai_ops_kit.gates import deploy_readiness, economic_preflight

CONFIG = """engineering_operating_model:
  branch: {enforce: block}
  commit: {max_files: 7}
  economics: {require_estimate: true}
  deploy: {deploy_command: run-deploy}
protected_paths: [secure/]
living_status: {doc: status.md}
"""
READERS = (branch_policy.policy_from_config, commit_policy.policy_from_config,
           economic_preflight.policy_from_config, deploy_readiness._deploy_config,
           commit_policy.protected_from_config, living_status._config_doc_rel)
EXPECTED = ({"enforce": "block"}, {"max_files": 7}, {"require_estimate": True},
            {"deploy_command": "run-deploy"}, ["secure/"], "status.md")
DEFAULTS = ({}, {}, {}, {}, [], None)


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
            living_status._config_doc_rel(tmp_path)) == expected
    assert {p.name: p.read_bytes() if p.is_file() else None for p in tmp_path.iterdir()} == before


@pytest.mark.unit
@pytest.mark.parametrize("reader", READERS)
def test_optional_policy_readers_keep_invalid_mapping_visible(tmp_path, reader):
    (tmp_path / ".ai-ops.yaml").write_text("[wrong, type]", encoding="utf-8")
    with pytest.raises(AttributeError):
        reader(tmp_path)
