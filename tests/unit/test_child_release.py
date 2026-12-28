"""#1548: дочка выпускает версию сама — после своих проверок, с описанием и «выпуск готов» до тега."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

import pytest
import yaml

from ai_ops_kit.devtools import child_release as cr
from ai_ops_kit.devtools import release_bump

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "templates/ci/ai-ops-release.yml"


def _child(tmp_path, release=None, **files):
    doc = {"parent": {"source": "x", "installed_version": "4.14.0"}}
    if release is not None:
        doc["release"] = release
    (tmp_path / ".ai-ops.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    for name, text in files.items():
        (tmp_path / name.replace("__", ".")).write_text(text, encoding="utf-8")
    return tmp_path


def test_release_is_off_until_owner_enables_it(tmp_path):
    root = _child(tmp_path, VERSION="1.2.0\n")
    assert cr.plan(root, tag_exists=False) == {
        "stage": "off", "needed": False, "reason": "включите release.enabled: true в .ai-ops.yaml"}


@pytest.mark.parametrize(("files", "version", "source"), [
    ({"VERSION": "1.2.0\n"}, "1.2.0", "VERSION"),
    ({"package__json": json.dumps({"version": "2.0.1"})}, "2.0.1", "package.json"),
    ({"pyproject__toml": '[project]\nname = "x"\nversion = "0.3.0"\n'}, "0.3.0", "pyproject.toml"),
    ({"Cargo__toml": '[package]\nname = "x"\nversion = "1.0.0-rc.1"\n'}, "1.0.0-rc.1", "Cargo.toml"),
])
def test_version_is_read_from_the_stack_manifest(tmp_path, files, version, source):
    root = _child(tmp_path, {"enabled": True}, **files)
    p = cr.plan(root, tag_exists=False)
    assert p["needed"] and p["version"] == version and p["tag"] == f"v{version}" and p["version_source"] == source
    assert not cr.plan(root, tag_exists=True)["needed"]


def test_no_version_refuses_with_reason(tmp_path):
    root = _child(tmp_path, {"enabled": True})
    p = cr.plan(root, tag_exists=False)
    assert p["stage"] == "refused" and "версия не найдена" in p["reason"]


@pytest.mark.parametrize("declared", ["./versions/VERSION", "versions//VERSION"])
def test_explicit_text_version_keeps_relative_path_spellings(tmp_path, declared):
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions" / "VERSION").write_text("v2.3.4\n", encoding="utf-8")
    assert cr.version_of(tmp_path, {"version_file": declared}) == ("2.3.4", declared)


def test_explicit_json_manifest_supplies_release_version(tmp_path):
    root = _child(tmp_path, {"enabled": True, "version_file": "dist/kit-release.json"},
                  VERSION="9.9.9\n")
    manifest = root / "dist" / "kit-release.json"
    manifest.parent.mkdir()
    manifest.write_text('{"schemaVersion": 1, "version": "0.1.0-rc.16", "files": {}}', encoding="utf-8")
    result = cr.plan(root, tag_exists=False)
    assert (result["stage"], result["version"], result["tag"], result["version_source"]) == (
        "checks", "0.1.0-rc.16", "v0.1.0-rc.16", "dist/kit-release.json")
    assert cr.plan(root, tag_exists=True)["stage"] == "idle"
    (root / "VERSION").unlink()
    assert cr.version_of(root)[0] is None


@pytest.mark.parametrize("manifest", [
    None,
    b'\xff',
    b'{"schemaVersion":1,"version":',
    b'{"schemaVersion":1,"version":"1.2.3","other":NaN}',
    b'{"schemaVersion":1,"version":"1.2.3","version":"2.3.4"}',
    b'{"schemaVersion":2,"version":"1.2.3"}',
    b'{"schemaVersion":true,"version":"1.2.3"}',
    b'{"schemaVersion":1,"version":{"value":"1.2.3"}}',
    b'{"schemaVersion":1,"version":"01.2.3-rc.1"}',
    b'{"schemaVersion":1,"version":"1.2.3-rc.01"}',
    b'{"schemaVersion":1,"version":"1.2.3-rc..1"}',
    b'{"schemaVersion":1,"version":"v1.2.3"}',
])
def test_invalid_json_manifest_refuses_without_falling_back(tmp_path, manifest):
    root = _child(tmp_path, {"enabled": True, "version_file": "kit-release.json"}, VERSION="9.9.9")
    if manifest is not None:
        (root / "kit-release.json").write_bytes(manifest)
    result = cr.plan(root, tag_exists=False)
    assert result["stage"] == "refused" and result["needed"] is False and "tag" not in result
    assert "kit-release.json" in result["reason"]


@pytest.mark.parametrize("declared", [None, "/outside.json", "../outside.json", "C:\\outside.json", ".git/info.json"])
def test_explicit_version_path_refuses_unsafe_input(tmp_path, declared):
    root = _child(tmp_path, {"enabled": True, "version_file": declared}, VERSION="9.9.9")
    result = cr.plan(root, tag_exists=False)
    assert result["stage"] == "refused" and "release.version_file" in result["reason"]


def test_explicit_json_manifest_refuses_symlinked_directory(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    (external / "kit-release.json").write_text('{"schemaVersion":1,"version":"1.2.3"}', encoding="utf-8")
    try:
        (root / "linked").symlink_to(external, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        pytest.skip("directory symlinks unavailable on this Windows host")
    _child(root, {"enabled": True, "version_file": "linked/kit-release.json"})
    result = cr.plan(root, tag_exists=False)
    assert result["stage"] == "refused" and "release.version_file" in result["reason"]


def _profile(test="pytest", **extra):
    return {"stacks": [{"language": "python", "commands": {"test": test, "build": None}, **extra}]}


def test_failed_check_blocks_release(tmp_path):
    root = _child(tmp_path, {"enabled": True})
    res = cr.run_checks(root, _profile(test="false"))
    assert not res["ok"] and "не прошла: false" in res["reason"]
    assert cr.run_checks(root, _profile(test="true"))["ok"]


def test_unchecked_is_not_passed_unless_owner_allows(tmp_path):
    root = _child(tmp_path, {"enabled": True})
    res = cr.run_checks(root, {"stacks": []})
    assert not res["ok"] and res["reason"].startswith("не проверено")
    res = cr.run_checks(root, {"stacks": [{"language": "go", "commands": {"test": None, "build": "true"}}]})
    assert not res["ok"] and "нет команды тестов" in res["reason"]
    allowed = _child(tmp_path, {"enabled": True, "allow_unchecked": True})
    assert cr.run_checks(allowed, {"stacks": [{"language": "go", "commands": {"build": "true"}}]})["ok"]


def test_owner_declared_checks_win_over_profile(tmp_path):
    root = _child(tmp_path, {"enabled": True, "checks": ["true", "true"]})
    res = cr.run_checks(root, {"stacks": []})
    assert res["ok"] and [r["command"] for r in res["results"]] == ["true", "true"]


def test_notes_need_a_changelog_section(tmp_path):
    root = _child(tmp_path, {"enabled": True}, CHANGELOG__md="# Changelog\n\n## [1.1.0]\n\n- old\n")
    assert not cr.notes(root, "1.2.0")["ok"]
    (root / "CHANGELOG.md").write_text("# Changelog\n\n## 1.2.0 — 2026-11-16\n\n- новое\n\n## 1.1.0\n\n- old\n", encoding="utf-8")
    res = cr.notes(root, "1.2.0")
    assert res["ok"] and "новое" in res["body"] and "old" not in res["body"]
    assert not res["owner_layer_checked"] and "не применялась" in res["reason"]


def test_marked_owner_layer_is_checked_by_kit_rules(tmp_path, monkeypatch):
    layer = "Что меняется для вас: быстрее вход."
    root = _child(tmp_path, {"enabled": True}, CHANGELOG__md=(
        f"## [1.2.0]\n\n{release_bump.OWNER_START}\n{layer}\n{release_bump.OWNER_END}\n\n- служебное\n"))
    monkeypatch.setattr(release_bump, "release_rules", lambda root: {})
    monkeypatch.setattr(release_bump, "check_owner_layer", lambda inner, rules: [])
    res = cr.notes(root, "1.2.0", "https://x/CHANGELOG.md")
    assert res["ok"] and res["owner_layer_checked"] and res["body"].startswith(layer)
    assert "служебное" not in res["body"]
    monkeypatch.setattr(release_bump, "check_owner_layer", lambda inner, rules: ["строка 1 — жаргон"])
    bad = cr.notes(root, "1.2.0")
    assert not bad["ok"] and "жаргон" in bad["reason"]


def test_workflow_is_delivered_and_tags_only_after_checks_and_ready():
    from installer import asset_ops
    assert "ai-ops-release.yml" in asset_ops.CI_TEMPLATES
    assert "ai-ops-release.yml" not in asset_ops.CONDITIONAL_CI_TEMPLATES
    wf = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    # запись — только у джобы выпуска; весь workflow читает (контракт цепочки поставки дочек)
    assert wf["permissions"] == {"contents": "read"}
    assert wf["jobs"]["release"]["permissions"] == {"contents": "write"}
    # The child release must not run the console builder or wait for its workflow.
    triggers = wf.get("on", wf.get(True))
    release_inputs = yaml.safe_dump({"on": triggers, "jobs": wf["jobs"]}).lower()
    for console_entry in ("product console pages", "ai-ops-console-", "product-console", "dashboard/build_data.py"):
        assert console_entry not in release_inputs
    steps = wf["jobs"]["release"]["steps"]
    order = [next(i for i, s in enumerate(steps) if key in s.get("run", "")) for key in
             ("child_release.py checks", "child_release.py notes", "--stage ready", "gh release create")]
    assert order == sorted(order)
    for i in order:
        assert steps[i]["if"] == "${{ steps.plan.outputs.needed == 'true' }}"
    for s in steps:
        for path in __import__("re").findall(r"RUNNER_TEMP\"?/ai-ops-kit/([\w./-]+\.py)", s.get("run", "")):
            assert (ROOT / path).is_file(), path


@pytest.mark.parametrize("console", ["success", "failure", "hung"])
@pytest.mark.parametrize("app_exit", [0, 7])
def test_release_checks_run_independently_of_console_process(tmp_path, console, app_exit):
    """Реальный сборщик уже запущен/завершён; выпуск не ждёт и не наследует его исход."""
    marker = tmp_path / "console-started"
    builder = tmp_path / "console.py"
    builder.write_text(
        "from pathlib import Path\nimport sys, time\n"
        # Publish the marker only after its payload is complete.
        "Path('console-started.tmp').write_text('started')\n"
        "Path('console-started.tmp').replace('console-started')\n"
        + ("time.sleep(60)\n" if console == "hung" else
           f"sys.exit({1 if console == 'failure' else 0})\n"), encoding="utf-8")
    worker = subprocess.Popen([sys.executable, str(builder)], cwd=tmp_path)
    try:
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        assert marker.read_text() == "started", "сборщик действительно должен начать работу"
        if console == "hung":
            assert worker.poll() is None
        else:
            assert worker.wait(timeout=5) == (1 if console == "failure" else 0)
        app = tmp_path / "app-check.py"
        app.write_text("from pathlib import Path\nimport sys\n"
                       f"Path('app-checked').write_text('executed')\nsys.exit({app_exit})\n",
                       encoding="utf-8")
        argv = [sys.executable, str(app)]
        command = subprocess.list2cmdline(argv) if os.name == "nt" else shlex.join(argv)
        root = _child(tmp_path, {"enabled": True, "checks": [command]}, VERSION="1.2.0\n")
        result = cr.run_checks(root, {"stacks": []})
        assert (tmp_path / "app-checked").read_text() == "executed"
        assert result["ok"] is (app_exit == 0)
        assert result["results"] == [{"where": ".", "command": command, "ok": app_exit == 0}]
        if console == "hung":
            assert worker.poll() is None, "выпуск завершил свои проверки до остановки сборщика"
    finally:
        if worker.poll() is None:
            worker.terminate()
        worker.wait(timeout=5)


def test_console_publisher_has_no_release_or_application_dependency():
    publisher = yaml.safe_load((ROOT / "templates/ci/product-console-pages.yml").read_text(encoding="utf-8"))
    assert set(publisher.get("on", publisher.get(True))) == {"push", "schedule", "workflow_dispatch"}
    assert set(publisher["jobs"]) == {"build", "deploy"}
    assert not publisher["jobs"]["build"].get("needs")
    assert publisher["jobs"]["deploy"]["needs"] == "build"
    assert all(job["timeout-minutes"] == 10 for job in publisher["jobs"].values())
    assert all(not job.get("continue-on-error") for job in publisher["jobs"].values())
    release = yaml.safe_load(TEMPLATE.read_text(encoding="utf-8"))
    assert set(release["jobs"]) == {"release"}
    assert not release["jobs"]["release"].get("needs")
    assert not release["jobs"]["release"].get("continue-on-error")
