"""Pure coordination storage keeps bounded Git/read barriers without controller imports."""
import contextlib
from pathlib import Path
import subprocess

import pytest

from ai_ops_kit.context import repo_graph
from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_migration_store as store, session_read_budget
from ai_ops_kit.shared import gitio, lifecycle_store
from test_project_session import project as _project_fixture


@pytest.fixture
def project(tmp_path, monkeypatch):
    return _project_fixture.__wrapped__(tmp_path, monkeypatch)


def test_shared_root_lookup_preserves_real_subdirectory_normalization(project):
    nested = project / 'parent' / 'nested'
    nested.mkdir(parents=True)
    for lookup in (store.project_root, sessions.project_root):
        assert lookup(nested / '..' / 'nested') == project.resolve()


def test_root_lookup_keeps_bounded_git_inside_reentrant_read_phase(project, monkeypatch):
    for name in ("HookReadInterrupted", "_read_deadline", "_reading", "_read_timeout_action", "hook_read_budget", "reading"):
        assert getattr(store, name) is getattr(session_read_budget, name)
    calls = []
    def execute(arguments, *, timeout):
        assert store._reading.get() is True
        calls.append((arguments, timeout))
        return subprocess.CompletedProcess(arguments, 0, str(project) + '\n', '')
    monkeypatch.setattr(gitio, 'raw_group', execute)
    with store.hook_read_budget(2, on_blocked_read=lambda: pytest.fail('unexpected watchdog')):
        with store.reading():
            for lookup in (store.project_root, sessions.project_root):
                assert lookup(project) == project.resolve()
    assert calls == [(['-C', str(project), 'rev-parse', '--show-toplevel'], 10)] * 2
    assert not store._reading.get()


def test_root_lookup_preserves_refusal_and_bounded_diagnostic(project, monkeypatch):
    error = '  Git root unavailable ' + 'x' * 300 + '\n'
    calls = []
    def refused(arguments, *, timeout):
        calls.append((arguments, timeout))
        return subprocess.CompletedProcess(arguments, 128, 'must not become fallback', error)
    monkeypatch.setattr(gitio, 'raw_group', refused)
    for lookup in (store.project_root, sessions.project_root):
        with pytest.raises(ValueError) as caught:
            lookup(project)
        assert str(caught.value) == 'git rev-parse --show-toplevel недоступен: ' + error.strip()[:200]
    assert len(calls) == 2 and all(timeout == 10 for _, timeout in calls)


def test_expired_read_budget_prevents_git_before_guard_or_fallback(project, monkeypatch):
    calls = []
    monkeypatch.setattr(gitio, 'raw_group', lambda *args, **kwargs: calls.append(args))
    for lookup in (store.project_root, sessions.project_root):
        with store.hook_read_budget(0, on_blocked_read=lambda: pytest.fail('unexpected watchdog')):
            with pytest.raises(store.HookReadInterrupted):
                lookup(project)
    assert calls == []


@pytest.mark.parametrize('outer_read', [False, True])
def test_windows_lock_acquisition_keeps_shared_read_phase_and_disarms_before_body(tmp_path, monkeypatch, outer_read):
    events = []
    @contextlib.contextmanager
    def native_lock(path, *, exclusive, busy):
        assert exclusive is True and busy == 'busy'
        events.append(('acquire', store._reading.get()))
        yield
        events.append(('release', store._reading.get()))
    monkeypatch.setattr(lifecycle_store, 'windows_lock_file', native_lock)
    with store.hook_read_budget(2, on_blocked_read=lambda: pytest.fail('unexpected watchdog')):
        with store.reading() if outer_read else contextlib.nullcontext():
            with store.windows_lock(tmp_path / 'writer.lock', exclusive=True, busy='busy'):
                events.append(('body', store._reading.get()))
    assert events == [('acquire', True), ('body', outer_read), ('release', outer_read)]
    assert not store._reading.get()


def test_coordination_read_graph_excludes_intake_and_controller():
    root = Path(__file__).resolve().parents[2]
    graph = repo_graph.build_graph(root, subdirs=('ai_ops_kit',))
    frontier = ['ai_ops_kit/lifecycle/session_loss.py']
    reached = set(frontier)
    while frontier:
        for dependency in graph['import_edges'].get(frontier.pop(), []):
            if dependency not in reached:
                reached.add(dependency)
                frontier.append(dependency)
    assert not reached.intersection({'ai_ops_kit/lifecycle/session_loss_intake.py',
                                     'ai_ops_kit/lifecycle/project_session.py',
                                     'ai_ops_kit/cli/project_session.py',
                                     'ai_ops_kit/cli/project_session_completion.py'})
