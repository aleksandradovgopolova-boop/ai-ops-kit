"""Known CI/Pages evidence cannot disappear or turn into a fabricated success."""
import copy
import json
import subprocess
from pathlib import Path

import pytest

from dashboard import build_data as mod

SHA = 'a' * 40
OTHER = 'b' * 40
PROFILE = {'github': {'public_api': True, 'checks': ['dashboard-check.yml', 'quality.yml'], 'deployment': {'workflow': 'pages.yml', 'job': 'publish'}}}


def run(number, path, **overrides):
    return {'id': number, 'run_attempt': 1, 'path': '.github/workflows/' + path,
            'repository': {'full_name': 'owner/child'}, 'head_branch': 'main', 'head_sha': SHA,
            'event': 'push', 'status': 'completed', 'conclusion': 'success',
            'html_url': f'https://github.com/owner/child/actions/runs/{number}', **overrides}


@pytest.fixture
def api_data():
    return {'checks': [run(1, 'dashboard-check.yml'), run(2, 'quality.yml')],
            'publications': [run(3, 'pages.yml', event='workflow_dispatch')],
            'jobs': [{'name': 'publish', 'run_id': 3, 'run_attempt': 1, 'head_sha': SHA, 'status': 'completed', 'conclusion': 'success'}],
            'quality_jobs': {i:[{'name':'check','run_id':i,'run_attempt':1,'head_sha':SHA,'status':'completed','conclusion':'success'}] for i in (1,2)},
            'issues': [{'number': 10, 'title': 'Known task', 'updated_at': '2026-12-10T10:00:00Z'},
                       {'number': 11, 'title': 'Pull request', 'updated_at': '2026-12-10T10:00:00Z', 'pull_request': {}}]}


def reader(data):
    def api(path, collection=None):
        assert path.startswith('repos/owner/child')
        if path == 'repos/owner/child':
            return {'private': False, 'full_name': 'owner/child', 'default_branch': 'main'}
        if '/git/ref/' in path:
            return {'object': {'sha': SHA}}
        if '/actions/runs?' in path:
            return data['checks']
        if '/actions/workflows/' in path:
            assert 'pages.yml' in path
            return data['publications']
        if '/jobs' in path:
            assert '/attempts/1/' in path
            number = int(path.split('/actions/runs/')[1].split('/')[0])
            return data['quality_jobs'][number] if number in data['quality_jobs'] else data['jobs']
        if '/issues?' in path:
            return data['issues']
        raise AssertionError(path)
    return api


def evidence(data):
    return mod.source_evidence({'owner': 'owner', 'name': 'child'}, PROFILE, reader(data))


def test_exact_main_checks_and_pages_job_are_confirmed_without_github_release(api_data):
    result = evidence(api_data)
    assert result['tech']['state'] == 'green'
    assert (result['tech']['head'], result['tech']['passed'], result['tech']['total']) == (SHA, 2, 2)
    assert result['deploy']['state'] == 'green'
    assert result['deploy']['sha'] == SHA
    assert result['deploy']['url'].endswith('/actions/runs/3')
    assert result['release'] is None


@pytest.mark.parametrize('change', ['missing', 'old_sha', 'other_repo', 'wrong_branch', 'cancelled', 'skipped', 'pending', 'failure'])
def test_non_success_or_wrong_revision_is_never_green(api_data, change):
    first = api_data['checks'][0]
    if change == 'missing':
        api_data['checks'].pop(0)
    elif change == 'old_sha':
        first['head_sha'] = OTHER
    elif change == 'other_repo':
        first['repository'] = {'full_name': 'other/repo'}
    elif change == 'wrong_branch':
        first['head_branch'] = 'feature'
    elif change == 'pending':
        first.update(status='in_progress', conclusion=None)
    else:
        first['conclusion'] = change
    assert evidence(api_data)['tech']['state'] != 'green'


def test_later_failed_attempt_overrides_previous_success(api_data):
    api_data['checks'].append(run(1, 'dashboard-check.yml', run_attempt=2, conclusion='failure'))
    assert evidence(api_data)['tech']['state'] == 'red'


@pytest.mark.parametrize('change', ['missing', 'skipped', 'old_sha', 'old_attempt', 'duplicate'])
def test_pages_run_success_without_exact_successful_publish_job_is_not_green(api_data, change):
    job = api_data['jobs'][0]
    if change == 'missing':
        api_data['jobs'].clear()
    elif change == 'duplicate':
        api_data['jobs'] *= 2
    elif change == 'old_sha':
        job['head_sha'] = OTHER
    elif change == 'old_attempt':
        job['run_attempt'] = 2
    else:
        job['conclusion'] = change
    assert evidence(api_data)['deploy']['state'] != 'green'


