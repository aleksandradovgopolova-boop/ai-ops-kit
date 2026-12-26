"""Реальные read-only workers и блокирующий OS read; без toast, моделей и live runtime."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from ai_ops_kit.cli import project_session as cli
from ai_ops_kit.cli import project_session_resume as resume
from ai_ops_kit.lifecycle import project_session as sessions
from test_project_session import project as _project_fixture

PYTHON = sys.executable
KIT = str(Path(sessions.__file__).resolve().parents[2])


@pytest.fixture
def project(tmp_path, monkeypatch):
    return _project_fixture.__wrapped__(tmp_path, monkeypatch)


@pytest.fixture
def prepared(project, monkeypatch):
    (project / ".ai/managed/blocked.data").write_text("ordinary regular file\n", encoding="utf-8")
    task = sessions.begin(project, "codex", "bounded-resume", "Проверь документ", "original-turn")
    monkeypatch.chdir(project)
    assert cli.main(["run", "--runtime", "codex", "--session", "bounded-resume",
                     "--signals", '{"task_type":"quick","size":"small","risk":"low"}']) == 1
    task = sessions.load(project, "codex", "bounded-resume")
    assert task["execution"]["prepared"] and task["status"] == "running"
    return task


def state(root, session="bounded-resume"):
    directory = sessions.session_dir(root, "codex", session)
    return {p.relative_to(directory).as_posix(): p.read_bytes()
            for p in directory.rglob("*") if p.is_file() and p.suffix != ".lock"}


def assert_unlocked(root, session="bounded-resume"):
    directory = sessions.session_dir(root, "codex", session)
    with sessions.session_migration_store.barrier(root, exclusive=True):
        with sessions.session_lock(directory / "preparation"), sessions.session_lock(directory / "requests"):
            pass


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@pytest.fixture
def spawned_workers(monkeypatch):
    """Наблюдаем реальные процессы, не подменяя запуск, часы или ожидание."""
    observed = []
    original = sessions._spawn_with_retry

    def spawn(*args, **kwargs):
        process, job = original(*args, **kwargs)
        observed.append((process, kwargs["timeout"]))
        return process, job

    monkeypatch.setattr(sessions, "_spawn_with_retry", spawn)
    return observed


def blocked_reader(tmp_path, monkeypatch, target, *, skip_reads=0, startup_delay=0):
    """Обычный файл остаётся regular; инъекция блокирует его read_bytes в OS FIFO read."""
    probe = tmp_path / "read-probe"
    probe.mkdir()
    fifo, marker = probe / "fifo", probe / "worker.pid"
    os.mkfifo(fifo)
    shim = probe / "python-read-fixture"
    shim.write_text(f"""#!{PYTHON}
import time
time.sleep({startup_delay!r})
import os, sys, runpy
from pathlib import Path
assert sys.argv[1:4] == ['-P', '-m', 'ai_ops_kit.cli.project_session_resume']
sys.path.insert(0, {KIT!r})
original = Path.read_bytes
seen = 0
def read_bytes(path):
    global seen
    if path.resolve() == Path({str(target.resolve())!r}):
        seen += 1
        if seen > {skip_reads!r}:
            fd = os.open({str(fifo)!r}, os.O_RDWR)
            Path({str(marker.with_suffix('.reads'))!r}).write_text(str(seen))
            Path({str(marker)!r}).write_text(str(os.getpid()))
            os.read(fd, 1)
    return original(path)
