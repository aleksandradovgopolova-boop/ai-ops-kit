"""Сообщение об отказе ведёт к действию, которое соответствует состоянию проекта."""
import sys
from types import SimpleNamespace
import shutil
import subprocess

import pytest
import yaml

from tests.unit._installer_helpers import KIT, _isolated_env, _make_child_repo, _run_cli

pytestmark = pytest.mark.unit


@pytest.mark.parametrize('stderr', ['', 'fatal: synthetic worktree refusal'])
def test_failed_update_worktree_has_a_safe_next_step_without_product_effects(tmp_path, monkeypatch, capsys, stderr):
    from installer import update_ops
    from tests.unit._installer_helpers import _tree_digest

    root = _make_child_repo(tmp_path / 'child')
    (root / '.ai-ops.yaml').write_bytes(b'parent: {}\n')
    managed = root / '.ai/managed'
    managed.mkdir(parents=True)
    (managed / 'fixture.txt').write_bytes(b'installed fixture')
    subprocess.run(['git', 'add', '.'], cwd=root, check=True)
    subprocess.run(['git', 'commit', '-qm', 'install fixture'], cwd=root, check=True)
    before = _tree_digest(root)
    index = (root / '.git/index').read_bytes()
    run = subprocess.run
    head = run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, check=True).stdout
    temporary = tmp_path / 'owned-update-temp'
    called = []

    def fresh(**kwargs):
        assert kwargs == {'prefix': 'ai-ops-update-'}
        temporary.mkdir()
        (temporary / 'own-sentinel').write_bytes(b'created by this operation')
        return str(temporary)

    def failed_add(argv, **kwargs):
        if argv[:5] == ['git', '-C', str(root), 'worktree', 'add']:
            called.append(argv)
            return subprocess.CompletedProcess(argv, 128, stdout='', stderr=stderr)
        assert argv[0] != sys.executable, 'nested update must never start after worktree refusal'
        return run(argv, **kwargs)

    monkeypatch.setattr(update_ops, '_ao', lambda: SimpleNamespace(REPO_ROOT=root, PKG=root))
    monkeypatch.setattr(update_ops, '_core', lambda: SimpleNamespace(_is_git_worktree=lambda p: True))
    monkeypatch.setattr(update_ops.tempfile, 'mkdtemp', fresh)
    monkeypatch.setattr(update_ops.subprocess, 'run', failed_add)
    assert update_ops._deferred_update('4.0.0', '4.0.1') == 1
    text = capsys.readouterr().out
    assert len(called) == 1 and not temporary.exists()
    assert _tree_digest(root) == before and (root / '.git/index').read_bytes() == index
    assert run(['git', 'rev-parse', 'HEAD'], cwd=root, capture_output=True, check=True).stdout == head
    assert 'git status' in text and 'git worktree list' in text
    assert './ai-ops update' in text and 'повторите' in text
    assert 'git branch -D' not in text and 'git worktree remove' not in text


@pytest.mark.parametrize("kind", ["preset", "bundle", "capability"])
def test_unknown_choice_lists_real_names_without_writing(tmp_path, kind):
    root = tmp_path / "child"
    root.mkdir()
    config = root / ".ai-ops.yaml"
    config.write_bytes(b"parent: {}\n")
    checksums = root / ".ai/managed/.checksums.json"
    checksums.parent.mkdir(parents=True)
    checksums.write_bytes(b"{}")
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    args = ("init", str(root), "--preset", "missing") if kind == "preset" else (kind, "add", "missing")
    if kind != "preset":
        pytest.importorskip("fcntl", reason="добавление наборов и навыков требует POSIX")
    result = _run_cli(root, *args)
    assert result.returncode == 2
    skills = yaml.safe_load((KIT / "manifest/ai-ops-manifest.yaml").read_bytes())["skills"]
    if kind == "capability":
        names = [s["id"] for s in skills["shipped"]]
    else:
        names = skills["installation_profiles"][kind + "s"]
    assert "Выберите" in result.stdout
    assert ", ".join(sorted(names)) in result.stdout
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_suggested_preset_can_be_installed(tmp_path):
    root = _make_child_repo(tmp_path / "проект")
    env = _isolated_env(tmp_path)
    env["CODEX_HOME"] = str(tmp_path / "codex-home")
    bad = _run_cli(root, "init", str(root), "--preset", "missing", env=env)
    assert bad.returncode == 2
    name = bad.stdout.split("Выберите профиль: ")[1].strip().split(", ")[0]
    good = _run_cli(root, "init", str(root), "--preset", name, env=env)
    assert good.returncode == 0, good.stderr + good.stdout
    assert (root / ".ai/managed/.checksums.json").is_file()