def test_predeploy_pending_then_completed_is_observed_without_second_publication(api_data):
    api_data['publications'][0].update(status='in_progress', conclusion=None)
    before = copy.deepcopy(api_data)
    assert evidence(api_data)['deploy']['pending']
    assert api_data == before, 'The reader must not perform or mutate a publication'
    api_data['publications'][0].update(status='completed', conclusion='success')
    assert evidence(api_data)['deploy']['state'] == 'green'
    assert len(api_data['publications']) == 1, 'Same run, no second deploy'


def test_open_child_issues_are_read_and_pull_requests_excluded(api_data):
    assert [i['id'] for i in evidence(api_data)['issues']] == [10]


def test_api_unavailable_is_an_explicit_source_error():
    def denied(*_):
        raise OSError('HTTP 403')
    result = mod.source_evidence({'owner': 'owner', 'name': 'child'}, PROFILE, denied)
    assert result['tech']['state'] == result['deploy']['state'] == 'unknown'
    assert '403' in result['tech']['detail']


def test_private_repository_is_not_read_with_public_browser_adapter():
    calls = []
    def private(path, collection=None):
        calls.append(path)
        return {'private': True, 'full_name': 'owner/child'}
    result = mod.source_evidence({'owner': 'owner', 'name': 'child'}, PROFILE, private)
    assert result['tech']['state'] == 'unknown'
    assert calls == ['repos/owner/child']


def write_profile(root, profile):
    (root / '.ai/project/product-console').mkdir(parents=True, exist_ok=True)
    (root / '.github/workflows').mkdir(parents=True, exist_ok=True)
    (root / '.github/workflows/pages.yml').write_text('name: Pages\n')
    (root / '.ai/project/product-console/sources.json').write_text(json.dumps(profile))


def test_version_and_known_metric_names_are_read_from_declared_sources(tmp_path):
    profile = {**PROFILE, 'version': {'path': 'kit-release.json', 'key': 'version', 'channel_key': 'channel'},
               'metrics': {'path': 'metrics.md', 'id_column': 'ID', 'name_column': 'Метрика'}}
    write_profile(tmp_path, profile)
    (tmp_path / 'kit-release.json').write_text('{"version":"0.1.0-rc.13","channel":"candidate"}')
    (tmp_path / 'metrics.md').write_text('| ID | Метрика |\n|---|---|\n| time | Время сборки |\n| count | Количество дашбордов |\n')
    result = mod.child_sources(tmp_path)
    assert result['version_value'] == '0.1.0-rc.13'
    assert result['channel_value'] == 'candidate'
    assert [m['name'] for m in result['metric_definitions']] == ['Время сборки', 'Количество дашбордов']
    assert all(m['value'] is None and m['state'] == 'unmeasured' for m in result['metric_definitions'])


def test_source_symlink_outside_project_is_rejected(tmp_path):
    root = tmp_path / 'child'
    root.mkdir()
    outside = tmp_path / 'external.json'
    outside.write_text('{"version":"private"}')
    (root / 'version.json').symlink_to(outside)
    write_profile(root, {'version': {'path': 'version.json', 'key': 'version'}})
    with pytest.raises(ValueError, match='пределы'):
        mod.child_sources(root)


def test_invalid_profile_does_not_silently_generate_empty_fields(tmp_path):
    write_profile(tmp_path, {'github': {'public_api': True, 'deployment': {'workflow': 'pages.yml', 'job': 'publish'}, 'checks': []}})
    with pytest.raises(ValueError):
        mod.child_sources(tmp_path)


def test_catalog_is_inventory_not_invented_production(tmp_path):
    profile = {'catalog': {'path':'manifest.json','items_key':'parts','name_key':'title','description_key':'purpose','status_key':'status','group_key':'group','title':'Каталог кита'}}
    write_profile(tmp_path, profile)
    (tmp_path/'manifest.json').write_text(json.dumps({'parts':[{'title':'Таблица','purpose':'Строки и сортировка','status':'стабильный','group':'Данные'}]}))
    result = mod.child_sources(tmp_path)['catalog_modal']
    assert result['path'] == 'manifest.json'
    assert result['sections'][0]['list'][0]['name'] == 'Таблица'
    assert 'стабильный' in result['sections'][0]['list'][0]['desc']
    assert 'не подтверждает применение' in result['lead']
    assert 'в проде' not in json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("change", ["missing", "skipped", "cancelled", "old_sha", "old_attempt", "old_run"])
def test_workflow_success_does_not_hide_unverified_quality_job(api_data, change):
    job = api_data["quality_jobs"][1][0]
    if change == "missing":
        api_data["quality_jobs"][1].clear()
    elif change == "old_sha":
        job["head_sha"] = OTHER
    elif change == "old_attempt":
        job["run_attempt"] = 2
    elif change == "old_run":
        job["run_id"] = 99
    else:
        job["conclusion"] = change
    assert evidence(api_data)["tech"]["state"] != "green"


