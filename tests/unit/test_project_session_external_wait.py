"""Реальный dynamic security gate: внешнее ожидание не является обычным self-repair."""
import json
from pathlib import Path
import pytest
import yaml

from test_project_session_completion import project as _project_fixture, start
from ai_ops_kit.cli import project_session as cli, project_session_completion as completion
from ai_ops_kit.lifecycle import project_session as sessions


@pytest.fixture
def project(tmp_path, monkeypatch):
    return _project_fixture.__wrapped__(tmp_path, monkeypatch)


def bytes_in(directory):
    return {str(p.relative_to(directory)):p.read_bytes() for p in directory.rglob('*')
            if p.is_file() and not p.name.endswith('.lock')}


def dynamic_security(project, monkeypatch):
    cfg = project / '.ai-ops.yaml'
    config = yaml.safe_load(cfg.read_text()); config.setdefault('standard', {})['native_stop_continuation'] = {'max_continuations':1}
    cfg.write_text(yaml.safe_dump(config))
    task,args = start(project, monkeypatch, 'codex')
    plan = yaml.safe_load((project / ('features/session-'+task['request_id']+'/run-plan.yaml')).read_text())
    assert 'security' not in plan['gates']
    log = project / ('features/session-'+task['request_id']+'/execution.log')
    log.write_text('local synthetic execution completed; no user data\n')
    sessions.git(project, 'add', str(log.relative_to(project)))
    sessions.git(project, 'commit', '-qm', 'test: actual dynamic log domain')
    assert cli.main(['finalize',*args]) == 1
    saved = sessions.load(project,'codex','complete')
    report = json.loads((project / saved['verification']['report']).read_text())
    security = next(g for g in report['pipeline']['gates']['gate_results'] if g['gate']=='security')
    assert security['status']=='fail' and security['awaiting_human']
    assert any('logging_monitoring' in b for b in security['blockers'])
    assert (project/'.ai/runtime/check-ran').read_text()=='real check'
    return saved,args,security


def test_actual_dynamic_gate_becomes_external_wait_without_generic_review_or_state_change(project,monkeypatch):
    saved,args,security = dynamic_security(project,monkeypatch)
    directory = sessions.session_dir(project,'codex','complete');before = bytes_in(directory)
    monkeypatch.setattr(completion,'review_jobs',lambda *a,**k:pytest.fail('generic reviewer for external security'))
    action = completion.response(project,saved)['host_actions']
    assert action['status']=='awaiting_external_evidence'
    assert action['next_action']=='continue_product_work' and action['gates']==[security]
    assert action['development']['status']=='continue'
    assert action['development']['accepted'] is False and action['development']['ready'] is False
    assert not action['jobs'] and not action['required_before_final_answer'] and not action['retry_without_new_evidence']
    assert not sessions.verify(project,'codex','complete')['accepted']
    reply = cli.hook('codex',{'cwd':str(project),'session_id':'complete','turn_id':'turn-one',
                              'hook_event_name':'Stop','stop_hook_active':False})
    assert reply['continue'] is False and 'decision' not in reply
    assert 'native_continuation' not in sessions.load(project,'codex','complete')
    assert bytes_in(directory)==before
    assert len(list(directory.glob('*.execution-claim')))==1


def test_external_wait_cannot_survive_a_changed_result_scope(project,monkeypatch):
    saved,args,security = dynamic_security(project,monkeypatch)
    (project/'new-result.md').write_text('legitimate new result revision\n')
    sessions.git(project,'add','new-result.md');sessions.git(project,'commit','-qm','test: changed result scope')
    before = bytes_in(sessions.session_dir(project,'codex','complete'))
    assert completion.response(project,saved)['host_actions']['status']=='refresh_review'
    assert bytes_in(sessions.session_dir(project,'codex','complete'))==before
    assert not sessions.verify(project,'codex','complete')['accepted']


def test_external_wait_does_not_bypass_verification_report_hash(project,monkeypatch):
    saved,args,security = dynamic_security(project,monkeypatch)
    report = project / saved['verification']['report'];report.write_bytes(report.read_bytes()+b' ')
    before = bytes_in(sessions.session_dir(project,'codex','complete'))
    with pytest.raises(ValueError,match='отчёт передачи агентам изменён'):
        completion.response(project,saved)
    assert bytes_in(sessions.session_dir(project,'codex','complete'))==before


def test_normal_failed_check_still_requests_local_repair(project,monkeypatch):
    task,args = start(project,monkeypatch,'codex')
    (project/'result.py').write_text('VALUE = 8\n')
    sessions.git(project,'add','result.py');sessions.git(project,'commit','-qm','test: real failed check')
    assert cli.main(['finalize',*args])==1
    saved = sessions.load(project,'codex','complete')
    before = bytes_in(sessions.session_dir(project,'codex','complete'))
    action = completion.response(project,saved)['host_actions']
    assert action['status']=='resolve_checks' and action['next_action']=='finalize'
    assert action['required_before_final_answer'] and not action['jobs']
    assert bytes_in(sessions.session_dir(project,'codex','complete'))==before
    assert not sessions.verify(project,'codex','complete')['accepted']
