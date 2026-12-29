"""Public snapshot behaviour when an Actions host exhausts the anonymous GitHub quota."""
import json
import subprocess

import pytest

from dashboard import build_data


@pytest.fixture
def public_actions_limit(tmp_path, monkeypatch):
    import urllib.error
    import urllib.request

    event = tmp_path / "event.json"
    event.write_text('{"repository":{"full_name":"owner/child","private":false}}')
    for key, value in {"GITHUB_ACTIONS": "true", "GH_TOKEN": "fixture-only",
                       "GITHUB_REPOSITORY": "owner/child", "GITHUB_EVENT_PATH": str(event)}.items():
        monkeypatch.setenv(key, value)
    headers = {"X-RateLimit-Remaining": "0"}

    def limited(request, timeout):
        assert not request.get_header("Authorization")
        raise urllib.error.HTTPError(request.full_url, 403, "rate limit exceeded", headers, None)

    monkeypatch.setattr(urllib.request, "urlopen", limited)
    return event, headers


def test_public_actions_limit_reuses_exact_page(public_actions_limit, monkeypatch):
    calls = []

    def read(args, **kwargs):
        calls.append(args)
        assert kwargs == {"capture_output": True, "timeout": 10, "check": True}
        return subprocess.CompletedProcess(args, 0, json.dumps({"total_count": 2, "jobs": [{"id": len(calls)}]}))

    monkeypatch.setattr(subprocess, "run", read)
    path = "repos/owner/child/actions/runs/123/attempts/1/jobs"
    assert build_data.public_github(path, "jobs") == [{"id": 1}, {"id": 2}]
    assert calls == [["gh", "api", "--hostname", "github.com", path + f"?per_page=100&page={i}"] for i in (1, 2)]


@pytest.mark.parametrize("case", ["local", "private", "other", "issues", "permission", "missing"])
def test_public_actions_limit_scope(public_actions_limit, monkeypatch, case):
    import urllib.error

    event, headers = public_actions_limit
    path = "repos/owner/child"
    if case == "local":
        monkeypatch.delenv("GITHUB_ACTIONS")
    elif case == "private":
        event.write_text('{"repository":{"full_name":"owner/child","private":true}}')
    elif case == "other":
        path += "-other/actions/runs"
    elif case == "issues":
        path += "/issues?state=open"
    elif case == "permission":
        headers.clear()
    else:
        event.unlink()
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected gh call"))
    with pytest.raises(urllib.error.HTTPError):
        build_data.public_github(path)


def test_public_actions_limit_failure_stays_unknown(public_actions_limit, monkeypatch):
    def unavailable(args, **kwargs):
        raise subprocess.CalledProcessError(1, args, stderr="sensitive diagnostic")

    monkeypatch.setattr(subprocess, "run", unavailable)
    profile = {"github": {"checks": ["ci.yml"], "deployment": {"workflow": "pages.yml", "job": "publish"}}}
    data = build_data.source_evidence({"owner": "owner", "name": "child"}, profile)
    assert data["tech"]["state"] == data["deploy"]["state"] == "unknown"
    assert "sensitive" not in json.dumps(data) and "fixture-only" not in json.dumps(data)
