"""Child-CI: пин кита по версии+SHA, verify≠write, отзыв/кэш fail-closed (#1647).

Сценарии из owner-review 2026-12-11 §5 / P0 supply chain:
  * сдвиг main не меняет код старого validation/record прогона (клон с тега, ключ кэша с SHA);
  * отозванный выпуск и подменённый кэш — отказ, а не «докачать tip»;
  * update резолвит с доверенного пина (не tip-of-main) и пишет только по проверенному SHA.

Список отзыва — константа REVOKED_RELEASES в child_doctor.py (не registry: parallel-safety).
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


def _init_kit_repo(root: Path, version: str, *, poison_main: bool = False,
                   revoked: frozenset[str] | None = None) -> str:
    """Kit tree with tag v<version>; optional poisoned tip-of-main and REVOKED_RELEASES."""
    root.mkdir(parents=True)
    (root / "registry").mkdir()
    (root / "installer").mkdir()
    life = root / "ai_ops_kit" / "lifecycle"
    life.mkdir(parents=True)
    (root / "VERSION").write_text(f"{version}\n", encoding="utf-8")
    (root / "registry" / "release-claims.yaml").write_text(
        "schema_version: 1\n", encoding="utf-8")
    (root / "installer" / "ai_ops.py").write_text("print('resolver-ok')\n", encoding="utf-8")
    rev = repr(set(revoked or ()))
    (life / "child_doctor.py").write_text(
        "REVOKED_RELEASES = frozenset(" + rev + ")\n"
        "def assert_not_revoked(version, revoked=None):\n"
        "    ver = version.strip().lstrip('v')\n"
        "    bag = REVOKED_RELEASES if revoked is None else revoked\n"
        "    if ver in bag:\n"
        "        raise RuntimeError(f'выпуск v{ver} отозван')\n",
        encoding="utf-8",
    )
    (life / "__init__.py").write_text("", encoding="utf-8")
    (root / "ai_ops_kit" / "__init__.py").write_text("", encoding="utf-8")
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
    from ai_ops_kit.lifecycle import child_doctor as d

    good = tmp_path / "good"
    sha = _init_kit_repo(good, "4.19.0")
    assert d.verify_kit_checkout(good, "4.19.0") == sha
    assert d.kit_cache_key("4.19.0", sha) == f"v4.19.0-{sha}"

    with pytest.raises(RuntimeError, match="отозван"):
        d.assert_not_revoked("4.19.0", revoked={"4.19.0"})

    bad_cache = tmp_path / "cache"
    shutil.copytree(good, bad_cache)
    (bad_cache / "VERSION").write_text("0.0.0\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        d.assert_kit_cache_matches(bad_cache, "4.19.0", sha)


@pytest.mark.unit
def test_check_update_source_tolerates_old_kit_without_revoke_helper(tmp_path, monkeypatch):
    """Кандидат без assert_not_revoked не ломает update; локальный REVOKED_RELEASES — источник доверия."""
    from ai_ops_kit.lifecycle import child_doctor as d

    old_kit = tmp_path / "old-kit"
    old_kit.mkdir()
    (old_kit / "VERSION").write_text("4.19.0\n", encoding="utf-8")
    (old_kit / "installer").mkdir()
    (old_kit / "installer" / "ai_ops.py").write_text("# old\n", encoding="utf-8")
    # Старый child_doctor БЕЗ assert_not_revoked — как fixture v4.19.0 в интеграции.
    life = old_kit / "ai_ops_kit" / "lifecycle"
    life.mkdir(parents=True)
    (life / "child_doctor.py").write_text(
        "# legacy pin without revoke helper\nZONES = ()\n", encoding="utf-8")

    child = tmp_path / "child"
    child.mkdir()
    (child / ".ai-ops.yaml").write_text(
        "parent:\n  installed_version: '4.18.0'\n", encoding="utf-8")

    code, msg = d.check_update_source(child, old_kit / "installer" / "ai_ops.py")
    assert code == 0, msg
    assert "4.19.0" in msg

    monkeypatch.setattr(d, "REVOKED_RELEASES", frozenset({"4.19.0"}))
    code2, msg2 = d.check_update_source(child, old_kit / "installer" / "ai_ops.py")
    assert code2 == 2
    assert "отозван" in msg2


@pytest.mark.unit
def test_shifting_main_does_not_change_pinned_validation_checkout(tmp_path):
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


PINNED_FETCH = (
    "ai-ops-validate.yml",
    "ai-ops-record.yml",
    "ai-ops-lint.yml",
    "ai-ops-feature-catalog.yml",
    "ai-ops-feature-coverage.yml",
    "ai-ops-release.yml",
)


@pytest.mark.unit
def test_validate_template_cache_key_includes_full_sha_and_fail_closed():
    tails = []
    for name in PINNED_FETCH:
        text = (TEMPLATES / name).read_text(encoding="utf-8")
        assert 'CACHE_KEY="v${VER}-${SHA}"' in text, name
        assert "ls-remote" in text and "fail-closed" in text, name
        assert "kit_sha=" in text, name
        assert "--branch \"v$VER\"" in text, name
        assert "AI_OPS_KIT_CACHE:-$HOME/.cache/ai-ops-kit}/v$VER\"" not in text, name
        assert "assert_not_revoked" in text and "sys.path.insert(0, str(root))" in text, name
        assert "revoked-releases.yaml" not in text and "revoked_releases" not in text, name
        run = next(
            s["run"] for s in next(iter(yaml.safe_load(text)["jobs"].values()))["steps"]
            if "Клонировать" in s.get("name", "")
        )
        tails.append(run[run.index('DEST="$RUNNER_TEMP/ai-ops-kit"'):])
    assert len(set(tails)) == 1


@pytest.mark.unit
def test_record_template_pins_installed_version_not_default_branch():
    text = (TEMPLATES / "ai-ops-record.yml").read_text(encoding="utf-8")
    assert "git clone --depth 1 \"$PARENT\"" not in text
    assert "--branch \"v$VER\"" in text
    assert "kit_sha=" in text
    assert "assert_not_revoked" in text
    doc = yaml.safe_load(text)
    steps = doc["jobs"]["record"]["steps"]
    commit = next(s for s in steps if "Закоммитить" in s.get("name", ""))
    assert "ai_ops_kit" not in commit["run"] and "ai_ops.py" not in commit["run"]
    assert "git commit" in commit["run"] and "git push" in commit["run"]


@pytest.mark.unit
def test_update_splits_resolve_read_from_write_and_pins_resolver():
    doc = yaml.safe_load((TEMPLATES / "ai-ops-update.yml").read_text(encoding="utf-8"))
    assert set(doc["jobs"]) >= {"resolve", "update"}
    assert doc["jobs"]["resolve"]["permissions"] == {"contents": "read"}
    assert doc["jobs"]["update"]["permissions"]["contents"] == "write"
    resolve_run = next(s["run"] for s in doc["jobs"]["resolve"]["steps"] if s.get("id") == "ver")
    assert 'checkout -q "v$INSTALLED"' in resolve_run
    assert "assert_not_revoked" in resolve_run
    assert "trusted-resolver" in resolve_run or "TRUSTED_CODE" in resolve_run
    assert "release-claims.yaml" not in resolve_run
    update_text = "\n".join(s.get("run", "") for s in doc["jobs"]["update"]["steps"])
    assert "resolve-ref" not in update_text
    assert "needs.resolve.outputs.kit_sha" in (TEMPLATES / "ai-ops-update.yml").read_text(encoding="utf-8")


@pytest.mark.unit
def test_mismatched_cache_shell_from_validate_fails_closed(tmp_path):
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


@pytest.mark.unit
def test_revoked_target_is_rejected_from_trusted_pin_code(tmp_path):
    """Отзыв из константы доверенного child_doctor блокирует AVAILABLE."""
    trusted = tmp_path / "trusted"
    _init_kit_repo(trusted, "4.19.0", revoked=frozenset({"4.20.0"}))
    r = subprocess.run(
        ["python3", "-c", textwrap.dedent("""
            import importlib.util, sys
            from pathlib import Path
            ver, pin = sys.argv[1], Path(sys.argv[2]) / 'ai_ops_kit' / 'lifecycle' / 'child_doctor.py'
            spec = importlib.util.spec_from_file_location('_trusted_revoke', pin)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod.assert_not_revoked(ver)
        """), "4.20.0", str(trusted)],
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


def _clone_run(name: str) -> str:
    doc = yaml.safe_load((TEMPLATES / name).read_text(encoding="utf-8"))
    steps = next(iter(doc["jobs"].values()))["steps"]
    return next(s["run"] for s in steps if "Клонировать" in s.get("name", ""))


def _child(tmp_path: Path, remote: Path, version: str) -> Path:
    child = tmp_path / "child"
    child.mkdir()
    (child / ".ai-ops.yaml").write_text(
        f"parent:\n  source: {remote}\n  installed_version: {version}\n",
        encoding="utf-8",
    )
    return child


def _git_shim(tmp_path: Path, *, fail_clone: bool) -> tuple[Path, Path]:
    bindir = tmp_path / ("bin-fail" if fail_clone else "bin")
    bindir.mkdir(parents=True)
    log = tmp_path / ("git-fail.log" if fail_clone else "git.log")
    real = shutil.which("git")
    script = bindir / "git"
    script.write_text(
        "#!/bin/sh\n"
        f"echo \"$@\" >> '{log}'\n"
        + ("case \"$1\" in clone) echo blocked >&2; exit 1 ;; esac\n" if fail_clone else "")
        + f"exec '{real}' \"$@\"\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return bindir, log


def _isolated_python(tmp_path: Path) -> Path:
    """python3 без user-site: иначе установленный кит маскирует импорт из клона."""
    bindir = tmp_path / "pybin"
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "python3"
    script.write_text(
        "#!/bin/sh\nexec '" + shutil.which("python3") + "' -s \"$@\"\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return bindir


def _run_fetch(name: str, child: Path, runtime: Path, *, self_hosted: bool,
               cache: Path | None = None, path: Path | None = None) -> subprocess.CompletedProcess:
    runtime.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "RUNNER_TEMP": str(runtime), "GITHUB_OUTPUT": str(runtime / "out")}
    env["RUNNER_ENVIRONMENT"] = "self-hosted" if self_hosted else "github-hosted"
    if cache is not None:
        env["AI_OPS_KIT_CACHE"] = str(cache)
    prefix = str(_isolated_python(runtime))
    if path is not None:
        prefix = f"{path}:{prefix}"
    env["PATH"] = f"{prefix}:{env['PATH']}"
    return subprocess.run(
        ["bash", "-eo", "pipefail", "-c", _clone_run(name)],
        cwd=child, env=env, capture_output=True, text=True,
    )


@pytest.mark.unit
@pytest.mark.parametrize("name", ["ai-ops-validate.yml", "ai-ops-lint.yml", "ai-ops-record.yml"])
def test_self_hosted_reuses_verified_cache_without_recloning(tmp_path, name):
    remote = tmp_path / "kit"
    pin_sha = _init_kit_repo(remote, "3.1.4", poison_main=True)
    child = _child(tmp_path, remote, "3.1.4")
    cache = tmp_path / "cache"
    first_bin, first_log = _git_shim(tmp_path / "first", fail_clone=False)
    first = _run_fetch(name, child, tmp_path / "run1", self_hosted=True, cache=cache, path=first_bin)
    assert first.returncode == 0, first.stderr + first.stdout
    assert "clone --depth" in first_log.read_text(encoding="utf-8")
    assert (cache / f"v3.1.4-{pin_sha}" / "marker.txt").read_text(encoding="utf-8") == "release-3.1.4\n"

    second_bin, second_log = _git_shim(tmp_path / "second", fail_clone=True)
    second = _run_fetch(name, child, tmp_path / "run2", self_hosted=True, cache=cache, path=second_bin)
    assert second.returncode == 0, second.stderr + second.stdout
    assert "clone --depth" not in second_log.read_text(encoding="utf-8")
    dest = tmp_path / "run2" / "ai-ops-kit"
    assert _git(dest, "rev-parse", "HEAD").stdout.strip() == pin_sha
    assert (dest / "marker.txt").read_text(encoding="utf-8") == "release-3.1.4\n"
    assert "kit_sha=" + pin_sha in (tmp_path / "run2" / "out").read_text(encoding="utf-8")


@pytest.mark.unit
def test_poisoned_self_hosted_cache_fails_closed(tmp_path):
    remote = tmp_path / "kit"
    pin_sha = _init_kit_repo(remote, "3.1.4")
    child = _child(tmp_path, remote, "3.1.4")
    cache = tmp_path / "cache"
    first = _run_fetch("ai-ops-lint.yml", child, tmp_path / "run1", self_hosted=True, cache=cache)
    assert first.returncode == 0, first.stderr + first.stdout
    (cache / f"v3.1.4-{pin_sha}" / "VERSION").write_text("0.0.0\n", encoding="utf-8")
    second = _run_fetch("ai-ops-lint.yml", child, tmp_path / "run2", self_hosted=True, cache=cache)
    assert second.returncode != 0
    assert "fail-closed" in (second.stderr + second.stdout)


@pytest.mark.unit
def test_moved_tag_does_not_reuse_previous_cache(tmp_path):
    remote = tmp_path / "kit"
    old_sha = _init_kit_repo(remote, "3.1.4")
    child = _child(tmp_path, remote, "3.1.4")
    cache = tmp_path / "cache"
    first = _run_fetch("ai-ops-lint.yml", child, tmp_path / "run1", self_hosted=True, cache=cache)
    assert first.returncode == 0, first.stderr + first.stdout
    (remote / "marker.txt").write_text("moved-tag\n", encoding="utf-8")
    _git(remote, "add", ".")
    _git(remote, "commit", "-qm", "move tag")
    _git(remote, "tag", "-f", "v3.1.4")
    new_sha = _git(remote, "rev-parse", "HEAD").stdout.strip()
    assert new_sha != old_sha
    second = _run_fetch("ai-ops-lint.yml", child, tmp_path / "run2", self_hosted=True, cache=cache)
    assert second.returncode == 0, second.stderr + second.stdout
    dest = tmp_path / "run2" / "ai-ops-kit"
    assert _git(dest, "rev-parse", "HEAD").stdout.strip() == new_sha
    assert (dest / "marker.txt").read_text(encoding="utf-8") == "moved-tag\n"


@pytest.mark.unit
def test_unreachable_remote_does_not_serve_cache(tmp_path):
    remote = tmp_path / "kit"
    _init_kit_repo(remote, "3.1.4")
    child = _child(tmp_path, remote, "3.1.4")
    cache = tmp_path / "cache"
    first = _run_fetch("ai-ops-validate.yml", child, tmp_path / "run1", self_hosted=True, cache=cache)
    assert first.returncode == 0, first.stderr + first.stdout
    (child / ".ai-ops.yaml").write_text(
        f"parent:\n  source: {tmp_path / 'missing'}\n  installed_version: 3.1.4\n",
        encoding="utf-8",
    )
    second = _run_fetch("ai-ops-validate.yml", child, tmp_path / "run2", self_hosted=True, cache=cache)
    assert second.returncode != 0
    assert not (tmp_path / "run2" / "ai-ops-kit").exists()


@pytest.mark.unit
def test_revoked_pin_is_refused_before_child_tools_run(tmp_path):
    remote = tmp_path / "kit"
    _init_kit_repo(remote, "3.1.4", revoked=frozenset({"3.1.4"}))
    child = _child(tmp_path, remote, "3.1.4")
    result = _run_fetch("ai-ops-record.yml", child, tmp_path / "run1", self_hosted=False)
    assert result.returncode != 0
    assert "отозван" in (result.stderr + result.stdout)


@pytest.mark.unit
def test_hosted_runner_still_clones_the_pinned_tag(tmp_path):
    remote = tmp_path / "kit"
    pin_sha = _init_kit_repo(remote, "3.1.4", poison_main=True)
    child = _child(tmp_path, remote, "3.1.4")
    bindir, log = _git_shim(tmp_path, fail_clone=False)
    result = _run_fetch(
        "ai-ops-lint.yml", child, tmp_path / "run1", self_hosted=False, path=bindir,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "clone --depth" in log.read_text(encoding="utf-8")
    dest = tmp_path / "run1" / "ai-ops-kit"
    assert _git(dest, "rev-parse", "HEAD").stdout.strip() == pin_sha
    assert (dest / "marker.txt").read_text(encoding="utf-8") == "release-3.1.4\n"


@pytest.mark.unit
def test_real_kit_pin_imports_package_from_the_clone(tmp_path):
    version = (KIT / "VERSION").read_text(encoding="utf-8").strip()
    remote = tmp_path / "kit"
    subprocess.run(["git", "clone", "-q", str(KIT), str(remote)], check=True, capture_output=True)
    _git(remote, "tag", "-f", f"v{version}")
    child = _child(tmp_path, remote, version)
    result = _run_fetch("ai-ops-lint.yml", child, tmp_path / "run1", self_hosted=False)
    assert result.returncode == 0, result.stderr + result.stdout
    dest = tmp_path / "run1" / "ai-ops-kit"
    assert (dest / "VERSION").read_text(encoding="utf-8").strip() == version
    assert (dest / "ai_ops_kit" / "lifecycle" / "child_doctor.py").is_file()


@pytest.mark.unit
def test_no_new_managed_files_and_no_release_claims_edit():
    """Ни нового registry-файла отзыва; orphan-правка release-claims без bump VERSION запрещена.

    `release_bump` обязан синхронно поднимать `VERSION` и `registry/release-claims.yaml` —
    согласованная правка в том же PR разрешена. Правка claims без VERSION (или с другой
    версией) — orphan edit, краснеет.
    """
    assert not (KIT / "registry" / "revoked-releases.yaml").exists()
    assert not (KIT / "ai_ops_kit" / "lifecycle" / "kit_delivery_pin.py").exists()
    from ai_ops_kit.lifecycle.child_doctor import REVOKED_RELEASES
    assert isinstance(REVOKED_RELEASES, frozenset)
    claims_changed = subprocess.run(
        ["git", "-C", str(KIT), "diff", "--name-only", "origin/main", "--",
         "registry/release-claims.yaml"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    if not claims_changed:
        return
    version_changed = subprocess.run(
        ["git", "-C", str(KIT), "diff", "--name-only", "origin/main", "--", "VERSION"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert version_changed, (
        "registry/release-claims.yaml изменён без VERSION — orphan edit; "
        "release_bump поднимает оба файла вместе"
    )
    claims = yaml.safe_load((KIT / "registry" / "release-claims.yaml").read_text(encoding="utf-8"))
    version = (KIT / "VERSION").read_text(encoding="utf-8").strip()
    assert str(claims.get("version", "")).strip() == version, (
        f"version в release-claims ({claims.get('version')!r}) != VERSION ({version!r})"
    )