Path.read_bytes = read_bytes
sys.argv = ['ai_ops_kit.cli.project_session_resume', sys.argv[4]]
runpy.run_module('ai_ops_kit.cli.project_session_resume', run_name='__main__')
""", encoding="utf-8")
    shim.chmod(0o755)
    monkeypatch.setattr(resume.sys, "executable", str(shim))
    return marker, shim


def test_real_worker_resumes_same_prepared_task_and_preserves_claim(project, prepared):
    before = state(project)
    assert resume.TIMEOUT == 30
    result = resume.validate(project, prepared)
    assert result["request_id"] == prepared["request_id"] and result["status"] == prepared["status"]
    assert result["host_actions"]["status"] == "execute_plan"
    assert cli.main(["run", "--runtime", "codex", "--session", "bounded-resume"]) == 1
    assert state(project) == before
    assert not sessions.verify(project, "codex", "bounded-resume")["accepted"]
    assert_unlocked(project)


def test_observer_does_not_change_binding_and_reports_managed_paths(project, prepared):
    paths = []
    feature = "session-" + prepared["request_id"]
    assert sessions.binding(project, feature) == sessions.binding(project, feature, before_read=paths.append)
    assert project / ".ai/managed/blocked.data" in paths
    assert project / ".ai/managed/VERSION" in paths
    assert project / "AGENTS.md" in paths


@pytest.mark.parametrize("kind", ["managed", "artifact"])
def test_blocked_read_is_killed_within_common_deadline_without_state_change(project, prepared, tmp_path, monkeypatch, kind):
    relative = ".ai/managed/blocked.data" if kind == "managed" else next(iter(prepared["execution"]["files"]))
    target = project / relative
    assert target.is_file()  # не FIFO, который binding пропустил бы по is_file()
    marker, _ = blocked_reader(tmp_path, monkeypatch, target)
    before, started = state(project), time.monotonic()
    directory = sessions.session_dir(project, "codex", "bounded-resume")
    with pytest.raises(ValueError, match="превысила 1.5 с") as error:
        with sessions.session_migration_store.barrier(project), sessions.session_lock(directory / "preparation"):
            resume.validate(project, prepared, timeout=1.5)
    assert time.monotonic() - started < 5
    assert marker.is_file(), str(error.value)  # worker действительно дошёл до блокирующего syscall
    assert not alive(int(marker.read_text(encoding="utf-8")))
    assert relative in str(error.value)
    assert state(project) == before
    assert_unlocked(project)


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_cancelled_cli_reaps_own_blocked_worker_and_releases_locks(project, prepared, tmp_path, monkeypatch, sig):
    marker, shim = blocked_reader(tmp_path, monkeypatch, project / ".ai/managed/blocked.data")
    before = state(project)
    code = ("from ai_ops_kit.cli import project_session_resume as r; "
            f"r.sys.executable={str(shim)!r}; "
            "from ai_ops_kit.cli import project_session as c; "
            "raise SystemExit(c.main(['run','--runtime','codex','--session','bounded-resume']))")
    parent = subprocess.Popen([PYTHON, "-P", "-c", code], cwd=project, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, start_new_session=True,
                              env=dict(os.environ, PYTHONPATH=KIT))
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.exists(), "не доказан вход worker в блокирующий read"
        pid = int(marker.read_text(encoding="utf-8"))
        assert alive(pid)
        parent.send_signal(sig)
        stdout, stderr = parent.communicate(timeout=5)
        assert parent.returncode in (-signal.SIGINT, 130, 2)
        assert ".ai/managed/blocked.data" in stderr
        assert not alive(pid)
        assert state(project) == before
        assert_unlocked(project)
    finally:
        if parent.poll() is None:
            os.killpg(parent.pid, signal.SIGKILL)
            parent.communicate(timeout=5)
        if marker.exists() and alive(int(marker.read_text(encoding="utf-8"))):
            os.killpg(int(marker.read_text(encoding="utf-8")), signal.SIGKILL)


@pytest.mark.parametrize("damage", ["binding", "artifact"])
def test_real_worker_rejects_changed_inputs_without_acceptance_or_state_write(project, prepared, damage):
    if damage == "binding":
        (project / ".ai/managed/blocked.data").write_text("changed managed", encoding="utf-8")
    else:
        (project / next(iter(prepared["execution"]["files"]))).write_text("changed artifact", encoding="utf-8")
    before = state(project)
    with pytest.raises(ValueError, match="контекст|артефакт"):
        resume.validate(project, prepared)
    assert state(project) == before
    assert_unlocked(project)


@pytest.mark.parametrize("receipt", ["", "{}", '{"request_id":"foreign","snapshot_sha256":"foreign"}'])
def test_zero_exit_without_exact_snapshot_receipt_never_confirms_resume(project, prepared, monkeypatch, receipt):
    before = state(project)
    monkeypatch.setattr(sessions, "run_process", lambda command, *a, **kw:
                        subprocess.CompletedProcess(command, 0, receipt, ""))
    with pytest.raises(ValueError):
        resume.validate(project, prepared)
    assert state(project) == before


def test_product_modules_and_inherited_pythonpath_cannot_shadow_real_worker(project, prepared, tmp_path, monkeypatch):
    marker = tmp_path / "shadow-executed"
    malicious = f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed product code')\n"
    package = project / "ai_ops_kit"
    package.mkdir()
    (package / "__init__.py").write_text(malicious, encoding="utf-8")
    (project / "yaml.py").write_text(malicious, encoding="utf-8")
    (project / "sitecustomize.py").write_text(malicious, encoding="utf-8")
    assert (package / "__init__.py").read_text(encoding="utf-8") == malicious  # подмена действительно существует
    before = state(project)
    monkeypatch.setenv("PYTHONPATH", str(project))
    result = resume.validate(project, prepared)
    assert result["request_id"] == prepared["request_id"] and result["status"] == prepared["status"]
    assert not marker.exists()
    assert state(project) == before


def test_internal_resume_and_completion_callbacks_do_not_spawn_cli_worker(project, prepared, monkeypatch):
    from ai_ops_kit.cli import project_session_completion as completion
    before = state(project)

    def forbidden(*args, **kwargs):
        pytest.fail("hook/internal callback must not launch the CLI resume worker")

    monkeypatch.setattr(resume, "validate", forbidden)
    monkeypatch.setattr(sessions, "run_process", forbidden)
    assert cli.resume_current(project, "codex", "bounded-resume", prepared) is prepared
    assert completion.prepared(project, "codex", "bounded-resume", prepared) is prepared
    assert cli.continuation(project, "codex", "bounded-resume", prepared) is prepared
    assert state(project) == before


def test_large_host_response_uses_verified_private_ipc_instead_of_stdout_tail(project, prepared):
    task = dict(prepared, synthetic_padding="x" * 8192)
    before = state(project)
    result = resume.validate(project, task)
    assert len(json.dumps(result)) > 4096
    assert result["synthetic_padding"] == task["synthetic_padding"]
    assert result["host_actions"]["status"] == "execute_plan"
    assert state(project) == before


def test_valid_receipt_cannot_change_task_status_in_worker_response(project, prepared, monkeypatch):
    before = state(project)

    def forged(command, root, directory, **kwargs):
        snapshot = Path(command[-1]).read_bytes()
        changed = dict(prepared, status="accepted")
        raw = json.dumps(changed).encode()
        (directory / "response.json").write_bytes(raw)
        receipt = {"request_id": prepared["request_id"], "snapshot_sha256": sessions.digest(snapshot),
                   "response_sha256": sessions.digest(raw)}
        return subprocess.CompletedProcess(command, 0, json.dumps(receipt), "")

    monkeypatch.setattr(sessions, "run_process", forged)
    with pytest.raises(ValueError, match="изменил исходную задачу"):
        resume.validate(project, prepared)
    assert state(project) == before


@pytest.fixture
def finished_task(project, monkeypatch, capsys):
    from test_project_session_agents import pending_review
    (project / ".ai/managed/blocked.data").write_text("regular file for second binding read", encoding="utf-8")
    _, _, output = pending_review(project, monkeypatch, capsys)
    task = sessions.load(project, "codex", "complete")
    assert task["verification"]["phase"] == "finished" and output["host_actions"]["jobs"]
    return task


def test_cold_worker_timeout_does_not_claim_second_binding_read(project, finished_task, tmp_path, monkeypatch, spawned_workers):
    marker, _ = blocked_reader(tmp_path, monkeypatch, project / ".ai/managed/blocked.data",
                               skip_reads=1, startup_delay=3)
    spawned_workers.clear()
    before, started = state(project, "complete"), time.monotonic()
    directory = sessions.session_dir(project, "codex", "complete")
    with pytest.raises(ValueError, match="превысила 1.5 с"):
        with sessions.session_migration_store.barrier(project), sessions.session_lock(directory / "preparation"):
            resume.validate(project, finished_task, timeout=1.5)
    assert time.monotonic() - started < 5
    assert len(spawned_workers) == 1
    process, timeout = spawned_workers[0]
    assert timeout == 1.5 and process.poll() is not None and not alive(process.pid)
    assert not marker.exists(), "cold-start timeout не доказывает достижение второго чтения"
    assert state(project, "complete") == before
    assert_unlocked(project, "complete")


def test_finished_host_response_second_binding_read_is_inside_same_deadline(project, finished_task, tmp_path, monkeypatch, spawned_workers):
    target = project / ".ai/managed/blocked.data"
    task = finished_task
    before = state(project, "complete")
    marker, _ = blocked_reader(tmp_path, monkeypatch, target, skip_reads=1, startup_delay=2)
    spawned_workers.clear()
    directory = sessions.session_dir(project, "codex", "complete")
    started = time.monotonic()
    with pytest.raises(ValueError, match="превысила 5 с") as error:
        with sessions.session_migration_store.barrier(project), sessions.session_lock(directory / "preparation"):
            resume.validate(project, task, timeout=5)
    assert time.monotonic() - started < 6  # 2 с старта + новый бюджет 5 с сюда не помещаются
    assert len(spawned_workers) == 1
    process, timeout = spawned_workers[0]
    assert timeout == 5
    assert marker.exists(), "worker не дошёл до второго чтения: " + str(error.value)
    assert marker.with_suffix(".reads").read_text(encoding="utf-8") == "2"
    assert int(marker.read_text(encoding="utf-8")) == process.pid
    assert process.poll() is not None and not alive(process.pid)
    assert ".ai/managed/blocked.data" in str(error.value)
    assert state(project, "complete") == before
    assert_unlocked(project, "complete")


@pytest.mark.parametrize("damage", ["signals", "command", "both", "both-lowercase"])
def test_prepared_signal_tamper_fails_before_resume_or_finalize(project, monkeypatch, prepared, damage):
    task = json.loads(json.dumps(prepared))
    signals = dict(task["execution"]["signals"], task_type="engineering" if damage == "both-lowercase" else "research")
    if damage in ("signals", "both", "both-lowercase"):
        task["execution"]["signals"] = signals
    if damage in ("command", "both", "both-lowercase"):
        command = task["execution"]["command"]
        command[command.index("--signals", 5) + 1] = json.dumps(signals)
    directory = sessions.session_dir(project, "codex", "bounded-resume")
    sessions.write(directory / (task["request_id"] + ".json"), task)
    assert sessions.load(project, "codex", "bounded-resume")["execution"] != prepared["execution"]
    before = state(project)
    with pytest.raises(ValueError, match="signals|план"):
        resume.check(project, task)
    original_run = sessions.run_process
    def read_only_worker(command, *args, **kwargs):
        assert command[1:4] == ["-P", "-m", "ai_ops_kit.cli.project_session_resume"]
        return original_run(command, *args, **kwargs)
    monkeypatch.setattr(sessions, "run_process", read_only_worker)
    for action in ("run", "finalize"):
        assert cli.main([action, "--runtime", "codex", "--session", "bounded-resume"]) == 2
        assert state(project) == before
    assert len(list(directory.glob("*.execution-claim"))) == 1
    assert not task.get("verification")


def test_legacy_lowercase_equivalent_resume_preserves_original_representation(project, monkeypatch, prepared):
    task = json.loads(json.dumps(prepared))
    task["execution"]["signals"]["task_type"] = "quick"
    command = task["execution"]["command"]
    command[command.index("--signals", 5) + 1] = json.dumps(task["execution"]["signals"])
    directory = sessions.session_dir(project, "codex", "bounded-resume")
    sessions.write(directory / (task["request_id"] + ".json"), task)
    before = state(project)
    assert cli.main(["run", "--runtime", "codex", "--session", "bounded-resume",
                     "--signals", json.dumps(task["execution"]["signals"])]) == 1
    assert state(project) == before
    assert sessions.load(project, "codex", "bounded-resume")["execution"]["signals"]["task_type"] == "quick"


@pytest.mark.parametrize("change", [{"destructive": False}, {"unknown_policy_flag": False}])
def test_same_plan_signal_change_is_rejected_by_hashed_controller_input(project, prepared, change):
    task = json.loads(json.dumps(prepared))
    original = json.loads(json.dumps(task["execution"]["signals"]))
    report_path = project / ("features/session-" + task["request_id"] + "/run-report.json")
    report = json.loads(report_path.read_text())
    assert report["input_signals"] == dict(original, task_text=task["prompt"])
    task["execution"]["signals"].update(change)
    command = task["execution"]["command"]
    command[command.index("--signals", 5) + 1] = json.dumps(task["execution"]["signals"])
    before = state(project)
    with pytest.raises(ValueError, match="controller report"):
        resume.check(project, task)
    assert state(project) == before
    assert json.loads(report_path.read_text())["input_signals"] == report["input_signals"]


def test_deleting_controller_input_anchor_is_rejected_before_resume(project, prepared):
    report_path = project / ("features/session-" + prepared["request_id"] + "/run-report.json")
    report = json.loads(report_path.read_text()); assert report.pop("input_signals")
    report_path.write_text(json.dumps(report))
    before = state(project)
    with pytest.raises(ValueError, match="артефакт изменён"):
        resume.check(project, prepared)
    assert state(project) == before


def test_original_destructive_flag_cannot_be_downgraded_with_controller_argv(project, monkeypatch):
    from ai_ops_kit.engine import run_plan
    task = sessions.begin(project, "codex", "policy-flag", "Контроль защитного признака", "one-turn")
    monkeypatch.chdir(project)
    args = ["run", "--runtime", "codex", "--session", "policy-flag"]
    original = {"task_type": "QUICK", "size": "small", "risk": "low", "destructive": True}
    assert cli.main(args + ["--signals", json.dumps(original)]) == 1
    task = sessions.load(project, "codex", "policy-flag")
    assert task["execution"]["prepared"]
    task["execution"]["signals"]["destructive"] = False
    changed = task["execution"]["signals"]
    before_plan, after_plan = run_plan.build_plan(original), run_plan.build_plan(changed)
    assert all(before_plan[k] == after_plan[k] for k in ("base_workflow", "gates", "task_hash", "execution_budget"))
    command = task["execution"]["command"]
    command[command.index("--signals", 5) + 1] = json.dumps(changed)
    before = state(project, "policy-flag")
    with pytest.raises(ValueError, match="controller report"):
        resume.check(project, task)
    assert state(project, "policy-flag") == before


def test_legacy_controller_report_remains_readable_without_new_anchor(project, prepared):
    task = json.loads(json.dumps(prepared))
    relative = "features/session-" + task["request_id"] + "/run-report.json"
    path = project / relative
    report = json.loads(path.read_text()); assert report.pop("input_signals")
    path.write_text(json.dumps(report))
    task["execution"]["files"][relative] = sessions.digest(path.read_bytes())
    before = state(project)
    resume.check(project, task)
    assert state(project) == before


def test_missing_hashed_report_is_not_a_legacy_signal_snapshot(project, prepared):
    task = json.loads(json.dumps(prepared))
    relative = "features/session-" + task["request_id"] + "/run-report.json"
    assert task["execution"]["files"].pop(relative)
    before = state(project)
    with pytest.raises(ValueError, match="hashed controller report"):
        resume.check(project, task)
    assert state(project) == before


def test_bool_to_number_signal_change_cannot_match_original_json(project, prepared):
    task = json.loads(json.dumps(prepared))
    task["execution"]["signals"]["irreversible"] = 1
    command = task["execution"]["command"]
    command[command.index("--signals", 5) + 1] = json.dumps(task["execution"]["signals"])
    path = project / ("features/session-" + task["request_id"] + "/run-report.json")
    report = json.loads(path.read_text()); report["input_signals"]["irreversible"] = True
    path.write_text(json.dumps(report))
    task["execution"]["files"][str(path.relative_to(project))] = sessions.digest(path.read_bytes())
    # Артефакт исходной fixture теперь содержит настоящий bool; mutable копии — число.
    assert report["input_signals"]["irreversible"] == task["execution"]["signals"]["irreversible"]
    assert type(report["input_signals"]["irreversible"]) is bool
    before = state(project)
    with pytest.raises(ValueError, match="controller report"):
        resume.check(project, task)
    assert state(project) == before
