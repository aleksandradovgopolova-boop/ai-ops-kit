"""Native producer diagnostics are passive; synthetic receipts do not qualify a host."""
from copy import deepcopy
import json

import pytest

from ai_ops_kit.cli import project_session_resume as resume
from ai_ops_kit.shared import ai_route


def handoff():
    return {'scope': {'writer_session': 'codex:fixture'}, 'jobs': [],
            'model_jobs': [{'gate': 'ai_red_team', 'request_sha256': 'a'*64, 'verdict': 'model.json'}],
            'human_jobs': [{'gate': 'ai_red_team', 'verdict': 'human.json'}]}


def missing(_scope):
    raise FileNotFoundError('synthetic missing system receipt')


def test_actual_registry_reports_unavailable_publisher_without_changing_inputs(tmp_path, monkeypatch):
    action, reads = handoff(), []
    before = deepcopy(action)
    original = ai_route.load
    def traced(name):
        reads.append(name)
        return original(name)
    monkeypatch.setattr(ai_route, 'load', traced)
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', missing)
    result = resume.specialist_route(tmp_path, action)
    assert reads == ['runtimes.yaml'] and action == before
    assert result['next_action'] == 'continue_product_work' and not result['jobs']
    job, = result['model_jobs']
    assert job['receipt_status'] == 'missing' and job['producer']['status'] == 'unsupported'
    assert job['producer']['native_dispatch'] is False and not job['verdict_present']
    blocker, = result['integration_blockers']
    assert blocker['owner'] == 'kit-host-integration'
    assert blocker['code'] == 'native_model_receipt_producer_unsupported'
    assert blocker['blocks_development'] is False and blocker['blocks_acceptance'] is True
    assert result['development']['status'] == 'continue'
    assert result['development']['accepted'] is False and result['development']['ready'] is False
    assert result['development']['authorization'] == 'existing'
    assert blocker['next_actions'] == ['qualify_host_receipt_producer', 'provide_qualified_human_review']
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize('declaration', [None, [], {}, {'status': 'verified', 'value': True},
    {'status': 'unsupported', 'value': 'false'}])
def test_unqualified_registry_cannot_enable_native_dispatch(tmp_path, monkeypatch, declaration):
    monkeypatch.setattr(ai_route, 'load', lambda _: {'runtimes': {'codex': {'capabilities': {
        'observed_model_review_producer': declaration}}}})
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', missing)
    result = resume.specialist_route(tmp_path, handoff())
    assert result['model_jobs'][0]['producer']['status'] == 'unknown'
    assert result['model_jobs'][0]['producer']['native_dispatch'] is False
    assert result['integration_blockers'][0]['code'].endswith('_unknown')
    assert result['next_action'] == 'continue_product_work'


def test_unreadable_registry_is_unknown_not_an_available_producer(tmp_path, monkeypatch):
    def fail(_):
        raise OSError('synthetic unreadable registry')
    monkeypatch.setattr(ai_route, 'load', fail)
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', missing)
    result = resume.specialist_route(tmp_path, handoff())
    assert result['model_jobs'][0]['producer']['status'] == 'unknown'
    assert result['integration_blockers']
    assert result['model_jobs'][0]['producer']['diagnostic_error'] == 'OSError'


def test_existing_external_receipt_still_reaches_inspection(tmp_path, monkeypatch):
    (tmp_path/'model.json').write_text('{}', encoding='utf-8')
    before = (tmp_path/'model.json').read_bytes()
    calls = []
    def existing(scope):
        calls.append(scope)
        return {}, 'b'*64  # transport seam only; full receipt checks have separate regressions
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', existing)
    monkeypatch.setattr(resume, 'pending_identity', lambda *a: {'model': ['new-independent-input']})
    result = resume.specialist_route(tmp_path, handoff())
    assert calls and result['model_jobs'][0]['receipt_status'] == 'available'
    assert result['model_jobs'][0]['status'] == 'inspect_evidence'
    assert result['next_action'] == 'inspect_specialist_evidence'
    assert result['integration_blockers'] == [] and (tmp_path/'model.json').read_bytes() == before


def test_unusable_receipt_remains_rejected_and_is_not_missing(tmp_path, monkeypatch):
    def forged(_):
        raise ValueError('synthetic failed host ownership/identity checks')
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', forged)
    result = resume.specialist_route(tmp_path, handoff())
    assert result['model_jobs'][0]['receipt_status'] == 'unusable'
    assert result['model_jobs'][0]['status'] == 'awaiting_external_evidence'
    assert result['next_action'] == 'continue_product_work'
    assert result['development']['acceptance_status'] == 'pending'
    assert result['integration_blockers'] == []
    assert not list(tmp_path.iterdir())


