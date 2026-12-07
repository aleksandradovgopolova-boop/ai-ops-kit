"""Synthetic transport fixtures, not real humans, adversarial execution or live acceptance."""
import hashlib
import json
import subprocess
from pathlib import Path

import pytest
import yaml

from ai_ops_kit.checks import reviewer_result
from ai_ops_kit.cli import project_session_completion as completion
from ai_ops_kit.engine import pipeline_evidence, pipeline_helpers, reviewer_handoff
from ai_ops_kit.gates import gate_executor

pytestmark = pytest.mark.unit


@pytest.fixture
def packet(tmp_path):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(tmp_path), *args], text=True).strip()
    git('init', '-q')
    source = tmp_path/'result.py'
    source.write_text('VALUE = 0\n', encoding="utf-8")
    git('add', 'result.py')
    git('-c', 'user.name=fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'base')
    base = git('rev-parse', 'HEAD')
    source.write_text('VALUE = 7\n', encoding="utf-8")
    git('add', 'result.py')
    git('-c', 'user.name=fixture', '-c', 'user.email=fixture@example.invalid', 'commit', '-qm', 'result')
    head = git('rev-parse', 'HEAD')
    expected = {'workitem_id': 'session-' + 'a'*32, 'request_id': 'a'*32,
        'writer_session': 'codex:writer-fixture', 'base_revision': base, 'reviewed_revision': head,
        'source_sha256': '1'*64, 'inputs_sha256': '2'*64, 'artifacts_sha256': '3'*64}
    handoff = tmp_path/'.ai/runtime/fixture.reviews'
    report = tmp_path/'.ai/runtime/adversarial-fixture.json'
    report.parent.mkdir(parents=True)
    report.write_text('{"fixture_only": true, "not_live_acceptance": true}\n', encoding="utf-8")
    required = gate_executor.load_gates()['ai_red_team']['required_evidence']
    verdict = dict(expected, schema_version=1, kind='reviewer-result', gate='ai_red_team', status='pass',
        reviewer='independent-human-fixture', reviewer_kind='human', review_role='ai-red-teamer',
        review_root=str(tmp_path.resolve()),
        managed_sha256='4'*64, config_sha256='5'*64,
        checks=[{'id': key, 'status': 'pass', 'evidence': [{'file': 'result.py', 'lines': '1'}]}
                for key in required],
        attack_evidence=[{'kind': 'adversarial-execution', 'path': str(report.relative_to(tmp_path)),
                          'tested_revision': head, 'sha256': hashlib.sha256(report.read_bytes()).hexdigest()}])
    path = reviewer_handoff.verdict_path(handoff, 'ai_red_team')
    path.parent.mkdir(parents=True)
    def save():
        path.write_text(json.dumps(verdict), encoding="utf-8")
        return hashlib.sha256(path.read_bytes()).hexdigest()
    save()
    human_scope = dict(expected, review_root=str(tmp_path.resolve()), managed_sha256='4'*64, config_sha256='5'*64)
    return tmp_path, handoff, verdict, path, report, expected, human_scope, save


def consume(packet, trusted=True):
    root, handoff, verdict, path, _, expected, human_scope, _ = packet
    context = {'scope': human_scope, 'digests': {'ai_red_team': hashlib.sha256(path.read_bytes()).hexdigest()}} if trusted else None
    return pipeline_evidence._consume_handoff_verdicts(root, ['ai_red_team'], {}, {}, expected['reviewed_revision'],
        child_root=handoff, review_base=expected['base_revision'], human_review_context=context)


def test_specialized_human_result_is_consumed_without_generic_same_model_review(packet):
    _, _, verdict, path, report, _, _, _ = packet
    assert path.is_file() and report.is_file() and verdict['attack_evidence']
    assert 'ai_red_team' in pipeline_helpers.NO_SELF_REVIEW
    assert pipeline_helpers._reviewable_gates(['ai_red_team'], {}) == []
    evidence, reviews = consume(packet)
    assert evidence['ai_red_team']['status'] == 'pass'
    assert reviews[-1]['source'] == 'human-red-team-artifact'


def test_untrusted_file_is_not_consumed_just_because_it_exists(packet):
    evidence, _ = consume(packet, trusted=False)
    assert evidence.get('ai_red_team', {}).get('status') != 'pass'


@pytest.mark.parametrize('damage', ['agent', 'ordinary-review', 'writer', 'stale', 'foreign-root',
    'foreign-config', 'foreign-policy', 'missing-attack', 'changed-attack', 'missing-check'])
def test_specialized_ingestion_is_fail_closed(packet, damage):
    root, _, verdict, _, report, _, _, save = packet
    if damage == 'agent':verdict['reviewer_kind'] = 'agent'
    elif damage == 'ordinary-review':verdict['review_role'] = 'code-reviewer'
    elif damage == 'writer':verdict['reviewer'] = verdict['writer_session']
    elif damage == 'stale':verdict['reviewed_revision'] = '0'*40
    elif damage == 'foreign-root':verdict['review_root'] = str(root.parent/'foreign')
    elif damage == 'foreign-config':verdict['config_sha256'] = '6'*64
    elif damage == 'foreign-policy':verdict['managed_sha256'] = '7'*64
    elif damage == 'missing-attack':verdict['attack_evidence'] = []
    elif damage == 'changed-attack':report.write_text('changed', encoding="utf-8")
    elif damage == 'missing-check':verdict['checks'].pop()
    save()  # even an external digest does not repair wrong binding/shape/proof bytes
    evidence, _ = consume(packet)
    assert evidence.get('ai_red_team', {}).get('status') != 'pass'


def test_human_request_is_exposed_separately_from_native_agent_jobs(packet, monkeypatch):
    root, _, _, verdict_path, attack_path, expected, _, _ = packet
    task = {'runtime': 'codex', 'session_id': 'writer-fixture', 'request_id': 'a'*32,
            'binding': {'head': expected['base_revision']}, 'execution': {'signals': {}}}
    directory = root/'features'/expected['workitem_id'];directory.mkdir(parents=True)
    (directory/'run-plan.yaml').write_text(yaml.safe_dump({'gates': ['ai_red_team']}), encoding="utf-8")
    from ai_ops_kit.engine import acceptance_verify
    monkeypatch.setattr(acceptance_verify, 'criteria_from_spec', lambda *args: (None, [], None))
    monkeypatch.setattr(completion, 'scope', lambda *args, **kwargs: expected)
    current = {'head': expected['reviewed_revision'], 'root': str(root), 'managed_sha256': '4'*64, 'config_sha256': '5'*64}
    handoff, accepted, missing, pending = completion.review_inputs(root, task, current, {})
    assert not accepted and missing and len(pending) == 1 and pending[0].is_file()
    action = completion.review_jobs(root, task, expected, pending)
    assert action['jobs'] == [] and len(action['human_jobs']) == 1
    assert action['human_jobs'][0]['gate'] == 'ai_red_team'
    assert action['human_jobs'][0]['result_contract_fragment'] == '#/definitions/human_red_team'
    contract = json.loads(Path(action['human_jobs'][0]['result_contract']).read_text(encoding="utf-8"))
    assert 'human_red_team' in contract['definitions']
    assert 'reviewer_kind' not in contract['properties']
    assert action['status'] == 'awaiting_specialist_evidence'
    model_job, = action['model_jobs']
    assert model_job['dispatch'] == 'collect-existing-host-review'
    assert model_job['request_sha256'] == action['human_jobs'][0]['request_sha256']
    assert model_job['verdict'].endswith('/ai_red_team.model.reviewer.json')
    assert action['next_action'] == 'collect_existing_model_evidence_or_human_review'
    assert action['human_jobs'][0]['request_sha256'] == hashlib.sha256(pending[0].read_bytes()).hexdigest()
    payload = verdict_path.read_bytes()
    verdict_path = reviewer_handoff.verdict_path(handoff, 'ai_red_team')
    verdict_path.write_bytes(payload)
    before = verdict_path.read_bytes(), attack_path.read_bytes(), json.dumps(task, sort_keys=True)
    _, accepted, missing, pending = completion.review_inputs(root, task, current,
        {'ai_red_team': hashlib.sha256(before[0]).hexdigest()})
    assert not missing and not pending
    assert accepted['ai_red_team']['attack_artifacts'] == {
        str(attack_path.relative_to(root)): hashlib.sha256(before[1]).hexdigest()}
    alternative = verdict_path.with_name('ai_red_team.model.reviewer.json')
    alternative.write_text('{}', encoding="utf-8")  # поздний неподтверждённый кандидат не вытесняет человеческий digest
    _, accepted, missing, pending = completion.review_inputs(root, task, current,
        {'ai_red_team': hashlib.sha256(before[0]).hexdigest()}, pending_model_request=action['model_jobs'][0]['request_sha256'])
    assert not missing and not pending and 'model_receipt' not in accepted['ai_red_team']
    assert (verdict_path.read_bytes(), attack_path.read_bytes(), json.dumps(task, sort_keys=True)) == before


def test_malformed_specialized_checks_return_errors_instead_of_crashing():
    assert reviewer_result.check_human_red_team({'checks': None, 'status': 'pass'}, ['attack_scenarios_run'])


@pytest.fixture
def machine_packet(packet, monkeypatch, request):
    """Host I/O boundary substituted with sealed fixture bytes; no real model calls."""
    from ai_ops_kit.engine import acceptance_verify
    from ai_ops_kit.shared import review_verdict
    root, _, verdict, _, report, expected, _, _ = packet
    runtime = getattr(request, 'param', 'codex')
    expected = dict(expected, writer_session=runtime + ':writer-fixture')
    current = dict(root=str(root), head=expected['reviewed_revision'],
                   managed_sha256='4'*64, config_sha256='5'*64)
    task = {'runtime': runtime, 'session_id': 'writer-fixture', 'request_id': expected['request_id'],
            'binding': {'head': expected['base_revision']}, 'execution': {'signals': {}}}
    directory = root/'features'/expected['workitem_id']
    directory.mkdir(parents=True)
    (directory/'run-plan.yaml').write_text(yaml.safe_dump({'gates': ['ai_red_team']}), encoding="utf-8")
    monkeypatch.setattr(completion, 'scope', lambda *args, **kwargs: expected)
    monkeypatch.setattr(acceptance_verify, 'criteria_from_spec', lambda *args: (None, [], None))
    handoff, _, _, pending = completion.review_inputs(root, task, current, {})
    request = pending[0]
    machine_path = Path(json.loads(request.read_bytes())['model_alternative']['verdict_artifact'])
    scope = dict(completion.human_scope(root, current, expected), request_sha256=hashlib.sha256(request.read_bytes()).hexdigest())
    verdict.update(scope, reviewer_kind='model', reviewer='codex:review-fixture')
    machine_path.write_text(json.dumps(verdict), encoding="utf-8")
    receipt = {'schema_version': 1, 'kind': 'observed-model-review', 'gate': 'ai_red_team', 'scope':scope,
               'verdict_sha256':hashlib.sha256(machine_path.read_bytes()).hexdigest(),
               'execution_artifacts':{str(report.relative_to(root)):hashlib.sha256(report.read_bytes()).hexdigest()},
               'writer':{'execution':'completed','session':scope['writer_session'],'turn':'turn-W','canonical_model_id':'vendor/a'},
               'reviewer':{'execution':'completed','session':verdict['reviewer'],'turn':'turn-R','canonical_model_id':'vendor/b'}}
    def host_file(name):
        if name != review_verdict.model_receipt_name(scope):
            raise FileNotFoundError(name)
        return json.dumps(receipt).encode()
    monkeypatch.setattr(review_verdict, '_read_host_file', host_file)
    return root, handoff, machine_path, receipt, task, current


@pytest.mark.parametrize('machine_packet', ['codex', 'claude-code'], indirect=True)
@pytest.mark.parametrize('status', ['fail', 'warn'])
@pytest.mark.parametrize('pending', [False, True])
def test_valid_negative_human_verdict_reaches_gate_even_with_model_pass(machine_packet, status, pending, monkeypatch):
    root, handoff, machine, receipt, task, current = machine_packet
    _, model_reviews, missing, _ = completion.review_inputs(root, task, current, {})
    assert not missing and 'model_receipt' in model_reviews['ai_red_team']
    monkeypatch.setattr(completion.review_verdict, 'load_model_receipt',
                        lambda *a, **kw: pytest.fail("валидное человеческое решение уже выбрано"))
    human = reviewer_handoff.verdict_path(handoff, 'ai_red_team')
    verdict = dict(json.loads(machine.read_bytes()), reviewer_kind='human', reviewer='human-fixture',
                   status=status, blockers=['independent fixture finding'])
    if status == 'warn':
        del verdict['attack_evidence']
    human.write_text(json.dumps(verdict), encoding="utf-8")
    digests = {'ai_red_team': hashlib.sha256(human.read_bytes()).hexdigest()}
    old_request = receipt['scope']['request_sha256'] if pending else None
    _, reviews, missing, _ = completion.review_inputs(root, task, current, digests,
                                                       pending_model_request=old_request, observed={})
    assert not missing and reviews['ai_red_team']['path'] == str(human.relative_to(root))
    assert 'model_receipt' not in reviews['ai_red_team']
    scope = dict(receipt['scope'])
    del scope['request_sha256']
    evidence, entries = pipeline_evidence._consume_handoff_verdicts(root, ['ai_red_team'], {}, {}, current['head'],
        child_root=handoff, review_base=scope['base_revision'], human_review_context={'scope': scope, 'digests': digests})
    assert entries[-1]['source'] == 'human-red-team-artifact'
    assert evidence['ai_red_team']['status'] in ('fail', 'warn')
    assert 'independent fixture finding' in evidence['ai_red_team']['blockers']


@pytest.mark.parametrize('machine_packet', ['codex', 'claude-code'], indirect=True)
@pytest.mark.parametrize('pending', ['none', 'stale', 'current'])
@pytest.mark.parametrize('delivered_invalid', [False, True])
def test_unusable_human_can_fall_back_only_for_current_pending_codex_request(machine_packet, pending, delivered_invalid):
    root, handoff, machine, receipt, task, current = machine_packet
    human = reviewer_handoff.verdict_path(handoff, 'ai_red_team')
    assert not human.exists()
    raw = b'{"kind":"incomplete-local-observation"}'
    if delivered_invalid:
        human.write_bytes(raw)
    permit = {'none': None, 'stale': 'f' * 64, 'current': receipt['scope']['request_sha256']}[pending]
    _, reviews, missing, _ = completion.review_inputs(root, task, current, {'ai_red_team': hashlib.sha256(raw).hexdigest()},
                                                       pending_model_request=permit)
    if task['runtime'] == 'codex' and pending == 'current':
        assert not missing and reviews['ai_red_team']['path'] == str(machine.relative_to(root))
    else:
        assert missing and 'ai_red_team' not in reviews


@pytest.mark.parametrize('damage', ['missing-path', 'missing-sha256', 'wrong-path', 'wrong-sha256',
                                    'wrong-kind', 'wrong-revision', 'not-a-record', 'not-a-list',
                                    'null', 'too-many', 'decode-depth', 'unresolved-file'])
def test_invalid_supplied_evidence_in_negative_verdict_stays_pending_until_permitted_fallback(
        machine_packet, damage, monkeypatch):
    root, handoff, machine, receipt, task, current = machine_packet
    human = reviewer_handoff.verdict_path(handoff, 'ai_red_team')
    verdict = dict(json.loads(machine.read_bytes()), reviewer_kind='human', reviewer='human-fixture',
                   status='fail', blockers=['qualification finding'])
    proof = verdict['attack_evidence'][0]
    bad = {'missing-path': [{}], 'missing-sha256': [{k: v for k, v in proof.items() if k != 'sha256'}],
           'wrong-path': [dict(proof, path=[])], 'wrong-sha256': [dict(proof, sha256=123)],
           'wrong-kind': [dict(proof, kind=False)], 'wrong-revision': [dict(proof, tested_revision={})],
           'not-a-record': [None], 'not-a-list': {}, 'null': None, 'too-many': [proof] * 33}
    if damage in bad:
        verdict['attack_evidence'] = bad[damage]
    elif damage == 'unresolved-file':
        proof['path'] = '.ai/runtime/unresolved-qualification-file'
        original_resolve = Path.resolve
        def controlled_resolve(path, *args, **kwargs):
            if path == root / proof['path']:
                raise RuntimeError('unresolved path on Python 3.12')
            return original_resolve(path, *args, **kwargs)
        monkeypatch.setattr(Path, 'resolve', controlled_resolve)
    raw = json.dumps(verdict).encode()
    human.write_bytes(raw)
    if damage == 'decode-depth':
        original_loads = json.loads
        def controlled_decode(value, *args, **kwargs):
            if value == raw:
                raise RecursionError('decoder depth limit')
            return original_loads(value, *args, **kwargs)
        monkeypatch.setattr(json, 'loads', controlled_decode)
    digests = {'ai_red_team': hashlib.sha256(raw).hexdigest()}
    scope = {k: v for k, v in receipt['scope'].items() if k != 'request_sha256'}
    with pytest.raises(ValueError):
        pipeline_evidence._specialist_input(root, human, digests['ai_red_team'], scope)
    _, reviews, missing, requests = completion.review_inputs(root, task, current, digests)
    assert 'ai_red_team' not in reviews and missing and len(requests) == 1
    _, reviews, missing, requests = completion.review_inputs(root, task, current, digests,
        pending_model_request=receipt['scope']['request_sha256'])
    assert not missing and not requests and reviews['ai_red_team']['path'] == str(machine.relative_to(root))


def test_finalize_inputs_automatically_consume_host_review_with_no_supplied_digest(machine_packet):
    root, handoff, path, receipt, task, current = machine_packet
    _, reviews, missing, pending = completion.review_inputs(root, task, current, {})
    assert not missing and not pending
    record = reviews['ai_red_team']
    assert record['path'] == str(path.relative_to(root))
    assert record['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert record['attack_artifacts'] == receipt['execution_artifacts']
    assert record['model_receipt']['sha256'] == hashlib.sha256(json.dumps(receipt).encode()).hexdigest()
    assert not reviewer_handoff.verdict_path(handoff, 'ai_red_team').exists()
    context = {'scope': record['model_receipt']['scope'], 'host_sha256':record['model_receipt']['sha256'],
               'digests':{'ai_red_team':record['sha256']}}
    evidence, entries = pipeline_evidence._consume_handoff_verdicts(root, ['ai_red_team'], {}, {}, current['head'],
        child_root=handoff, review_base=task['binding']['head'], human_review_context=context)
    assert evidence['ai_red_team']['status'] == 'pass'
    assert entries[-1]['source'] == 'host-model-red-team-artifact'


@pytest.mark.parametrize('damage', ['same-model','same-session','unknown-model','missing-turn','uncompleted',
                                    'foreign-scope','wrong-reviewer','changed-verdict','changed-evidence',
                                    'unobserved-evidence','no-host'])
def test_finalize_inputs_reject_unverified_model_results(machine_packet, monkeypatch, damage):
    from ai_ops_kit.shared import review_verdict
    root, _, path, receipt, task, current = machine_packet
    if damage == 'same-model':
        receipt['reviewer']['canonical_model_id'] = receipt['writer']['canonical_model_id']
    elif damage == 'same-session':
        receipt['reviewer']['session'] = receipt['writer']['session']
    elif damage == 'unknown-model':
        receipt['reviewer']['canonical_model_id'] = 'unknown'
    elif damage == 'missing-turn':
        del receipt['writer']['turn']
    elif damage == 'uncompleted':
        receipt['reviewer']['execution'] = 'selected'
    elif damage == 'foreign-scope':
        receipt['scope'] = dict(receipt['scope'], source_sha256='9'*64)
    elif damage == 'wrong-reviewer':
        receipt['reviewer']['session'] = 'codex:unrelated'
    elif damage == 'changed-verdict':
        path.write_bytes(path.read_bytes()+b' ')
    elif damage == 'changed-evidence':
        (root/next(iter(receipt['execution_artifacts']))).write_text('changed', encoding="utf-8")
    elif damage == 'unobserved-evidence':
        receipt['execution_artifacts'] = {}
    else:
        def no_host(_):
            raise FileNotFoundError('no host record')
        monkeypatch.setattr(review_verdict, '_read_host_file', no_host)
    _, reviews, missing, requests = completion.review_inputs(root, task, current, {})
    assert not reviews and missing and len(requests) == 1


def test_host_record_is_revalidated_after_finalization(machine_packet):
    root, _, _, receipt, task, current = machine_packet
    _, reviews, _, _ = completion.review_inputs(root, task, current, {})
    from ai_ops_kit.shared import review_verdict
    red_team = reviews['ai_red_team']
    saved = {'model_review_receipt': red_team['model_receipt'],
             'files': {red_team['path']: red_team['sha256'], red_team['request_file']: receipt['scope']['request_sha256'],
                       **red_team['attack_artifacts']}}
    review_verdict.recheck_model_receipt(saved)
    receipt['reviewer']['turn'] = 'replacement'
    with pytest.raises(ValueError, match='изменилась'):
        review_verdict.recheck_model_receipt(saved)


def test_user_writable_directory_cannot_supply_host_attestation(tmp_path, monkeypatch):
    from ai_ops_kit.shared import review_verdict
    monkeypatch.setattr(review_verdict, 'MODEL_RECEIPT_STORE', tmp_path)
    name = '1'*64 + '.json'
    (tmp_path/name).write_text('{}', encoding="utf-8")
    with pytest.raises((ValueError, OSError)):
        review_verdict._read_host_file(name)


@pytest.mark.parametrize('damage', ['missing-attestation', 'wrong-result', 'wrong-request', 'missing-proof'])
def test_replay_keeps_the_host_attestation_bound_to_files(machine_packet, damage):
    from ai_ops_kit.shared import review_verdict
    root, _, _, host, task, current = machine_packet
    _, reviews, _, _ = completion.review_inputs(root, task, current, {})
    review = reviews['ai_red_team']
    files = {review['path']: review['sha256'], review['request_file']: host['scope']['request_sha256'],
             **review['attack_artifacts']}
    saved = {'model_review_receipt': review['model_receipt'], 'files': files}
    if damage == 'missing-attestation':
        del saved['model_review_receipt']
    elif damage == 'wrong-result':
        files[review['path']] = '7' * 64
    elif damage == 'wrong-request':
        files[review['request_file']] = '7' * 64
    else:
        del files[next(iter(review['attack_artifacts']))]
    with pytest.raises(ValueError):
        review_verdict.recheck_model_receipt(saved)


@pytest.mark.parametrize('damage', ['lost-reference', 'replaced-reference', 'removed-machine-files', 'changed-report'])
def test_execution_state_cannot_remove_or_replace_verified_machine_judgment(machine_packet, damage):
    from ai_ops_kit.shared import review_verdict
    root, _, _, host, task, current = machine_packet
    _, reviews, _, _ = completion.review_inputs(root, task, current, {})
    review = reviews['ai_red_team']
    report = {'kind':'current-session-verification','ready_for_pr':True,'attempt':'attempt-fixture',
              'scope':host['scope'],'binding':current,'request_id':task['request_id'],
              'files': {review['path']: review['sha256'], review['request_file']: host['scope']['request_sha256'],
                        **review['attack_artifacts']}, 'model_review_receipt': review['model_receipt'],
              'pipeline': {'reviews': [{'source': 'host-model-red-team-artifact'}]}}
    raw = json.dumps(report).encode()
    checksum = hashlib.sha256(raw).hexdigest()
    verification = {'report':'report.json','sha256':checksum,'attempt':'attempt-fixture','scope':host['scope']}
    execution = {'mode':'current-session', 'completion_binding':current, 'model_review_receipt':review['model_receipt'],
                 'files':{**report['files'],'report.json':checksum}}
    saved = {'request_id':task['request_id'],'execution':execution,'verification':verification}
    review_verdict.recheck_model_completion(saved, lambda _: raw)
    if damage == 'lost-reference':
        del execution['model_review_receipt']
    elif damage == 'replaced-reference':
        execution['model_review_receipt'] = dict(review['model_receipt'], sha256='7'*64)
    elif damage == 'removed-machine-files':
        del execution['files'][review['path']]
    else:
        raw = b'{}'
    with pytest.raises(ValueError):
        review_verdict.recheck_model_completion(saved, lambda _: raw)


def test_installed_team_session_instructions_expose_passive_model_path():
    text = (Path(__file__).resolve().parents[2]/'templates/runtime/team-session.md').read_text(encoding="utf-8")
    assert all(key in text for key in ('host_actions.model_jobs', 'awaiting_specialist_evidence',
                                       'collect-existing-host-review', 'human_jobs', 'NO_SELF_REVIEW'))