def test_issue_api_failure_is_not_fresh_empty_list(api_data):
    original = reader(api_data)
    def unavailable(path, collection=None):
        if "/issues?" in path:
            raise OSError("HTTP 429")
        return original(path, collection)
    result = mod.source_evidence({"owner":"owner", "name":"child"}, PROFILE, unavailable)
    assert result["tech"]["state"] == result["deploy"]["state"] == "green"
    assert result["issues"] is None
    assert "429" in result["issues_error"]


@pytest.mark.parametrize('change', ['success', 'skipped_job', 'cancelled_job', 'old_job_sha', 'missing_job', 'pending_deploy', 'other_repo', 'failed_attempt'])
def test_python_and_browser_agree_on_evidence_semantics(api_data, change):
    import shutil
    node = shutil.which('node')
    if not node:
        pytest.skip('Node required for JavaScript reader parity')
    if change == 'skipped_job':
        api_data['quality_jobs'][1][0]['conclusion'] = 'skipped'
    elif change == 'cancelled_job':
        api_data['quality_jobs'][1][0]['conclusion'] = 'cancelled'
    elif change == 'old_job_sha':
        api_data['quality_jobs'][1][0]['head_sha'] = OTHER
    elif change == 'missing_job':
        api_data['quality_jobs'][1] = []
    elif change == 'pending_deploy':
        api_data['publications'][0].update(status='in_progress', conclusion=None)
    elif change == 'other_repo':
        api_data['checks'][0]['repository'] = {'full_name':'other/repo'}
    elif change == 'failed_attempt':
        api_data['checks'].append(run(1, 'dashboard-check.yml', run_attempt=2, conclusion='failure'))
    html = Path(mod.__file__).with_name('index.html').read_text()
    code = html.split('/* PUBLIC-SOURCES:BEGIN */',1)[1].split('/* PUBLIC-SOURCES:END */',1)[0]
    script = code + '\nconst data=' + json.dumps(api_data) + ';const profile=' + json.dumps(PROFILE['github']) + r''';
    async function api(path,collection){
      if(path==='repos/owner/child')return {private:false,full_name:'owner/child',default_branch:'main'};
      if(path.includes('/git/ref/'))return {object:{sha:'a'.repeat(40)}};
      if(path.includes('/actions/runs?'))return data.checks;
      if(path.includes('/actions/workflows/'))return data.publications;
      if(path.includes('/jobs')){const n=Number(path.match(/actions\/runs\/(\d+)/)[1]);return data.quality_jobs[n]||data.jobs;}
      if(path.includes('/issues?'))return data.issues;
      throw Error(path);
    }
    sourceEvidence({owner:'owner',name:'child'},profile,api).then(x=>process.stdout.write(JSON.stringify(x))).catch(e=>{console.error(e);process.exit(1)});
    '''
    browser = json.loads(subprocess.check_output([node,'-e',script],text=True))
    python = evidence(api_data)
    assert browser['tech']['state'] == python['tech']['state']
    assert browser['tech']['passed'] == python['tech']['passed']
    assert browser['deploy']['state'] == python['deploy']['state']
    assert browser['deploy']['sha'] == python['deploy']['sha']


@pytest.mark.parametrize('incomplete', [False, True])
def test_public_transport_reads_every_page_or_reports_incomplete(monkeypatch, incomplete):
    import io
    import urllib.request
    calls=[]
    pages=[{'total_count':2,'workflow_runs':[{'id':1}]}, {'total_count':2,'workflow_runs':[] if incomplete else [{'id':2}]}]
    def fetch(request,timeout):
        calls.append(request)
        return io.BytesIO(json.dumps(pages[len(calls)-1]).encode())
    monkeypatch.setattr(urllib.request,'urlopen',fetch)
    if incomplete:
        with pytest.raises(ValueError,match='неполна'):
            mod.public_github('repos/owner/child/actions/runs','workflow_runs')
    else:
        assert [r['id'] for r in mod.public_github('repos/owner/child/actions/runs','workflow_runs')]==[1,2]
    assert len(calls)==2
    assert all(request.get_header('Authorization') is None for request in calls)


def test_public_transport_rejects_boolean_count(monkeypatch):
    import io
    import urllib.request
    monkeypatch.setattr(urllib.request,'urlopen',lambda *_args,**_kwargs:io.BytesIO(b'{"total_count":true,"workflow_runs":[{}]}'))
    with pytest.raises(ValueError,match='число'):
        mod.public_github('repos/owner/child/actions/runs','workflow_runs')
