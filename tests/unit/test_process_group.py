"""Уборка за собственной группой процесса: POSIX — killpg, Windows — Job Object.

Повод: на Windows `os.killpg` нет, и `run_process` падал AttributeError ПОСЛЕ успешного
выхода планировщика — задача помечалась неподтверждённой, а хук отклонял каждое следующее
сообщение сессии.
"""
import os
import subprocess
import sys
import time

import pytest

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.shared import process_group


def orphan_parent(held, *, parent_stays=False):
    """Родитель запускает внука, который держит файл открытым, и не ждёт его.

    Windows не даст удалить файл, пока внук жив: удаление — прямой пруф уборки потомков.
    Только системные cmd/ping: Python из Microsoft Store запускается через брокер AppX и
    выходит из Job Object, и тест проверял бы установку интерпретатора, а не кит.
    """
    tail = "ping -n 60 127.0.0.1 >nul" if parent_stays else "ping -n 2 127.0.0.1 >nul & echo parent done"
    return f'cmd.exe /d /c start "" /b cmd.exe /d /c "ping -n 60 127.0.0.1 > "{held}"" & {tail}'


def _released(path, seconds=2.0):
    deadline = time.monotonic() + seconds
    while True:
        try:
            path.unlink()
            return True
        except PermissionError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)


@pytest.mark.unit
def test_run_process_cleanup_never_calls_killpg_when_windows_job_owns_group(tmp_path, monkeypatch):
    """Ветка Windows выбирается по владельцу группы, а не по наличию os.killpg (проверяется и на Linux)."""
    terminated = []

    class Owner:
        def terminate(self):
            terminated.append(True)

    def spawn(command, **kwargs):
        assert "start_new_session" not in kwargs
        return subprocess.Popen(command, **kwargs), Owner()

    monkeypatch.setattr(sessions.process_group, "spawn", spawn)
    monkeypatch.delattr(sessions.os, "killpg", raising=False)
    result = sessions.run_process([sys.executable, "-c", "print('finished')"], tmp_path, tmp_path)
    assert result.returncode == 0 and result.stdout.strip() == "finished"
    assert terminated == [True]


@pytest.mark.unit
@pytest.mark.skipif(os.name != "posix", reason="POSIX session semantics")
def test_spawn_on_posix_starts_own_session_without_windows_owner():
    process, owner = process_group.spawn([sys.executable, "-c", "import os; print(os.getpgid(0))"],
                                         stdout=subprocess.PIPE, text=True)
    out, _ = process.communicate(timeout=10)
    assert owner is None
    assert int(out) == process.pid


@pytest.mark.unit
@pytest.mark.skipif(os.name != "nt", reason="requires real Windows Job Objects")
def test_windows_run_process_finishes_and_releases_orphaned_descendant(tmp_path):
    held = tmp_path / "held"
    result = sessions.run_process(orphan_parent(held), tmp_path, tmp_path, timeout=30)
    assert result.returncode == 0 and "parent done" in result.stdout
    assert held.is_file()
    assert _released(held), "потомок пережил уборку run_process"


@pytest.mark.unit
@pytest.mark.skipif(os.name != "nt", reason="requires real Windows Job Objects")
def test_windows_spawn_contains_process_and_terminate_is_idempotent(tmp_path):
    held = tmp_path / "held"
    process, owner = process_group.spawn(orphan_parent(held), stdout=subprocess.DEVNULL)
    assert owner is not None and owner.contained
    assert process.wait(timeout=30) == 0
    assert held.is_file()
    owner.terminate()
    owner.terminate()
    assert not owner.contained
    assert _released(held), "потомок пережил закрытие Job Object"


@pytest.mark.unit
@pytest.mark.skipif(os.name != "nt", reason="requires real Windows Job Objects")
def test_windows_spawn_failure_after_create_leaves_no_suspended_process(monkeypatch):
    started = []
    real_popen = subprocess.Popen

    def popen(*args, **kwargs):
        started.append(real_popen(*args, **kwargs))
        return started[-1]

    def refuse(self):
        raise OSError("assignment refused")

    monkeypatch.setattr(process_group.subprocess, "Popen", popen)
    monkeypatch.setattr(process_group.WindowsJob, "_adopt_and_resume", refuse)
    with pytest.raises(OSError, match="assignment refused"):
        process_group.spawn([sys.executable, "-c", "pass"], stdout=subprocess.PIPE)
    assert len(started) == 1 and started[0].poll() is not None


@pytest.mark.unit
@pytest.mark.skipif(os.name != "nt", reason="requires real Windows Job Objects")
def test_windows_codex_transport_close_releases_descendant(tmp_path):
    from ai_ops_kit.providers.codex_transport import RPC

    held = tmp_path / "held"
    # Родитель не выходит сам: close() должен снять и его, и внука.
    rpc = RPC(orphan_parent(held, parent_stays=True), tmp_path, timeout=30)
    deadline = time.monotonic() + 10
    while not held.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert held.is_file()
    rpc.close()
    assert rpc.process.poll() is not None
    assert _released(held), "потомок пережил RPC.close()"
