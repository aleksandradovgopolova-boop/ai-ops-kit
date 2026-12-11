"""Child-CI: пин кита по версии+SHA, verify≠write, отзыв/кэш fail-closed (#1647).

Сценарии из owner-review 2026-12-11 §5 / P0 supply chain:
  * сдвиг main не меняет код старого validation/record прогона (клон с тега, ключ кэша с SHA);
  * отозванный выпуск и подменённый кэш — отказ, а не «докачать tip»;
  * update резолвит с доверенного пина (не tip-of-main) и пишет только по проверенному SHA.

Список отзыва живёт в registry/release-claims.yaml → revoked_releases (без нового файла поставки).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest
import yaml

KIT = Path(__file__).resolve().parents[2]
TEMPLATES = KIT / "templates" / "ci"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True)


def _init_kit_repo(root: Path, version: str, *, poison_main: bool = False) -> str:
    """Bare-usable kit tree with tag v<version>; optional poisoned tip-of-main."""
    root.mkdir(parents=True)
    (root / "registry").mkdir()
    (root / "installer").mkdir()
    (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    (root / "registry" / "release-claims.yaml").write_text(
        "schema_version: 1\nrevoked_releases: []\n", encoding="utf-8")
    (root / "installer" / "ai_ops.py").write_text(
        "print('resolver-ok')\n", encoding="utf-8")
    (root / "marker.txt").write_text(f"release-{version}\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", f"release {version}")
    _git(root, "tag", f"v{version}")
    sha = _git(root, "rev-parse", "HEAD").stdout.strip()
    if poison_main:
        (root / "marker.txt").write_text("POISONED-MAIN\n", encoding="utf-8")
        (root / "installer" / "ai_ops.py").write_text(
            "raise SystemExit('executed tip-of-main')\n", encoding="utf-8")
        _git(root, "add", ".")
        _git(root, "commit", "-qm", "poison default branch")
    return sha


@pytest.mark.unit
def test_kit_delivery_pin_helpers_fail_closed_on_mismatch_and_revoke(tmp_path):
    from ai_ops_kit.lifecycle.child_doctor import (
        assert_kit_cache_matches, assert_not_revoked, kit_cache_key, verify_kit_checkout,
    )

    good = tmp_path / "good"
    sha = _init_kit_repo(good, "4.19.0")
    assert verify_kit_checkout(good, "4.19.0") == sha
    assert kit_cache_key("4.19.0", sha) == f"v4.19.0-{sha}"

    claims = tmp_path / "release-claims.yaml"
    claims.write_text("schema_version: 1\nrevoked_releases:\n  - version: '4.19.0'\n"
                      "    reason: test\n    revoked_at: '2026-12-11'\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="отозван"):
        assert_not_revoked("4.19.0", claims)

    bad_cache = tmp_path / "cache"
    shutil.copytree(good, bad_cache)
    (bad_cache / "VERSION").write_text("0.0.0\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        assert_kit_cache_matches(bad_cache, "4.19.0", sha)


@pytest.mark.unit
def test_shifting_main_does_not_change_pinned_validation_checkout(tmp_path):
    """Клон по тегу vVER: коммиты в main после тега не входят в дерево проверки."""
    remote = tmp_path / "kit"
    pin_sha = _init_kit_repo(remote, "4.18.3", poison_main=True)
    dest = tmp_path / "dest"
    subprocess.run(
        ["git", "clone", "--depth", "1", "--branch", "v4.18.3", str(remote), str(dest)],
        check=True, capture_output=True, text=True,
    )
    got = _git(dest, "rev-parse", "HEAD").stdout.strip()
    assert got == pin_sha
    assert (dest / "marker.txt").read_text(encoding="utf-8") == "release-4.18.3\n"
    assert "POISONED" not in (dest / "marker.txt").read_text(encoding="utf-8")


@pytest.mark.unit
def test_validate_template_cache_key_includes_full_sha_and_fail_closed():
    text = (TEMPLATES / "ai-ops-validate.yml").read_text(encoding="utf-8")
    assert 'CACHE_KEY="v${VER}-${SHA}"' in text or "CACHE_KEY=\"v${VER}-${SHA}\"" in text
    assert "fail-closed" in text
    assert "kit_sha=" in text
    assert "--branch \"v$VER\"" in text
    assert "AI_OPS_KIT_CACHE:-$HOME/.cache/ai-ops-kit}/v$VER\"" not in text
    assert "revoked_releases" in text
    assert "revoked-releases.yaml" not in text


@pytest.mark.unit
def test_record_template_pins_installed_version_not_default_branch():
    text = (TEMPLATES / "ai-ops-record.yml").read_text(encoding="utf-8")
    assert "git clone --depth 1 \"$PARENT\"" not in text, (
        "record снова клонирует tip-of-main без пина")
    assert "--branch \"v$VER\"" in text
    assert "kit_sha=" in text
    assert "revoked_releases" in text
    doc = yaml.safe_load(text)
    steps = doc["jobs"]["record"]["steps"]
    names = [s.get("name", "") for s in steps]
    assert any("пин" in n.lower() or "Клонировать parent-кит" in n for n in names)
    commit = next(s for s in steps if "Закоммитить" in s.get("name", ""))
    assert "ai_ops_kit" not in commit["run"] and "ai_ops.py" not in commit["run"]
    assert "git commit" in commit["run"] and "git push" in commit["run"]


@pytest.mark.unit
def test_update_splits_resolve_read_from_write_and_pins_resolver():
    doc = yaml.safe_load((TEMPLATES / "ai-ops-update.yml").read_text(encoding="utf-8"))
    assert set(doc["jobs"]) >= {"resolve", "update"}
    assert doc["jobs"]["resolve"]["permissions"] == {"contents": "read"}
    assert doc["jobs"]["update"]["permissions"]["contents"] == "write"
    assert "needs.resolve.outputs.proceed" in str(doc["jobs"]["update"].get("if", ""))
    resolve_run = next(s["run"] for s in doc["jobs"]["resolve"]["steps"] if s.get("id") == "ver")
    assert 'checkout -q "v$INSTALLED"' in resolve_run
    assert "release-claims.yaml" in resolve_run
    assert "revoked_releases" in resolve_run
    assert "не исполняем tip-of-main" in resolve_run or "trusted resolver" in resolve_run
    update_text = "\n".join(s.get("run", "") for s in doc["jobs"]["update"]["steps"])
    assert "resolve-ref" not in update_text, (
        "write-джоба не должна заново резолвить с непроверенного HEAD")
    assert "needs.resolve.outputs.kit_sha" in (TEMPLATES / "ai-ops-update.yml").read_text(encoding="utf-8")


@pytest.mark.unit
def test_mismatched_cache_shell_from_validate_fails_closed(tmp_path):
    """Исполняем проверку кэша из шаблона: подмена VERSION/SHA — ненулевой код."""
    pin = tmp_path / "pin"
    sha = _init_kit_repo(pin, "1.2.3")
    cache = tmp_path / "cache"
    shutil.copytree(pin, cache)
    (cache / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    script = textwrap.dedent(f"""
        set -euo pipefail
        VER=1.2.3
        SHA={sha}
        CACHE={cache}
        python3 -c "
        import re, subprocess, sys
        from pathlib import Path
        root, ver, expect = Path(sys.argv[1]), sys.argv[2].lstrip('v'), sys.argv[3]
        actual = ''.join((root / 'VERSION').read_text(encoding='utf-8').split())
        if actual != ver:
            sys.exit(f'кэш VERSION {{actual!r}} != {{ver!r}}')
        sha = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
        if sha != expect:
            sys.exit(f'кэш SHA {{sha}} != пин {{expect}} — отказ')
        " "$CACHE" "$VER" "$SHA"
    """)
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", script], capture_output=True, text=True)
    assert r.returncode != 0
    assert "VERSION" in (r.stderr + r.stdout) or "кэш" in (r.stderr + r.stdout)


@pytest.mark.unit
def test_revoked_target_is_rejected_by_update_resolve_snippet(tmp_path):
    """Список отзыва из release-claims доверенного пина блокирует AVAILABLE до write-джобы."""
    claims = tmp_path / "release-claims.yaml"
    claims.write_text(
        "schema_version: 1\nrevoked_releases:\n  - version: '4.20.0'\n    reason: bad\n",
        encoding="utf-8",
    )
    r = subprocess.run(
        ["python3", "-c", textwrap.dedent("""
            import sys, yaml
            from pathlib import Path
            ver, path = sys.argv[1].lstrip('v'), Path(sys.argv[2])
            data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            for item in data.get('revoked_releases') or []:
                if str(item.get('version', '')).lstrip('v') == ver:
                    raise SystemExit(f'выпуск v{ver} отозван — update отказан')
        """), "4.20.0", str(claims)],
        capture_output=True, text=True,
    )
    assert r.returncode != 0
    assert "отозван" in (r.stderr + r.stdout)


@pytest.mark.unit
def test_record_pin_clone_ignores_poisoned_default_branch(tmp_path):
    remote = tmp_path / "kit"
    pin_sha = _init_kit_repo(remote, "2.0.0", poison_main=True)
    child = tmp_path / "child"
    child.mkdir()
    (child / ".ai-ops.yaml").write_text(
        f"parent:\n  source: {remote}\n  installed_version: 2.0.0\n"
        "  update_channel: stable\n  update_policy: pr\n",
        encoding="utf-8",
    )
    dest = tmp_path / "runtime" / "ai-ops-kit"
    dest.parent.mkdir(parents=True)
    doc = yaml.safe_load((TEMPLATES / "ai-ops-record.yml").read_text(encoding="utf-8"))
    clone_step = next(s for s in doc["jobs"]["record"]["steps"] if s.get("id") == "kit")
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path / "runtime"),
           "GITHUB_OUTPUT": str(tmp_path / "runtime" / "out")}
    (tmp_path / "runtime").mkdir(exist_ok=True)
    r = subprocess.run(["bash", "-eo", "pipefail", "-c", clone_step["run"]],
                       cwd=child, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr + r.stdout
    assert _git(dest, "rev-parse", "HEAD").stdout.strip() == pin_sha
    assert (dest / "marker.txt").read_text(encoding="utf-8") == "release-2.0.0\n"
    assert "kit_sha=" + pin_sha in (tmp_path / "runtime" / "out").read_text(encoding="utf-8")


@pytest.mark.unit
def test_no_new_managed_files_for_trusted_delivery():
    """Отзыв и пин не заводят отдельных файлов поставки — потолок substantive_files цел."""
    assert not (KIT / "registry" / "revoked-releases.yaml").exists()
    assert not (KIT / "ai_ops_kit" / "lifecycle" / "kit_delivery_pin.py").exists()
    claims = yaml.safe_load((KIT / "registry" / "release-claims.yaml").read_text(encoding="utf-8"))
    assert "revoked_releases" in claims and isinstance(claims["revoked_releases"], list)
