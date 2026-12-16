"""#1759: предпросмотр маршрутизируется до любого установочного действия."""
from __future__ import annotations

import importlib
import importlib.util
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from _installer_helpers import _make_child_repo

pytestmark = pytest.mark.unit
KIT = Path(__file__).resolve().parents[2]


def installer():
    spec = importlib.util.spec_from_file_location("preview_installer", KIT / "installer/ai_ops.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._setup_ops()
    return module, importlib.import_module("setup_run")


def test_preview_only_executes_read_git_and_never_enters_writer(tmp_path, monkeypatch, capsys):
    module, run = installer()
    root = _make_child_repo(tmp_path / "child")
    ops = module._setup_ops()
    commit = importlib.import_module("setup_commit")

    def forbidden(*args, **kwargs):
        pytest.fail("предпросмотр вошёл в установочную цепочку")

    monkeypatch.setattr(run.SetupRun, "__init__", forbidden)
    monkeypatch.setattr(ops, "_setup_steps", forbidden)
    monkeypatch.setattr(ops, "_run_managed_intent", forbidden)
    monkeypatch.setattr(commit, "commit_kit_files", forbidden)
    real_popen, commands = run.subprocess.Popen, []

    def read_git(argv, **kwargs):
        commands.append(argv)
        assert kwargs["env"]["GIT_OPTIONAL_LOCKS"] == "0"
        return real_popen(argv, **kwargs)

    monkeypatch.setattr(run.subprocess, "Popen", read_git)
    assert ops.cmd_setup(root, apply=False) == 0
    assert len(commands) == 1 and Path(commands[0][0]).is_absolute()
    assert commands[0][1:] == ["rev-parse", "--is-inside-work-tree"]
    output = capsys.readouterr().out
    assert "не точный файловый diff" in output
    assert "не подтверждение готовности" in output
    assert not (root / ".ai").exists()


def test_non_git_preview_fails_before_creating_journal(tmp_path, capsys):
    module, _ = installer()
    assert module._setup_ops().cmd_setup(tmp_path, apply=False) == 2
    assert list(tmp_path.iterdir()) == []
    assert "нужен Git-репозиторий" in capsys.readouterr().out


def test_missing_target_is_not_created(tmp_path):
    module, _ = installer()
    root = tmp_path / "missing"
    assert module._setup_ops().cmd_setup(root, apply=False) == 2
    assert not root.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX executable fixture; Windows использует тот же guard")
def test_preview_does_not_execute_git_from_project(tmp_path):
    from _installer_helpers import _run_cli
    root = _make_child_repo(tmp_path / "child")
    witness = tmp_path / "project-code-executed"
    fake = root / "git"
    fake.write_text(f"#!{sys.executable}\nfrom pathlib import Path\n"
                    f"Path({str(witness)!r}).touch()\nprint('true')\n", encoding="utf-8")
    fake.chmod(0o755)
    result = _run_cli(root, "setup", ".", "--dry-run",
                      env=dict(os.environ, PATH=str(root) + os.pathsep + os.environ.get("PATH", ""),
                               PYTHONDONTWRITEBYTECODE="1"))
    assert not witness.exists(), "предпросмотр исполнил код проверяемого проекта"
    assert result.returncode == 2
    assert not (root / ".ai").exists()


@pytest.mark.parametrize("failure", [OSError("private sentinel"), KeyboardInterrupt()])
def test_preflight_start_failure_is_not_ready_and_restores_signal(tmp_path, monkeypatch, capsys, failure):
    _, run = installer()
    previous = run.signal.getsignal(run.signal.SIGTERM)
    calls = []

    def fail(*args, **kwargs):
        calls.append(args)
        raise failure

    monkeypatch.setattr(run.subprocess, "Popen", fail)
    assert run.preview_setup(tmp_path, timeout=1) == 1
    assert len(calls) == 1
    assert run.signal.getsignal(run.signal.SIGTERM) == previous
    assert list(tmp_path.iterdir()) == []
    output = capsys.readouterr().out
    assert "План применения" not in output
    assert "private sentinel" not in output


@pytest.mark.parametrize("original", [None, "full"])
@pytest.mark.parametrize("raises", [False, True])
def test_minimal_preview_does_not_leak_profile_environment(tmp_path, monkeypatch, original, raises):
    _, run = installer()
    if original is None:
        monkeypatch.delenv("AI_OPS_INSTALL_PROFILE", raising=False)
    else:
        monkeypatch.setenv("AI_OPS_INSTALL_PROFILE", original)
    calls = []

    def setup(path, **kwargs):
        calls.append((path, kwargs, os.environ.get("AI_OPS_INSTALL_PROFILE")))
        if raises:
            raise RuntimeError("cancelled caller")
        return 0

    args = [str(tmp_path), "--dry-run", "--minimal"]
    if raises:
        with pytest.raises(RuntimeError):
            run.setup_cli(args, setup)
    else:
        assert run.setup_cli(args, setup) == 0
    assert len(calls) == 1
    assert calls[0][1] == {"apply": False, "timeout": 150.0}
    assert calls[0][2] == "minimal"
    assert os.environ.get("AI_OPS_INSTALL_PROFILE") == original


@pytest.mark.parametrize("flags", [["--unknown"], ["--timeout-seconds", "nan"],
                                   ["--timeout-seconds", "0"]])
def test_invalid_preview_flags_do_not_call_setup(tmp_path, flags):
    _, run = installer()
    calls = []
    with pytest.raises(SystemExit) as result:
        run.setup_cli([str(tmp_path), "--dry-run", *flags], lambda *a, **k: calls.append((a, k)))
    assert result.value.code == 2
    assert calls == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="настоящий POSIX SIGTERM; Windows cleanup проверяется отдельно")
def test_preview_sigterm_stops_its_worker_without_creating_runtime(tmp_path):
    root = _make_child_repo(tmp_path / "child")
    witness = tmp_path / "worker.pid"
    script = (f"from pathlib import Path; import os,time; p=Path({str(witness)!r}); "
              "tmp=p.with_suffix('.pending'); tmp.write_text(str(os.getpid())); tmp.replace(p); time.sleep(30)")
    launcher = (
        f"import sys; sys.path.insert(0,{str(KIT / 'installer')!r}); import setup_run; "
        "from pathlib import Path; real=setup_run.subprocess.Popen\n"
        f"def spawn(argv, **kwargs): return real([sys.executable,'-c',{script!r}],**kwargs)\n"
        "setup_run.subprocess.Popen=spawn\n"
        f"sys.exit(setup_run.preview_setup(Path({str(root)!r}),timeout=10))")
    protected = {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    parent = subprocess.Popen([sys.executable, "-c", launcher], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    worker = None
    try:
        deadline = time.monotonic() + 5
        while not witness.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert witness.exists(), "нет witness реально запущенного worker"
        worker = int(witness.read_text())
        parent.send_signal(signal.SIGTERM)
        output, errors = parent.communicate(timeout=5)
        assert parent.returncode == 1, (output, errors)
        with pytest.raises(ProcessLookupError):
            os.kill(worker, 0)
        worker = None  # Уже reaped: в cleanup не сигналим по историческому PID.
        assert not (root / ".ai").exists()
        assert {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()} == protected
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.communicate(timeout=3)
        if worker is not None:
            try:
                os.killpg(worker, signal.SIGKILL)
            except ProcessLookupError:
                pass