@pytest.mark.parametrize("cmd", ["init", "update", "bundle", "capability"])
def test_busy_project_says_when_to_retry(tmp_path, cmd):
    from installer.stack_profiles import install_lock

    pytest.importorskip("fcntl")
    env = _isolated_env(tmp_path)
    root = _make_child_repo(tmp_path / "child")
    # Этот локальный тест проверяет занятую блокировку после проверки версии.
    (root / ".ai-ops.yaml").write_text("parent: {update_channel: edge}\n", encoding="utf-8")
    checksums = root / ".ai/managed/.checksums.json"
    checksums.parent.mkdir(parents=True)
    checksums.write_bytes(b"{}")
    args = {"init": ("init", str(root)), "update": ("update",),
            "bundle": ("bundle", "add", "startup"), "capability": ("capability", "add", "repo-onboarding")}
    def files():
        return {p.relative_to(root).as_posix(): p.read_bytes()
                for p in root.rglob("*") if p.is_file() and ".git" not in p.relative_to(root).parts}

    before = files()
    with install_lock(root):
        result = _run_cli(root, *args[cmd], env=env)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "Дождитесь завершения" in result.stdout + result.stderr
    after = files()
    if cmd in ("bundle", "capability"):
        assert after.pop(".ai/runtime/sessions/.migrations/writer.lock") == b""
    assert after == before


@pytest.mark.skipif(not shutil.which("sh"), reason="обёртка требует sh")
@pytest.mark.parametrize("existing", [True, False])
def test_incomplete_child_selects_recovery_before_install(tmp_path, existing):
    wrapper = tmp_path / "ai-ops"
    shutil.copyfile(KIT / "templates/runtime/ai-ops-entry.sh", wrapper)
    if existing:
        (tmp_path / ".ai-ops.yaml").write_bytes(b"parent: {}\n")
    result = subprocess.run(["sh", str(wrapper), "update"], capture_output=True, encoding="utf-8",
                            cwd=tmp_path, timeout=10)
    assert result.returncode == 2
    assert ("git status" if existing else "из каталога исходников Кита") in result.stderr
    assert not (tmp_path / ".ai").exists()


@pytest.mark.parametrize("missing", [True, False])
def test_migration_stops_with_a_safe_next_step(tmp_path, monkeypatch, capsys, missing):
    from installer import aux_commands

    project = tmp_path / "child"
    project.mkdir()
    for step, code in (("first", "from pathlib import Path; import sys; "
                             "Path(sys.argv[1], 'count').open('a').write('1')"),
                       ("problem", "raise SystemExit(7)")):
        if step == "problem" and missing:
            break
        script = tmp_path / "migrations" / step / "up.py"
        script.parent.mkdir(parents=True)
        script.write_text(code, encoding="utf-8")
    monkeypatch.setattr(aux_commands, "_ao", lambda: SimpleNamespace(PKG=tmp_path, REPO_ROOT=project))
    monkeypatch.setattr(aux_commands, "_core", lambda: SimpleNamespace(
        manifest=lambda: {"package_migrations": {"chain": ["first", "problem"]}}))
    assert aux_commands.cmd_migrate() == 1
    assert (project / "count").read_text() == "1"
    text = capsys.readouterr().out
    assert "problem" in text and "git status" in text
    assert ("источник Кита" if missing else "код 7") in text



@pytest.mark.parametrize("kind", ["capability", "bundle"])
def test_without_flock_add_points_to_supported_environment(tmp_path, monkeypatch, kind):
    from installer import stack_profiles

    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(sys.modules, "fcntl", None)
    config = tmp_path / ".ai-ops.yaml"
    config.write_bytes(b"parent: {}")
    managed = tmp_path / ".ai/managed"
    managed.mkdir(parents=True)
    (managed / ".checksums.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="Linux или macOS"):
        stack_profiles.add_cli(["add", "missing"], kind, KIT, None)
    assert config.read_bytes() == b"parent: {}"
    assert not (tmp_path / ".ai/runtime").exists()


@pytest.mark.skipif(not shutil.which("sh"), reason="обёртка требует sh")
@pytest.mark.parametrize("staged", [False, True])
def test_removed_installation_is_visible_in_git(tmp_path, staged):
    root = _make_child_repo(tmp_path / "child")
    config = root / ".ai-ops.yaml"
    config.write_bytes(b"parent: {}")
    subprocess.run(["git", "add", ".ai-ops.yaml"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "install"], cwd=root, check=True)
    config.unlink()
    if staged:
        subprocess.run(["git", "add", "-u"], cwd=root, check=True)
    wrapper = root / "ai-ops"
    shutil.copyfile(KIT / "templates/runtime/ai-ops-entry.sh", wrapper)
    result = subprocess.run(["sh", str(wrapper), "update"], cwd=root, capture_output=True,
                            encoding="utf-8", timeout=10)
    assert result.returncode == 2 and "git status" in result.stderr
    assert "ai-ops init" not in result.stderr
    assert not config.exists()
