"""Workflow, которые кит ставит в дочку, закрепляют действия хешем коммита и не дают запись всему workflow.

Поле 4.18.0: ai-ops-cockpit держит собственный контракт цепочки поставки (действия — по SHA,
глобальный токен — только чтение). Новый шаблон `ai-ops-release.yml` пришёл с `actions/checkout@v4`
и `contents: write` на весь workflow, и проверки дочки покраснели на обновлении кита. Тег вроде
`@v4` двигается, хеш — нет: кит не должен приносить в проект код, который может подмениться.

Тест СТРУКТУРНЫЙ намеренно: он утверждает форму шаблонов, продуктовый код не исполняет.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

pytestmark = [pytest.mark.contract]

PKG = Path(__file__).resolve().parents[2]
TEMPLATES = sorted(p for p in (PKG / "templates").rglob("*.y*ml")
                   if re.search(r"^jobs:", p.read_text(encoding="utf-8"), re.M))
PINNED = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")


def test_templates_are_found():
    assert any(p.name == "ai-ops-release.yml" for p in TEMPLATES), [p.name for p in TEMPLATES]


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: str(p.relative_to(PKG)))
def test_actions_are_pinned_by_commit(path):
    text = path.read_text(encoding="utf-8")
    loose = [u for u in re.findall(r"^\s*-?\s*uses:\s*(\S+)", text, re.M)
             if not u.startswith("./") and not PINNED.match(u)]
    assert not loose, f"{path.name}: действия без хеша коммита: {loose}"


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: str(p.relative_to(PKG)))
def test_workflow_level_token_never_writes(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    perms = data.get("permissions")
    if perms is None or isinstance(perms, str):
        assert perms in (None, "read-all", "{}"), f"{path.name}: permissions: {perms}"
        return
    writes = [k for k, v in perms.items() if v == "write"]
    assert not writes, f"{path.name}: запись на весь workflow ({writes}) — выдайте её джобе, которой она нужна"


def test_secret_scan_does_not_flag_kit_checksums():
    """gitleaks в дочке не принимает суммы файлов кита за ключи (поле 4.18.0: ai-ops-cockpit, 8 ложных).

    Без своего `.gitleaks.toml` у проекта шаблон собирает настройку: правила по умолчанию +
    исключение ровно `.ai/managed/.checksums.json`. Чужой файл не исключается.
    """
    import tomllib

    wf = yaml.safe_load((PKG / "templates" / "ci" / "ai-ops-secret-scan.yml").read_text(encoding="utf-8"))
    steps = wf["jobs"]["gitleaks"]["steps"]
    cfg_step = next(i for i, s in enumerate(steps) if "GITLEAKS_CONFIG" in s.get("run", ""))
    scan_step = next(i for i, s in enumerate(steps) if str(s.get("uses", "")).startswith("gitleaks/"))
    assert cfg_step < scan_step
    run = steps[cfg_step]["run"]
    assert "if [ -f .gitleaks.toml ]" in run, "свой .gitleaks.toml проекта не перезаписывается"
    toml_text = run.split("<<'TOML'\n", 1)[1].split("\nTOML\n", 1)[0]
    cfg = tomllib.loads(toml_text)
    assert cfg["extend"] == {"useDefault": True}
    (pattern,) = cfg["allowlist"]["paths"]
    assert re.search(pattern, ".ai/managed/.checksums.json")
    for other in (".ai/managed/ai_ops_kit/shared/secret_formats.py", "src/.ai/managed/.checksums.json",
                  ".ai/managed/.checksums.json.bak", "config/secrets.json"):
        assert not re.search(pattern, other), other


PORTABLE_CHECK_WORKFLOWS = {
    "ai-ops-codeql.yml", "ai-ops-feature-catalog.yml", "ai-ops-feature-coverage.yml",
    "ai-ops-lint.yml", "ai-ops-secret-scan.yml", "ai-ops-validate.yml",
}
PORTABLE_PREVIEW_WORKFLOW = "ai-ops-storybook-preview.yml"
PORTABLE_PREFIX = "vars.CI_RUNNER_PORTABLE || "
OLD_RUNNER = "${{ vars.CI_RUNNER_LINUX || 'ubuntu-latest' }}"


def test_portable_runner_has_exact_consumers_and_preserves_default_route():
    consumers, jobs = set(), []
    for path in TEMPLATES:
        text = path.read_text(encoding="utf-8")
        if "vars.CI_RUNNER_PORTABLE" not in text:
            continue
        consumers.add(path.name)
        assert all(line.lstrip().startswith(("runs-on:", "if:"))
                   for line in text.splitlines() if "vars.CI_RUNNER_PORTABLE" in line)
        doc = yaml.safe_load(text)
        for name, job in doc["jobs"].items():
            assert job["runs-on"] == "${{ " + PORTABLE_PREFIX + OLD_RUNNER[4:]
            jobs.append((path.name, name))
    assert consumers == PORTABLE_CHECK_WORKFLOWS | {PORTABLE_PREVIEW_WORKFLOW}
    assert len(jobs) == 8
    assert {name for path, name in jobs if path == "ai-ops-codeql.yml"} == {"languages", "analyze"}


def _guard_value(condition, portable, linux, registry):
    """Только объявленные boolean guards; это не эмулятор GitHub scheduler."""
    import ast
    source = condition.removeprefix("${{").removesuffix("}}").strip()
    for key, value in (("vars.CI_RUNNER_PORTABLE", bool(portable)), ("vars.CI_RUNNER_LINUX", bool(linux)),
                       ("steps.reg.outputs.path != ''", bool(registry))):
        source = source.replace(key, str(value))
    source = source.replace("&&", " and ").replace("||", " or ").replace("!", " not ").strip()
    tree = ast.parse(source, mode="eval")
    assert all(isinstance(node, (ast.Expression, ast.BoolOp, ast.UnaryOp, ast.And, ast.Or,
                                 ast.Not, ast.Constant)) for node in ast.walk(tree))
    def value(node):
        if isinstance(node, ast.Constant):
            assert type(node.value) is bool
            return node.value
        if isinstance(node, ast.UnaryOp):
            return not value(node.operand)
        values = [value(item) for item in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    return value(tree.body)


@pytest.mark.parametrize("portable,linux,registry", [(True, False, True), (True, True, True),
    (False, True, True), (False, False, True), (True, False, False), (False, False, False)])
def test_portable_python_guards_preserve_old_branches_and_skip_hosted_setup(portable, linux, registry):
    guards = []
    for path in TEMPLATES:
        if path.name not in PORTABLE_CHECK_WORKFLOWS:
            continue
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        for job in doc["jobs"].values():
            for step in job["steps"]:
                condition = step.get("if", "")
                if "vars.CI_RUNNER_LINUX" not in condition:
                    continue
                assert "vars.CI_RUNNER_PORTABLE" in condition
                hosted = "!vars.CI_RUNNER_LINUX" in condition
                needs_registry = "steps.reg.outputs.path" in condition
                expected = (not (portable or linux) if hosted else portable or linux)
                expected = expected and (registry if needs_registry else True)
                assert _guard_value(condition, portable, linux, registry) == expected
                guards.append(condition)
    assert len(guards) == 12


@pytest.mark.parametrize(("portable", "linux", "script", "lockfile", "runner", "cache_enabled"), [
    ("portable", "linux", True, True, "portable", False),
    ("portable", "", True, True, "portable", False),
    ("", "linux", True, True, "linux", False),
    ("", "", True, True, "ubuntu-latest", True),
    ("", "", False, True, "ubuntu-latest", False),
    ("", "", True, False, "ubuntu-latest", False),
])
def test_storybook_preview_runner_and_npm_cache_route(portable, linux, script, lockfile, runner, cache_enabled):
    path = next(p for p in TEMPLATES if p.name == PORTABLE_PREVIEW_WORKFLOW)
    job = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]["storybook-preview"]
    selector = job["runs-on"].removeprefix("${{").removesuffix("}}")
    choices = {"vars.CI_RUNNER_PORTABLE": portable, "vars.CI_RUNNER_LINUX": linux,
               "'ubuntu-latest'": "ubuntu-latest"}
    assert next(choices[choice.strip()] for choice in selector.split("||") if choices[choice.strip()]) == runner
    condition = next(step["if"] for step in job["steps"] if step.get("uses", "").startswith("actions/cache@"))
    condition = condition.replace("steps.detect.outputs.script != ''", str(script)).replace(
        "hashFiles('**/package-lock.json', '**/npm-shrinkwrap.json') != ''", str(lockfile))
    assert _guard_value(condition, portable, linux, registry=False) is cache_enabled
