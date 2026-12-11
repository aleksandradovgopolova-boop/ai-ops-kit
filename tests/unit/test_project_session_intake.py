"""Классификация current-session до claim и неизменяемые signals; без живых моделей."""
import json
import pytest
import yaml
from ai_ops_kit.cli.project_session import hook
from ai_ops_kit.lifecycle import project_session as sessions
from test_project_session import project as _project_fixture, complete_prepared_spec


@pytest.fixture
def project(tmp_path, monkeypatch):
    return _project_fixture.__wrapped__(tmp_path, monkeypatch)

@pytest.mark.parametrize("task_type", [None, "", {}, "not-a-workflow"])
def test_current_agent_requires_classification_before_claim(project, monkeypatch, task_type):
    from ai_ops_kit.cli import project_session as cli
    task = sessions.begin(project, "codex", "classified-intake", "Исследуй обработку пустой строки", "one-turn")
    monkeypatch.chdir(project)
    signals = {"size": "small", "risk": "low"}
    if task_type is not None:
        signals["task_type"] = task_type
    monkeypatch.setattr(sessions, "run_process", lambda *a, **k: pytest.fail("controller до классификации"))
    args = ["run", "--runtime", "codex", "--session", "classified-intake"]
    assert cli.main(args + ["--signals", json.dumps(signals)]) == 2
    current = sessions.load(project, "codex", "classified-intake")
    assert current["request_id"] == task["request_id"] and current["status"] == "pending"
    assert "execution" not in current
    assert any(m["signal"] == "task_type" for m in current["intake"]["missing"])
    assert not list(sessions.session_dir(project, "codex", "classified-intake").glob("*.execution-claim"))
    assert not (project / ("features/session-" + task["request_id"])).exists()


@pytest.mark.parametrize(("given", "expected"), [
    ("engineering", "ENGINEERING"), ("critical", "CRITICAL"), ("ReSeArCh", "RESEARCH"),
    ("research", "RESEARCH"), ("quick", "QUICK"), ("QUICK", "QUICK"),
    ("market-scan", "RESEARCH"), ("ai-feature", "AI_FEATURE"),
    ("bug-fix", "QUICK"), ("feature", "ENGINEERING"), ("epic", "PRODUCT"),
])
def test_current_intake_preserves_registry_classification(given, expected):
    from ai_ops_kit.cli import project_session as cli
    from ai_ops_kit.engine import run_plan
    original = {"intake": {"signals": {"task_type": given, "size": "small", "risk": "low"}}}
    before = json.loads(json.dumps(original))
    signals = cli.intake_signals(original, None, canonical=True)
    assert not cli.current_intake_missing(signals)
    assert signals["task_type"] == expected
    assert run_plan.build_plan(signals)["base_workflow"] == expected
    assert original == before


def test_current_intake_preserves_exact_registry_alias_precedence(monkeypatch):
    from ai_ops_kit.cli import project_session as cli
    from ai_ops_kit.engine import run_plan
    registry = {"workflows": {
        "QUICK": {"selection_criteria": {"task_type": ["market"]}},
        "RESEARCH": {"selection_criteria": {"task_type": ["Market"]}},
    }}
    monkeypatch.setattr(run_plan, "load", lambda _: registry)
    names, _ = cli.current_task_types()
    assert cli.current_task_type("market", names) == "QUICK"
    assert cli.current_task_type("Market", names) == "RESEARCH"
    assert cli.current_task_type("MARKET", names) is None
    assert cli.current_task_type("ReSeArCh", names) == "RESEARCH"


def test_current_intake_canonicalization_preserves_critical_risk_escalation():
    from ai_ops_kit.cli import project_session as cli
    from ai_ops_kit.shared import ai_route
    signals = cli.intake_signals({}, '{"task_type":"quick","size":"small","risk":"critical"}', canonical=True)
    result = ai_route.route(signals)
    assert result["workflow"] == "CRITICAL" and result["human_approval_required"] is True
    assert signals["risk"] == "critical"


def test_missing_classification_resumes_same_intake_as_research(project, monkeypatch, capsys):
    from ai_ops_kit.cli import project_session as cli
    task = sessions.begin(project, "codex", "research-intake", "Исследуй обработку пустой строки", "one-turn")
    monkeypatch.chdir(project)
    args = ["run", "--runtime", "codex", "--session", "research-intake"]
    assert cli.main(args + ["--signals", '{"size":"small","risk":"low"}']) == 2
    directory = sessions.session_dir(project, "codex", "research-intake")
    assert not list(directory.glob("*.execution-claim"))
    assert cli.main(args + ["--signals", '{"task_type":"research"}']) == 1
    complete_prepared_spec(project, task)
    capsys.readouterr()
    assert cli.main(args) == 1
    result = json.loads(capsys.readouterr().out)
    saved = sessions.load(project, "codex", "research-intake")
    signals = {"task_type": "RESEARCH", "size": "small", "risk": "low"}
    assert saved["execution"]["signals"] == signals
    command = saved["execution"]["command"]
    assert json.loads(command[command.index("--signals", 5) + 1]) == signals
    plan = yaml.safe_load((project / f"features/session-{task['request_id']}/run-plan.yaml").read_text())
    assert plan["base_workflow"] == "RESEARCH" and "evidence" in plan["gates"]
    assert result["host_actions"]["after_plan"]["research_outputs"]
    assert saved["request_id"] == task["request_id"] and saved.get("input_events") == task.get("input_events")
    assert len(list(directory.glob("*.execution-claim"))) == 1


@pytest.mark.parametrize("runtime", sessions.RUNTIMES)
def test_hook_replay_keeps_preparation_signals_and_existing_claim(project, monkeypatch, runtime):
    from ai_ops_kit.cli import project_session as cli
    payload = {"cwd": str(project), "session_id": "replayed", "hook_event_name": "UserPromptSubmit",
               "turn_id": "reliable-event-1", "prompt": "Проверь исследование"}
    hook(runtime, payload)
    task = sessions.load(project, runtime, "replayed")
    monkeypatch.chdir(project)
    args = ["run", "--runtime", runtime, "--session", "replayed"]
    assert cli.main(args + ["--signals", '{"task_type":"research","size":"small","risk":"low"}']) == 1
    prepared = sessions.load(project, runtime, "replayed")
    hook(runtime, payload)
    assert sessions.load(project, runtime, "replayed") == prepared
    claim = sessions.session_dir(project, runtime, "replayed") / (task["request_id"] + ".execution-claim")
    claim.write_text("unknown execution outcome", encoding="utf-8")
    hook(runtime, payload)
    assert sessions.load(project, runtime, "replayed") == prepared
    assert cli.main(args) == 2
    assert claim.read_text(encoding="utf-8") == "unknown execution outcome"
    assert len(list(claim.parent.glob("*.json"))) == 2
