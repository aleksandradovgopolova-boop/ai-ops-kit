"""CI-конфиг согласован с pytest.ini.

Причина: `pytest.ini` объявляет `--cov` в addopts, а два джоба ставили только `pyyaml pytest`.
Любой запуск pytest без `--no-cov` в таком джобе падал на разборе аргументов — до единого теста,
за 12 секунд, с сообщением «unrecognized arguments: --cov=...». Один из них (`pr-smoke`) блокировал
каждый PR, второй держал `package-quality` на main красным.

Класс дефекта тот же, что у checks_count: конфигурация в одном файле, требование — в другом, и
ничто их не сверяет. Здесь сверка есть.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

PKG = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((PKG / ".github" / "workflows").glob("*.yml"))


def _ordinary_coverage_step():
    workflow = yaml.safe_load((PKG / ".github/workflows/nightly-coverage.yml").read_text(encoding="utf-8"))
    return next(step for step in workflow["jobs"]["coverage"]["steps"]
                if "--cov-fail-under" in step.get("run", ""))


def test_ordinary_coverage_keeps_both_roots_floor_and_explicit_scope():
    """Явный -m переопределяет pytest.ini: release_gate нужно исключить повторно."""
    step = _ordinary_coverage_step()
    args = shlex.split(step["run"].replace("\\\n", " "))
    # Флаг маркеров — после `pytest`, а не `python3 -m pytest` (перед командой стоит `set +e`, #1387).
    assert args[args.index("-m", args.index("pytest")) + 1] == "not nightly and not release_gate"
    assert [arg for arg in args if arg.startswith("--cov=")] == [
        "--cov=ai_ops_kit", "--cov=installer"]
    assert "--cov-fail-under=70" in args
    assert step["env"]["COVERAGE_CORE"] == "sysmon"
    assert "71%" not in step["name"]
    assert "nightly/release_gate" in step["name"]


@pytest.mark.parametrize("mode", ["passes", "test_failure", "below_floor", "no_data"])
def test_actual_ordinary_coverage_command_selects_and_fails_closed(tmp_path, mode):
    """Реальный run-блок, маленький корпус: исполнение и FAIL, без полного набора кита.

    pytest-cov установлен в самом nightly-coverage; обычные PR-шарды не обязаны его ставить.
    На машинах без него остаётся структурная проверка, а эта проба называется пропущенной.
    """
    pytest.importorskip("pytest_cov")
    pytest.importorskip("xdist")
    for name in ("ai_ops_kit", "installer"):
        package = tmp_path / name
        package.mkdir()
        source = "VALUE = 1\n"
        if mode == "below_floor":
            source += "def unused():\n" + "".join(f"    value_{i} = {i}\n" for i in range(30))
        (package / "__init__.py").write_text(source, encoding="utf-8")
    (tmp_path / "pytest.ini").write_text(
        '[pytest]\naddopts=-m "not release_gate"\nmarkers=\n'
        ' slow: slow\n nightly: nightly\n release_gate: release\n contract: contract\n', encoding="utf-8")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_scope.py").write_text('''import os
import sys
from pathlib import Path
import pytest

def record(name):
    root = Path(__file__).resolve().parents[1]
    if os.environ["COVERAGE_FIXTURE_MODE"] != "no_data":
        sys.path.insert(0, str(root))
        import ai_ops_kit
        import installer
        for module in (ai_ops_kit, installer):
            assert Path(module.__file__).resolve().is_relative_to(root)
            assert module.VALUE == 1
    with Path(os.environ["COVERAGE_SCOPE_LOG"]).open("a") as log:
        log.write(name + "\\n")

def test_fast():
    record("fast")
    assert os.environ["COVERAGE_FIXTURE_MODE"] != "test_failure"

@pytest.mark.slow
def test_slow(): record("slow")

@pytest.mark.contract
def test_contract(): record("contract")

@pytest.mark.nightly
def test_nightly(): record("nightly")

@pytest.mark.release_gate
def test_release(): record("release")
''', encoding="utf-8")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    python = bindir / "python3"
    python.write_text("#!/bin/sh\nexec " + shlex.quote(sys.executable) + ' "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    step = _ordinary_coverage_step()
    log = tmp_path / "scope.log"
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("COV_CORE_", "COVERAGE_")) and key != "PYTHONPATH"}
    env.update(step["env"])
    env.update(PATH=str(bindir) + os.pathsep + env["PATH"], PYTEST_ADDOPTS="",
               PYTEST_XDIST_AUTO_NUM_WORKERS="1", COVERAGE_FIXTURE_MODE=mode,
               COVERAGE_SCOPE_LOG=str(log), RUNNER_TEMP=str(tmp_path),
               GITHUB_OUTPUT=str(tmp_path / "github-output"))
    result = subprocess.run(["bash", "-euo", "pipefail", "-c", step["run"]],
                            cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    output = result.stdout + result.stderr
    assert log.is_file(), output
    assert sorted(log.read_text(encoding="utf-8").splitlines()) == ["contract", "fast", "slow"], output
    # #1387: код возврата тестов доходит до шага привязки — она пишет passed только при 0.
    assert (tmp_path / "github-output").read_text(encoding="utf-8") == f"rc={result.returncode}\n", output
    if mode == "passes":
        assert result.returncode == 0, output
    else:
        assert result.returncode != 0, output
        if mode == "test_failure":
            assert "test_fast" in output and "failed" in output, output
        elif mode == "below_floor":
            assert "Coverage failure" in output, output
        else:
            assert "No data" in output, output


def _addopts_require_cov():
    """Требует ли `addopts` из pytest.ini наличия pytest-cov. -> bool.

    ЧИТАЕМ КОНФИГУРАЦИЮ, А НЕ ТЕКСТ ФАЙЛА (2026-08-12). Прежде здесь стояло `"--cov" in text` по
    всему pytest.ini — то есть проверка считала настройкой в том числе КОММЕНТАРИИ. Когда `--cov`
    убрали из addopts в отдельную джобу `coverage`, а в комментарии осталось объяснение почему,
    детектор продолжил утверждать «addopts требует --cov» и уронил два теста на исправной
    конфигурации. Проверка, которая мерит не то, что объявляет, — ровно тот класс, ради которого
    этот файл и существует.

    Разбор простой и достаточный: значение `addopts` в INI продолжается, пока строки с отступом;
    строки-комментарии внутри блока к значению не относятся.
    """
    lines = (PKG / "pytest.ini").read_text(encoding="utf-8").splitlines()
    value, inside = [], False
    for raw in lines:
        stripped = raw.strip()
        if inside:
            # Выход из блока: строка без отступа (новый ключ или секция) и непустая.
            if raw[:1] not in (" ", "\t") and stripped:
                break
            if stripped.startswith("#") or stripped.startswith(";"):
                continue
            value.append(stripped)
            continue
        if re.match(r"^addopts\s*=", stripped):
            inside = True
            value.append(stripped.split("=", 1)[1].strip())
    return any("--cov" in v for v in value)


def _explicit_cov_commands(job):
    """Команды джоба, передающие --cov ЯВНО (а не через addopts). -> [строка].

    Добавлено 2026-08-12 вместе с джобой `coverage`: теперь покрытие включается флагом в одном
    месте, и инвариант «кто считает покрытие, тот ставит pytest-cov» обязан проверяться и для
    явного флага, иначе он проверял бы только исчезнувший путь через addopts.
    """
    out = []
    for r in _steps_text(job):
        # Многострочные команды (`run: |`) разбирает целиком: `--cov` может стоять на строке
        # продолжения после `\`, а `pytest` — на первой.
        if re.search(r"\bpytest\b", r) and "--cov" in r and "pip install" not in r.split("\n")[0]:
            out.append(" ".join(r.split())[:120])
    return out


def _jobs(path):
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return (data.get("jobs") or {}).items()


def _steps_text(job):
    out = []
    for st in job.get("steps") or []:
        if isinstance(st, dict):
            out.append(str(st.get("run") or ""))
    return out


@pytest.mark.unit
def test_workflows_exist():
    assert WORKFLOWS, "не найдено ни одного workflow — проверка бессмысленна"


@pytest.mark.unit
@pytest.mark.parametrize("wf", WORKFLOWS, ids=[w.name for w in WORKFLOWS])
def test_job_that_measures_coverage_installs_pytest_cov(wf):
    """Кто считает покрытие — тот ставит pytest-cov. Иначе падение на разборе аргументов.

    2026-08-12: инвариант проверяется для ЯВНОГО `--cov` в команде. Прежде путь был один — `--cov`
    в addopts pytest.ini, — и он исчез: покрытие переехало в отдельную джобу с порогом. Оставить
    проверку только про addopts значило бы охранять путь, которого больше нет.
    """
    broken = []
    for name, job in _jobs(wf):
        cmds = _explicit_cov_commands(job)
        if not cmds:
            continue
        if not any("pytest-cov" in r for r in _steps_text(job)):
            broken.append(f"{name}: {cmds[0]}")
    assert not broken, (
        "джоб передаёт --cov, но не ставит pytest-cov — pytest упадёт на «unrecognized "
        f"arguments» до первого теста: {broken}")


@pytest.mark.unit
@pytest.mark.parametrize("wf", WORKFLOWS, ids=[w.name for w in WORKFLOWS])
def test_every_pytest_job_can_satisfy_addopts(wf):
    """Джоб, запускающий pytest без --no-cov, обязан ставить pytest-cov."""
    if not _addopts_require_cov():
        pytest.skip("addopts в pytest.ini не требует --cov: покрытие включается явно в джобе coverage")

    broken = []
    for name, job in _jobs(wf):
        runs = _steps_text(job)
        installs_cov = any("pytest-cov" in r for r in runs)
        for r in runs:
            for line in r.splitlines():
                if not re.search(r"\bpytest\b", line) or "pip install" in line:
                    continue
                if "-m pytest" not in line and not line.strip().startswith("pytest"):
                    continue
                if "--no-cov" in line:
                    continue
                if not installs_cov:
                    broken.append(f"{name}: {line.strip()[:90]}")
    assert not broken, (
        "pytest запускается с --cov из addopts, но джоб не ставит pytest-cov — "
        f"падение на разборе аргументов до первого теста: {broken}")


def _k_expressions():
    """Все -k "..." из команд pytest во всех workflow: (файл, выражение)."""
    out = []
    for wf in WORKFLOWS:
        for m in re.finditer(r'-m pytest[^\n]*?-k\s+"([^"]+)"', wf.read_text(encoding="utf-8")):
            out.append((wf.name, m.group(1)))
    return out


@pytest.mark.unit
def test_every_k_filter_selects_at_least_one_test():
    """-k, не совпадающий ни с одним именем, даёт pytest exit 5 — шаг «проверяет» пустоту.

    Так и было: pr-smoke фильтровал по `test_selftest_orchestrator` и соседям, а обёртки давно
    стали параметризованными (`test_selftest_runs_clean[orchestrator.py]`). Шаг выбирал 0 тестов
    на КАЖДОМ pull request. Имена в конфиге живут отдельно от имён в коде — сверять их обязан тест.
    """
    import subprocess
    import sys

    exprs = _k_expressions()
    if not exprs:
        pytest.skip("в workflow нет -k выражений")
    empty = []
    for wf_name, expr in exprs:
        r = subprocess.run([sys.executable, "-m", "pytest", "tests/", "--collect-only", "-q",
                            "--no-cov", "-p", "no:cacheprovider", "-k", expr],
                           cwd=PKG, capture_output=True, text=True)
        # rc=5 -> «no tests collected»; сам факт нулевого отбора и есть дефект
        if r.returncode == 5 or "0/" in r.stdout.split("\n")[-2:][0]:
            empty.append(f"{wf_name}: -k {expr[:70]}")
    assert not empty, f"-k не выбирает ни одного теста (pytest вернёт exit 5): {empty}"


@pytest.mark.unit
@pytest.mark.parametrize("wf", WORKFLOWS, ids=[w.name for w in WORKFLOWS])
def test_every_pytest_job_installs_hypothesis(wf):
    """Набор содержит property-based тесты — джоб без hypothesis падает на СБОРКЕ.

    Всплыло при переходе групп CI на pytest: прежние шелл-группы property-based тесты не
    запускали, и отсутствие зависимости было незаметно. Джоб `quality` упал с
    ModuleNotFoundError на collect, не выполнив ни одного теста.
    """
    broken = []
    for name, job in _jobs(wf):
        runs = _steps_text(job)
        installs = any("hypothesis" in r for r in runs)
        runs_pytest = any(re.search(r"-m pytest\b", r) or "ci-groups/" in r for r in runs)
        if runs_pytest and not installs:
            broken.append(name)
    assert not broken, (
        f"{wf.name}: джобы {broken} запускают pytest, но не ставят hypothesis — "
        f"падение на сборке до первого теста")


@pytest.mark.unit
@pytest.mark.parametrize("wf", WORKFLOWS, ids=[w.name for w in WORKFLOWS])
def test_pull_request_trigger_covers_pr_creation(wf):
    """Фильтр types без `opened` пропускает PR, созданный сразу как non-draft.

    Именно так и вышло: PR #27 показывал зелёный статус, а полный CI на нём не запускался ни
    разу — ни ready_for_review (из draft не выходили), ни synchronize (коммитов после создания
    не было). Зелёный сигнал означал один pr-smoke, а не проверку.
    """
    data = yaml.safe_load(wf.read_text(encoding="utf-8")) or {}
    # ключ `on` YAML разбирает как булев True — обращаемся по обоим вариантам
    on = data.get("on") if isinstance(data.get("on"), dict) else data.get(True)
    pr = (on or {}).get("pull_request")
    if not isinstance(pr, dict) or "types" not in pr:
        pytest.skip(f"{wf.name}: pull_request без фильтра types — срабатывает на все события")
    types = pr["types"] or []
    assert "opened" in types, (
        f"{wf.name}: types={types} без 'opened' — PR, созданный non-draft и смерженный без "
        f"дополнительных коммитов, не запустит этот workflow вообще")


@pytest.mark.unit
@pytest.mark.parametrize("wf", WORKFLOWS, ids=[w.name for w in WORKFLOWS])
def test_release_idempotency_does_not_rely_on_local_tags(wf):
    """`gh release create` обязан быть защищён проверкой У GITHUB, а не в локальном клоне.

    actions/checkout теги не тянет, поэтому `git rev-parse v$VERSION` всегда сообщал «тега нет»,
    и шаг шёл создавать уже существующий релиз -> HTTP 422. Заявленная идемпотентность не
    работала: каждый мерж в main между релизами давал красный release-прогон.
    """
    text = wf.read_text(encoding="utf-8")
    if "gh release create" not in text:
        pytest.skip(f"{wf.name}: не создаёт релизы")
    assert "gh release view" in text or "git ls-remote" in text or "fetch-tags" in text, (
        f"{wf.name}: создание релиза не защищено проверкой существования у GitHub — "
        f"локального `git rev-parse` недостаточно, теги в checkout отсутствуют")


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq is provided by the release runner")
@pytest.mark.parametrize(("case", "expected"), [
    ("neither", "true"),
    ("published", "false"),
    ("annotated-tag", "false"),
    ("tag-only", "incomplete"),
    ("release-only", "incomplete"),
    ("draft", "incomplete"),
    ("draft-without-tag", "incomplete"),
    ("mismatch", "incomplete"),
    ("http-401", "unknown"),
    ("http-404", "unknown"),
    ("http-503", "unknown"),
    ("tag-error", "unknown"),
    ("bad-payload", "unknown"),
])
def test_release_check_distinguishes_publication_from_partial_state(tmp_path, case, expected):
    """Run the actual workflow step with read-only discovery fixtures."""
    workflow = yaml.safe_load((PKG / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    step = next(s for s in workflow["jobs"]["check"]["steps"] if s.get("id") == "check_release")
    tag = "v1.2.3"
    ref = f"refs/tags/{tag}"
    target = "a" * 40
    release = {"tag_name": tag, "target_commitish": target, "draft": False,
               "published_at": "2026-01-01T00:00:00Z", "assets": []}
    if case in ("draft", "draft-without-tag"):
        release.update(draft=True, published_at=None)
    if case == "mismatch":
        release["target_commitish"] = "b" * 40
    tagged = case not in ("neither", "release-only", "draft-without-tag")
    refs = f"{target}\t{ref}" if tagged else ""
    if case == "annotated-tag":
        refs = f"{'c' * 40}\t{ref}\n{target}\t{ref}^{{}}"
    pages = [[], [release]] if case not in ("neither", "tag-only") else [[dict(release, tag_name="v1.2.2")]]
    output = tmp_path / "github-output"
    (tmp_path / "VERSION").write_text("1.2.3\n", encoding="utf-8")
    scripts = {
        "gh": (
            'test "$*" = "api --paginate --slurp repos/example/kit/releases?per_page=100" || exit 99\n'
            'if [ -n "$HTTP_ERROR" ]; then printf "gh: HTTP %s\\n" "$HTTP_ERROR" >&2; exit 1; fi\n'
            'printf "%s\\n" "$PAGES"\n'
        ),
        "git": (
            'test "$*" = "ls-remote --exit-code --tags origin refs/tags/v1.2.3 refs/tags/v1.2.3^{}" || exit 99\n'
            'printf "%s\\n" "$REFS"\nexit "$GIT_RESULT"\n'
        ),
    }
    for command, body in scripts.items():
        script = tmp_path / command
        script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        script.chmod(0o755)
    env = dict(os.environ, PATH=str(tmp_path) + os.pathsep + os.environ["PATH"],
               GITHUB_REPOSITORY="example/kit", GITHUB_OUTPUT=str(output),
               GITHUB_SHA="d" * 40, HTTP_ERROR=case[5:] if case.startswith("http-") else "",
               PAGES='{"message":"bad"}' if case == "bad-payload" else json.dumps(pages),
               REFS=refs, GIT_RESULT="128" if case == "tag-error" else "0" if tagged else "2")
    result = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=10)
    lines = output.read_text(encoding="utf-8").splitlines()
    assert lines[:2] == ["version=1.2.3", f"tag={tag}"]
    if expected in ("true", "false"):
        assert result.returncode == 0, result.stdout + result.stderr
        assert lines[2:] == [f"needed={expected}"]
    else:
        assert result.returncode == 2, result.stdout + result.stderr
        assert f"::error::{expected}:" in result.stdout
        assert len(lines) == 2


@pytest.mark.unit
@pytest.mark.parametrize("wf", WORKFLOWS, ids=[w.name for w in WORKFLOWS])
def test_workflow_is_valid_yaml_with_jobs(wf):
    """Битый workflow не запускается вовсе — молчаливо зелёный PR без единой проверки."""
    data = yaml.safe_load(wf.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and data.get("jobs"), f"{wf.name}: нет jobs"


# --------------------------------------- корень пакета не зависит от глубины ---

@pytest.mark.unit
def test_no_module_hardcodes_root_depth():
    """Корень пакета ищется по маркеру, а не через `parents[N]`.

    90 модулей считали корень как `Path(__file__).resolve().parents[1]`. Пока дерево плоское, это
    работает; при переносе файла на уровень глубже каждый начинает смотреть не туда — сегодня на
    этом уже споткнулся gate_result_v2, когда его селфтест переехал в tests/unit. Поиск вверх до
    файла VERSION (он есть и в ките, и в поставке .ai/managed) от глубины не зависит, поэтому
    будущее разбиение дерева на пакеты не ломает пути.
    """
    import re

    offenders = []
    for d in ("tools", "validation", "installer"):
        for p in sorted((PKG / d).glob("*.py")):
            for m in re.finditer(r"^(PKG|PKG_ROOT|ROOT)\s*=\s*Path\(__file__\)[^\n]*parents\[\d+\]",
                                 p.read_text(encoding="utf-8"), re.M):
                # фолбэк внутри выражения-поиска допустим: он вторая ветка, не основная
                if "VERSION" in m.group(0):
                    continue
                offenders.append(f"{d}/{p.name}: {m.group(0)[:60]}")
    assert not offenders, (
        "корень пакета зашит через parents[N] — перенос файла глубже сломает пути: "
        f"{offenders[:6]}")


def test_crap_findings_are_shown_in_the_nightly_summary_without_failing_the_run():
    """#1387: находки видны в сводке; рекомендательная проверка не краснит ночное покрытие."""
    workflow = yaml.safe_load((PKG / ".github/workflows/nightly-coverage.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["coverage"]["steps"]
    step = next(s for s in steps if "crap_score" in s.get("run", ""))
    assert "GITHUB_STEP_SUMMARY" in step["run"] and "|| echo" in step["run"]
    assert "steps.cov.outputs.rc == '0'" in step["if"]
    names = [s.get("name", "") for s in steps]
    assert names.index(step["name"]) > next(i for i, n in enumerate(names) if "Привязка покрытия" in n)