def test_no_model_jobs_adds_no_registry_io_or_blocker(tmp_path, monkeypatch):
    def unexpected(*_):
        raise AssertionError('ordinary review must not probe producer or host receipt')
    monkeypatch.setattr(ai_route, 'load', unexpected)
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', unexpected)
    action = handoff()
    action['model_jobs'] = []
    action['jobs'] = [{'id': 'ordinary-review'}]
    result = resume.specialist_route(tmp_path, action)
    assert result['jobs'] == action['jobs'] and result['next_action'] == 'dispatch_review_jobs'
    assert result['integration_blockers'] == []


def test_real_native_wait_preserves_task_and_does_not_spend_a_continuation(tmp_path, monkeypatch, capsys):
    from ai_ops_kit.cli import project_session_completion as completion
    from ai_ops_kit.lifecycle import project_session as sessions
    from test_native_stop_continuation import project, stop
    from test_project_session_completion import start, reviewer_receipts
    root = project.__wrapped__(tmp_path, monkeypatch)
    reads = []
    def no_receipt(scope):
        reads.append(scope)
        raise FileNotFoundError('no qualified external producer fixture')
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', no_receipt)
    task, _ = start(root, monkeypatch, 'codex', 'research', ai_component=True)
    completion.finalize(root, 'codex', 'complete', {})
    _, digests = reviewer_receipts(root, task, 'codex', skip={'ai_red_team'})
    waiting = completion.finalize(root, 'codex', 'complete', digests)
    folder = sessions.session_dir(root, 'codex', 'complete')
    before = {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    action = completion.response(root, waiting)['host_actions']
    assert reads and action['integration_blockers'][0]['owner'] == 'kit-host-integration'
    assert not action['jobs'] and action['model_jobs'][0]['producer']['native_dispatch'] is False
    assert action['next_action'] == 'continue_product_work'
    assert action['development']['status'] == 'continue'
    assert action['development']['retry_without_new_evidence'] is False
    assert before == {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    assert stop(root)['continue'] is False
    saved = sessions.load(root, 'codex', 'complete')
    assert saved['request_id'] == task['request_id'] and saved['binding'] == task['binding']
    assert saved['status'] != 'accepted' and 'native_continuation' not in saved
    from ai_ops_kit.cli import project_session as cli
    checkpoint_job = action['progress_checkpoint']
    assert checkpoint_job['accepted'] is False and checkpoint_job['ready'] is False
    task_path = folder / (task['request_id'] + '.json')
    prior = task_path.read_bytes()
    capsys.readouterr()
    assert cli.main(checkpoint_job['argv'][3:]) == 1
    snapshot = json.loads(capsys.readouterr().out)
    assert snapshot['progress_recorded'] and snapshot['verification_status'] == 'pending'
    assert snapshot['accepted'] is False and snapshot['ready'] is False
    assert task_path.read_bytes() == prior and sessions.load(root, 'codex', 'complete')['binding'] == saved['binding']


@pytest.mark.parametrize('damage', ['module', 'runtime', 'session', 'executable', 'pythonpath'])
def test_checkpoint_discovery_never_returns_a_foreign_command(tmp_path, monkeypatch, damage):
    import sys
    action = handoff()
    args = [sys.executable, '-m', 'ai_ops_kit.cli.project_session', 'finalize', '--runtime', 'codex', '--session', 'fixture']
    action['resume'] = {'argv': args, 'pythonpath': 'verified-runtime'}
    if damage == 'pythonpath': action['resume']['pythonpath'] = None
    else: args[{'executable': 0, 'module': 2, 'runtime': 5, 'session': 7}[damage]] = 'foreign'
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', missing)
    assert 'progress_checkpoint' not in resume.specialist_route(tmp_path, action)


@pytest.mark.parametrize('raw,error', [(b'\xffinvalid-utf8', 'UnicodeDecodeError'),
    (('x: ' + '[' * 1500 + '0' + ']' * 1500).encode(), 'RecursionError')])
def test_invalid_registry_does_not_hide_existing_external_receipt(tmp_path, monkeypatch, raw, error):
    registry = tmp_path / 'registry'
    registry.mkdir()
    (registry / 'runtimes.yaml').write_bytes(raw)
    monkeypatch.setattr(ai_route, 'REG', registry)
    root = tmp_path / 'project'
    root.mkdir()
    (root / 'model.json').write_text('{}', encoding='utf-8')
    monkeypatch.setattr(resume.review_verdict, 'load_model_receipt', lambda _: ({}, 'b'*64))
    monkeypatch.setattr(resume, 'pending_identity', lambda *a: {'model': ['fresh-synthetic-input']})
    result = resume.specialist_route(root, handoff())
    assert result['model_jobs'][0]['producer']['status'] == 'unknown'
    assert result['model_jobs'][0]['producer']['diagnostic_error'] == error
    assert result['model_jobs'][0]['receipt_status'] == 'available'
    assert result['model_jobs'][0]['status'] == 'inspect_evidence'
    assert result['integration_blockers'] == []
