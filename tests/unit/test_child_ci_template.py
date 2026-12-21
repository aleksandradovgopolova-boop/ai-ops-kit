"""CI, который кит отдаёт ребёнку, обязан ИСПОЛНЯТЬСЯ — а не только устанавливаться.

ДЕФЕКТ, ПРОЖИВШИЙ ДВА РЕЛИЗА. В 3.34 каталог валидаторов переехал из корневого `validation/` в
`ai_ops_kit/validation/`. Шаблон `templates/ci/ai-ops-validate.yml` остался на старом пути, и каждый
child, установленный с 3.34, получал workflow, падающий на «No such file». Кит при этом был зелёным
на всех охватах: `clean-install` проверяет, что установка КЛАДЁТ файлы, и ни одна проверка не
ЗАПУСКАЛА то, что установка ребёнку отдала. Разрыв ровно на границе между китом и продуктом — там же,
где жили почти все находки живых обкаток.

Поэтому здесь два уровня, и второй обязателен:
  * СТАТИКА  — каждый путь внутрь клона кита, упомянутый в шаблонах, существует в этом репозитории;
  * ИСПОЛНЕНИЕ — команда валидатора из сгенерированного workflow реально запускается на свежем
    child и даёт 0.

Первый уровень поймал бы этот дефект, второй ловит ещё и «файл есть, а падает».
"""
from __future__ import annotations

import re
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]
INSTALLER = KIT / "installer" / "ai_ops.py"
TEMPLATES = KIT / "templates" / "ci"

# Путь внутрь клона кита: `$RUNNER_TEMP/ai-ops-kit/<что-то>` или `"$RUNNER_TEMP"/ai-ops-kit/<…>`.
KIT_PATH = re.compile(r'"?\$(?:RUNNER_TEMP|\{RUNNER_TEMP\})"?/ai-ops-kit/([\w./-]+)')


def _kit_paths(text: str):
    return sorted({m.group(1) for m in KIT_PATH.finditer(text)})


@pytest.mark.unit
def test_every_kit_path_in_templates_exists():
    """Статика: шаблон не вправе ссылаться на то, чего в ките нет.

    Проверяются ВСЕ шаблоны сразу — переезд каталога ломает их одинаково, а замечают по одному.
    """
    missing = []
    checked = 0
    for tpl in sorted(TEMPLATES.glob("*.yml")):
        for rel in _kit_paths(tpl.read_text(encoding="utf-8")):
            checked += 1
            if not (KIT / rel).exists():
                missing.append(f"{tpl.name}: {rel}")
    assert checked >= 3, f"пути внутрь кита перестали находиться разбором ({checked}) — правило ослепло"
    assert not missing, ("шаблон child-CI ссылается на несуществующее в ките: "
                         + "; ".join(missing))


@pytest.mark.unit
def test_documented_recipes_call_paths_that_exist():
    """Рецепт из документации люди КОПИРУЮТ — и он обязан работать.

    Ии-среда собрала свою `ai-ops`-джобу по `docs/QUICKSTART.md`, а тот звал
    `validation/validate_knowledge_graph.py` — корневой каталог, которого нет с 3.34. Шаблон мы
    починили, документацию нет, и следующий репозиторий унёс бы поломку снова. Документация —
    такая же поверхность доставки, как шаблон.
    """
    # Подробный CI-рецепт вынесен из короткого старта; он остаётся в проверяемой
    # документации. Минимум ниже сохраняет защиту от пустого обхода после переезда.
    docs = [KIT / "docs" / "QUICKSTART.md", KIT / "README.md",
            KIT / "docs" / "guides" / "cli-workflow.md"]
    missing, checked = [], 0
    for d in docs:
        if not d.is_file():
            continue
        for rel in _kit_paths(d.read_text(encoding="utf-8")):
            checked += 1
            if not (KIT / rel).exists():
                missing.append(f"{d.name}: {rel}")
    assert checked >= 3, f"пути внутрь кита перестали находиться в документации ({checked})"
    assert not missing, "документация зовёт несуществующее в ките: " + "; ".join(missing)


@pytest.mark.unit
def test_child_template_wires_parallel_safety():
    """parallel-safety-runs-in-ci (контур дочки): шаблон отдаёт ребёнку проверку, способную краснеть.

    Без --defaults (база координационных файлов из клона кита) у свежей дочки нет своего реестра и
    проверка структурно не может покраснеть. Без --base нечего диффать. Без --strict красный не
    взводится. Только на PR: в push нет PR-диффа. Этот тест держит все четыре условия вместе, иначе
    вторая половина done-when («краснит в контуре дочки») тихо перестала бы выполняться.
    """
    import yaml
    tpl = TEMPLATES / "ai-ops-validate.yml"
    jobs = (yaml.safe_load(tpl.read_text(encoding="utf-8")) or {}).get("jobs") or {}
    step = None
    for job in jobs.values():
        for s in job.get("steps") or []:
            if "validate_parallel_safety.py" in str(s.get("run", "")):
                step = s
                break
    assert step is not None, "шаблон дочки не зовёт validate_parallel_safety.py — контур дочки слеп"
    run = step["run"]
    assert "--base" in run, "нет --base: диффать нечего, проверка fail-open"
    assert "--defaults" in run, "нет --defaults: у дочки своего реестра нет, красный невозможен"
    assert "--strict" in run, "нет --strict: смешанный PR не покраснеет"
    assert "pull_request" in str(step.get("if", "")), "шаг должен идти только на PR (в push нет диффа)"
    # путь базы координаторов (--defaults) внутрь клона обязан существовать в ките
    for rel in _kit_paths(run):
        assert (KIT / rel).exists(), f"--defaults ссылается на несуществующее в ките: {rel}"


@pytest.mark.unit
def test_no_template_clones_into_shared_tmp():
    """`/tmp` считает раннер одноразовым. На своём раннере каталог живёт между джобами, и клон
    падает на «destination path already exists» (находка PR #53)."""
    offenders = [t.name for t in sorted(TEMPLATES.glob("*.yml"))
                 if "/tmp/ai-ops-kit" in t.read_text(encoding="utf-8")]
    assert not offenders, f"клон в общий /tmp остался в шаблонах: {offenders}"


# ── CI кита не должен предполагать, какая под ним машина ──────────────────────────────────────
# ИИ-СРЕДА ВЫПИСАЛА ТРИ ДОПУЩЕНИЯ ОБ ОДНОРАЗОВЫХ РАННЕРАХ GITHUB, и кит услышал одно (`/tmp`).
# Остальные два жили в его же шаблонах: `runs-on: ubuntu-latest` (в организации со своими
# раннерами такая джоба просто висит в очереди) и `setup-python` + `pip install` (tool cache уходит
# в `/Users/runner`, которого нет, а установка в системный python Ubuntu 24.04 запрещена PEP 668).
# Их решение — выбор раннера переменной — обкатано на живом стенде; здесь оно закреплено правилом.

def _templates():
    # Только GitHub Actions workflow'ы: у них есть `jobs`, и правило про выбор раннера — про них.
    # `dependabot.yml` — конфигурация Dependabot (без jobs), а не workflow: раннера у неё нет, и
    # оба правила ниже к ней неприменимы (иначе они «слепнут» на файле без jobs).
    return [t for t in sorted(TEMPLATES.glob("*.yml")) if t.name != "dependabot.yml"]


@pytest.mark.unit
@pytest.mark.parametrize("tpl", _templates(), ids=lambda p: p.name)
def test_runner_is_chosen_by_variable_not_hardcoded(tpl):
    import yaml
    jobs = (yaml.safe_load(tpl.read_text(encoding="utf-8")) or {}).get("jobs") or {}
    assert jobs, f"{tpl.name}: джоб не найдено — правило ослепло"
    for name, job in jobs.items():
        runs = str(job.get("runs-on", ""))
        assert "vars." in runs, (
            f"{tpl.name}:{name} — раннер зашит ('{runs}'): на своих раннерах джоба не стартует")
        assert "ubuntu-latest" in runs, (
            f"{tpl.name}:{name} — нет запасного значения: у большинства раннеры GitHub")


def _positive_runner_prerequisite_condition(condition):
    """Положительный runner selector и существующий guard применимости артефакта."""
    variable = r"vars\.CI_RUNNER(?:_PORTABLE|_LINUX)?"
    choice = variable + r"(?:\s*\|\|\s*" + variable + r")*"
    selected = r"(?:" + choice + r"|\(\s*" + choice + r"\s*\))"
    applicable = r"(?:steps\.reg\.outputs\.path\s*!=\s*''|steps\.changed\.outputs\.applicable\s*==\s*'true')"
    artifact = r"(?:\s*&&\s*" + applicable + r")?"
    return re.fullmatch(r"\$\{\{\s*" + selected + artifact + r"\s*\}\}", condition.strip()) is not None


@pytest.mark.unit
@pytest.mark.parametrize("tpl", _templates(), ids=lambda p: p.name)
def test_python_setup_only_on_github_runners(tpl):
    """Установка python — только там, где она работает; на своей машине вместо неё ПРОВЕРКА."""
    import yaml
    jobs = (yaml.safe_load(tpl.read_text(encoding="utf-8")) or {}).get("jobs") or {}
    for name, job in jobs.items():
        steps = job.get("steps") or []
        installs = [s for s in steps
                    if "setup-python" in str(s.get("uses", ""))
                    or "pip install" in str(s.get("run", ""))]
        for s in installs:
            cond = str(s.get("if", ""))
            assert "!vars." in cond, (
                f"{tpl.name}:{name} — установка python не ограничена раннерами GitHub "
                f"(шаг: {s.get('uses') or s.get('run')})")
        if installs:
            checks = [s for s in steps if _positive_runner_prerequisite_condition(str(s.get("if", "")))]
            assert checks, (f"{tpl.name}:{name} — на своём раннере предустановка не проверяется: "
                            f"падение случится глубже и невнятнее")
            joined = " ".join(str(s.get("run", "")) for s in checks)
            assert "yaml" in joined, f"{tpl.name}:{name} — проверка не смотрит на pyyaml"


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


@pytest.fixture(scope="module")
def child(tmp_path_factory):
    """Свежий child: настоящий git-репозиторий + настоящий `init`, как у пользователя."""
    root = tmp_path_factory.mktemp("childci") / "child"
    root.mkdir(parents=True)
    (root / "src").mkdir()
    (root / "src" / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\nversion = "0.1"\n',
                                         encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    r = subprocess.run([sys.executable, str(INSTALLER), "init", "."], cwd=str(root),
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, f"init упал: {r.stdout}\n{r.stderr}"
    return root


@pytest.mark.unit
@pytest.mark.slow
def test_generated_validate_workflow_actually_runs(child):
    """ГЛАВНОЕ: берём команду из УСТАНОВЛЕННОГО workflow и исполняем её на этом же child.

    Не пересказываем шаблон своими словами — читаем то, что реально положено в репозиторий
    пользователя. Клон кита подменяем корнем этого репозитория: сеть в тестах не нужна, а проверяем
    мы путь и работоспособность валидатора, а не `git clone`.
    """
    wf = child / ".github" / "workflows" / "ai-ops-validate.yml"
    assert wf.is_file(), "установка не положила ребёнку workflow валидации"
    text = wf.read_text(encoding="utf-8")

    rels = [r for r in _kit_paths(text) if r.endswith(".py")]
    assert rels, "в установленном workflow не нашлось ни одной команды к валидатору кита"

    for rel in rels:
        script = KIT / rel
        assert script.is_file(), f"{rel}: workflow ребёнка зовёт то, чего в ките нет"
        r = subprocess.run([sys.executable, str(script)], cwd=str(child),
                           capture_output=True, text=True, timeout=180)
        assert r.returncode == 0, (
            f"валидатор из child-CI упал на свежей установке ({rel}):\n"
            f"{r.stdout[-1500:]}\n{r.stderr[-1500:]}")


# ─── W4: гейт охвата фич доставлен в дочку как БЛОКИРУЮЩИЙ внешний путь enforcement ─────────────

@pytest.mark.unit
def test_feature_coverage_workflow_is_wired_honestly():
    """Гейт feature_coverage объявлен blocking И его enforced_by НАЗЫВАЕТ реально доставленный
    child-CI (честность: обещание блокировки стоит на существующем контуре, не на бумаге)."""
    import importlib.util
    import yaml
    gates = yaml.safe_load((KIT / "quality" / "gates.yaml").read_text(encoding="utf-8"))["gates"]
    fcg = gates["feature_coverage"]
    assert fcg["blocking"] is True, "гейт охвата фич должен быть blocking после W4"
    guard = fcg.get("enforced_by")
    assert guard == "ai-ops-feature-coverage", "enforced_by не называет доставленный child-CI"
    # и этот guard действительно едет всем дочкам (в наборе доставки, НЕ условный)
    spec = importlib.util.spec_from_file_location("_inst_fc", KIT / "installer" / "ai_ops.py")
    inst = importlib.util.module_from_spec(spec); spec.loader.exec_module(inst)
    assert f"{guard}.yml" in inst.CI_TEMPLATES, "workflow не в наборе доставки"
    assert f"{guard}.yml" not in inst.CONDITIONAL_CI_TEMPLATES, "гейт охвата фич не должен быть условным"
    # шаблон существует и зовёт валидатор в режиме дочки с персистентным baseline
    src = (KIT / "templates" / "ci" / f"{guard}.yml").read_text(encoding="utf-8")
    assert "validate_feature_coverage.py" in src and "--child-root" in src
    assert "--seed" in src and "--baseline" in src, "нет персистентного baseline в доставленном контуре"


@pytest.mark.unit
@pytest.mark.slow
def test_delivered_feature_coverage_gate_really_blocks(child, tmp_path):
    """ГЛАВНОЕ (сценарий блокировки): берём команду из УСТАНОВЛЕННОГО workflow и исполняем её.

    Первый прогон сидирует baseline и НЕ блокирует; после появления НОВОЙ verified-поверхности без
    фичи тот же доставленный шаг РЕАЛЬНО валит (exit≠0). Это внешний путь enforcement, не декларация.
    """
    import os
    import shutil
    wf = child / ".github" / "workflows" / "ai-ops-feature-coverage.yml"
    assert wf.is_file(), "установка не положила ребёнку workflow охвата фич"
    text = wf.read_text(encoding="utf-8")
    rels = [r for r in _kit_paths(text) if r.endswith("validate_feature_coverage.py")]
    assert rels, "workflow не зовёт валидатор охвата фич из клона кита"
    script = KIT / rels[0]
    assert script.is_file(), f"{rels[0]}: workflow зовёт то, чего в ките нет"

    work = tmp_path / "fc"
    shutil.copytree(child, work)
    env = {**os.environ, "PYTHONPATH": str(KIT)}   # как PYTHONPATH=<клон кита> в самом workflow
    cmd = [sys.executable, str(script), "--child-root", ".",
           "--baseline", ".ai/feature-coverage-baseline.yaml", "--seed"]

    r1 = subprocess.run(cmd, cwd=str(work), capture_output=True, text=True, timeout=180, env=env)
    assert r1.returncode == 0, f"первый прогон обязан сидировать, не блокировать:\n{r1.stdout}\n{r1.stderr}"
    assert (work / ".ai" / "feature-coverage-baseline.yaml").is_file(), "baseline не засеян в дочке"

    # НОВАЯ verified-поверхность (Flask-маршрут) без фичи в реестре — сверх засеянного baseline
    (work / "svc.py").write_text(
        'from flask import Flask\napp = Flask(__name__)\n\n'
        '@app.route("/pay")\ndef pay():\n    return "ok"\n', encoding="utf-8")
    r2 = subprocess.run(cmd, cwd=str(work), capture_output=True, text=True, timeout=180, env=env)
    assert r2.returncode == 1, ("новая verified-поверхность сверх baseline обязана ронять "
                                f"доставленный гейт:\n{r2.stdout}\n{r2.stderr}")


@pytest.mark.unit
@pytest.mark.slow
def test_child_validator_is_fail_closed_on_a_broken_install(child, tmp_path):
    """Обратная сторона: на СЛОМАННОЙ установке тот же прогон обязан краснеть.

    Иначе предыдущий тест доказывал бы только то, что команда завершается, — а «завершается» и
    «проверяет» это разные вещи (ровно так `doctor: OK` жил рядом со строками с крестиком).
    """
    import shutil
    broken = tmp_path / "broken"
    shutil.copytree(child, broken)
    cfg = broken / ".ai-ops.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(
        "installed_version:", "installed_version: 0.0.1  # подменено тестом\nold_installed:"),
        encoding="utf-8")

    script = KIT / "ai_ops_kit" / "validation" / "validate_ai_ops_child.py"
    r = subprocess.run([sys.executable, str(script)], cwd=str(broken),
                       capture_output=True, text=True, timeout=180)
    assert r.returncode != 0, "рассогласование версий прошло как чистая установка"


# ─── F-020: коммит кита не имеет права снимать проверки с PR дочки ───────────────────────────────
# НАХОДКА ИИ-СРЕДЫ (2026-08-12). `ai-ops-record.yml` коммитил снимок эффекта с пометкой
# `[skip ci]` «без рекурсии». Петлю эта пометка не предотвращала — её предотвращает GitHub, не
# перезапускающий workflow на пуш под `GITHUB_TOKEN`. Зато когда коммит снимка оказывался вершиной
# ветки, GitHub гасил по пометке ВСЕ проверки PR: «no checks reported». Ветка выглядела зелёной
# потому, что проверок не было вовсе, и ставил это состояние сам кит. Замерено в поле на двух PR.
SKIP_CI_MARKERS = ("[skip ci]", "[ci skip]", "[skip actions]", "[actions skip]",
                   "***NO_CI***", "[skip-ci]")


@pytest.mark.unit
def test_no_template_commit_suppresses_child_ci():
    """Ни один шаблон не вправе коммитить с пометкой, гасящей CI дочки.

    Проверяются ВСЕ шаблоны, а не только тот, где нашли: пометка дешёвая и возвращается копипастой,
    а последствие у неё одно и то же — PR без единой проверки читается как PR с пройденными.
    """
    offenders = []
    for tpl in sorted(TEMPLATES.glob("*.yml")):
        text = tpl.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue   # объяснение, ПОЧЕМУ пометки нет, — это не пометка
            for marker in SKIP_CI_MARKERS:
                if marker in line:
                    offenders.append(f"{tpl.name}:{line_no}: {marker} в {line.strip()[:80]}")
    assert not offenders, (
        "шаблон гасит CI дочки — PR без проверок выглядит как PR с пройденными:\n"
        + "\n".join(offenders))


@pytest.mark.unit
def test_recorder_still_commits_and_pushes():
    """Обратная сторона: снятие пометки не должно снять саму запись снимков.

    Без этой половины тест выше проходил бы и на шаблоне, из которого коммит удалили целиком.
    """
    text = (TEMPLATES / "ai-ops-record.yml").read_text(encoding="utf-8")
    assert "git commit -m \"chore: record effect snapshot\"" in text, "коммит снимка исчез"
    assert "git push" in text, "снимок коммитится, но не отправляется — история эффекта не наберётся"
    assert "GITHUB_TOKEN" in text, (
        "исчезло упоминание GITHUB_TOKEN: именно на нём держится защита от петли после снятия "
        "[skip ci], и эта граница обязана быть названа в шаблоне")


def _record_steps():
    import yaml
    return yaml.safe_load((TEMPLATES / "ai-ops-record.yml").read_text(encoding="utf-8"))["jobs"]["record"]["steps"]


def _record_repo(root):
    _git(root, "init", "-q")
    _git(root, "config", "user.name", "AI CI fixture")
    _git(root, "config", "user.email", "ci@example.invalid")
    for rel in ("features/a/blueprint.yaml", "features/a/spec.md",
                "features/b/blueprint.yaml", "src/code.py"):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("original\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "initial")
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def _record_shell(step, root, before, runtime, env_extra=None):
    env = {**os.environ, "RUNNER_TEMP": str(runtime), "GITHUB_OUTPUT": str(runtime / "output")}
    env.update(env_extra or {})
    return subprocess.run(["bash", "-eo", "pipefail", "-c",
                           step["run"].replace("${{ github.event.before }}", before)],
                          cwd=root, env=env, capture_output=True, text=True)


@pytest.mark.unit
@pytest.mark.parametrize("scenario", ["source", "feature", "multiple", "rename", "delete-file", "delete-feature",
                                      "missing-blueprint", "manual", "unknown-before", "zero-before"])
def test_recorder_early_applicability_keeps_old_git_selection(tmp_path, scenario):
    """Реальные diff/rename/delete и fallback дают прежний набор, до install/сети."""
    root, runtime = tmp_path / "repo", tmp_path / "runtime"
    root.mkdir(); runtime.mkdir()
    before = _record_repo(root)
    if scenario == "source":
        (root / "src/code.py").write_text("changed\n", encoding="utf-8")
    elif scenario == "rename":
        _git(root, "mv", "features/a/spec.md", "features/b/spec.md")
    elif scenario == "delete-file":
        (root / "features/a/spec.md").unlink()
    elif scenario == "delete-feature":
        shutil.rmtree(root / "features/a")
    elif scenario == "missing-blueprint":
        (root / "features/a/blueprint.yaml").unlink()
        (root / "features/a/spec.md").write_text("changed\n", encoding="utf-8")
    else:
        (root / "features/a/spec.md").write_text("changed\n", encoding="utf-8")
        if scenario == "multiple":
            (root / "features/b/spec.md").write_text("changed\n", encoding="utf-8")
    _git(root, "add", "-A"); _git(root, "commit", "-qm", "event")
    before = {"manual": "", "unknown-before": "unavailable", "zero-before": "0" * 40}.get(scenario, before)
    legacy = '''BEFORE="$EVENT_BEFORE"
if [ -z "$BEFORE" ] || ! git cat-file -e "$BEFORE" 2>/dev/null; then
  BEFORE=$(git rev-parse HEAD~1 2>/dev/null || git rev-parse HEAD)
fi
CHANGED=$(git diff --name-only "$BEFORE" HEAD -- 'features/*' | cut -d/ -f2 | sort -u)
for fid in $CHANGED; do
  [ -f "features/$fid/blueprint.yaml" ] && printf '%s\\n' "$fid"
done
true
'''
    old = subprocess.run(["bash", "-eo", "pipefail", "-c", legacy], cwd=root,
                         env={**os.environ, "EVENT_BEFORE": before}, text=True, capture_output=True)
    assert old.returncode == 0, old.stderr
    detection = next(s for s in _record_steps() if s.get("id") == "changed")
    new = _record_shell(detection, root, before, runtime)
    assert new.returncode == 0, new.stderr
    selected = (runtime / "ai-ops-record-features.txt").read_text(encoding="utf-8").splitlines()
    assert selected == old.stdout.splitlines()
    assert ("applicable=true" in (runtime / "output").read_text(encoding="utf-8")) == bool(selected)
    assert bool(selected) == (scenario not in ("source", "delete-feature", "missing-blueprint"))
    if scenario == "multiple":
        assert selected == ["a", "b"]


@pytest.mark.unit
@pytest.mark.parametrize("quiet_failed_parse", [False, True])
def test_recorder_first_revision_and_bad_git_are_not_green_absence(tmp_path, quiet_failed_parse):
    """Неразрешимый diff не объявляется отсутствием работы; исходный fallback сохранён."""
    root, runtime = tmp_path / "repo", tmp_path / "runtime"
    root.mkdir(); runtime.mkdir()
    _record_repo(root)
    env_extra = {}
    if quiet_failed_parse:
        # Некоторые git не печатают неразрешённый ref: старый fallback получал чистый HEAD
        # и превращал первый push в diff HEAD HEAD. Такой вариант тоже обязан быть красным.
        binaries = tmp_path / "bin"
        binaries.mkdir()
        real_git = shlex.quote(shutil.which("git"))
        spy = binaries / "git"
        spy.write_text(f'''#!/bin/sh
if [ "$1" = rev-parse ]; then
  value=$({real_git} "$@" 2>/dev/null)
  status=$?
  [ "$status" -ne 0 ] || printf '%s\\n' "$value"
  exit "$status"
fi
exec {real_git} "$@"
''', encoding="utf-8")
        spy.chmod(0o755)
        env_extra["PATH"] = str(binaries) + os.pathsep + os.environ["PATH"]
    detection = next(s for s in _record_steps() if s.get("id") == "changed")
    first = _record_shell(detection, root, "", runtime, env_extra)
    assert first.returncode != 0, first.stdout
    if (runtime / "output").exists():
        assert "applicable=false" not in (runtime / "output").read_text(encoding="utf-8")
    shutil.rmtree(root / ".git")
    broken = _record_shell(detection, root, "unavailable", runtime, env_extra)
    assert broken.returncode != 0


def _record_condition(condition, applicable, self_hosted):
    values = {"vars.CI_RUNNER_LINUX": self_hosted,
              "!vars.CI_RUNNER_LINUX": not self_hosted,
              "steps.changed.outputs.applicable == 'true'": applicable}
    terms = str(condition).removeprefix("${{").removesuffix("}}").strip().split(" && ")
    assert all(term in values for term in terms), terms
    return all(values[term] for term in terms)


@pytest.mark.unit
@pytest.mark.parametrize("self_hosted", [False, True])
def test_recorder_no_work_does_not_start_setup_install_clone_or_record(tmp_path, self_hosted):
    """Исполняем shell определения scope; каждый дальнейший шаг выключен до запуска."""
    root, runtime = tmp_path / "repo", tmp_path / "runtime"
    root.mkdir(); runtime.mkdir()
    _record_repo(root)
    (root / "src/code.py").write_text("source-only change\n", encoding="utf-8")
    _git(root, "add", "."); _git(root, "commit", "-qm", "source-only")
    steps = _record_steps()
    assert steps[1].get("id") == "changed", "определение scope должно идти сразу после checkout"
    result = _record_shell(steps[1], root, "", runtime)
    assert result.returncode == 0, result.stderr
    assert "applicable=false" in (runtime / "output").read_text(encoding="utf-8")
    for step in steps[2:]:
        assert not _record_condition(step.get("if", ""), False, self_hosted), step
    assert not (runtime / "ai-ops-kit").exists()


@pytest.mark.unit
def test_recorder_applicable_feature_reaches_real_record_step(tmp_path):
    """После раннего фильтра ровно тот же feature передаётся recorder, не просто флаг true."""
    root, runtime, binaries = tmp_path / "repo", tmp_path / "runtime", tmp_path / "bin"
    root.mkdir(); runtime.mkdir(); binaries.mkdir()
    _record_repo(root)
    (root / "features/a/spec.md").write_text("changed\n", encoding="utf-8")
    _git(root, "add", "."); _git(root, "commit", "-qm", "feature")
    steps = _record_steps()
    assert _record_shell(next(s for s in steps if s.get("id") == "changed"), root, "", runtime).returncode == 0
    recorder = next(s for s in steps if "run_report" in s.get("run", ""))
    spy, receipt = binaries / "python3", runtime / "recorded"
    spy.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(receipt))}\n", encoding="utf-8")
    spy.chmod(0o755)
    result = subprocess.run(["bash", "-eo", "pipefail", "-c", recorder["run"]], cwd=root,
                            env={**os.environ, "RUNNER_TEMP": str(runtime),
                                 "PATH": str(binaries) + os.pathsep + os.environ["PATH"]},
                            text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    assert receipt.read_text(encoding="utf-8").splitlines() == ["-m ai_ops_kit.lifecycle.run_report features/a --record"]



def _python_prerequisite_workflow(tmp_path, condition, command):
    import yaml
    steps = [{"uses": "actions/setup-python@v5", "if": "${{ !vars.CI_RUNNER_LINUX }}"}]
    if condition is not None:
        steps.append({"if": condition, "run": command})
    path = tmp_path / "prerequisite.yml"
    path.write_text(yaml.safe_dump({"jobs": {"fixture": {"steps": steps}}}), encoding="utf-8")
    return path


@pytest.mark.parametrize("condition", [
    "${{ vars.CI_RUNNER_LINUX }}",
    "${{ vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_LINUX }}",
    "${{ vars.CI_RUNNER_LINUX && steps.changed.outputs.applicable == 'true' }}",
    "${{ (vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_LINUX) && steps.reg.outputs.path != '' }}",
])
def test_python_setup_contract_accepts_positive_plain_and_grouped_runner_guards(tmp_path, condition):
    tpl = _python_prerequisite_workflow(tmp_path, condition, "python3 -c 'import sys, yaml'")
    assert tpl.is_file()
    test_python_setup_only_on_github_runners(tpl)


@pytest.mark.parametrize("condition,command,message", [
    (None, "", "предустановка не проверяется"),
    ("${{ vars.CI_RUNNER_LINUX }}", "python3 -c 'import sys'", "проверка не смотрит на pyyaml"),
    ("${{ !vars.CI_RUNNER_LINUX }}", "python3 -c 'import yaml'", "предустановка не проверяется"),
    ("${{ vars.UNRELATED }}", "python3 -c 'import yaml'", "предустановка не проверяется"),
    ("${{ (vars.CI_RUNNER_PORTABLE || true) }}", "python3 -c 'import yaml'", "предустановка не проверяется"),
    ("${{ (vars.CI_RUNNER_PORTABLE || vars.CI_RUNNER_LINUX) && false }}", "python3 -c 'import yaml'", "предустановка не проверяется"),
])
def test_python_setup_contract_rejects_missing_or_unrelated_prerequisite(tmp_path, condition, command, message):
    tpl = _python_prerequisite_workflow(tmp_path, condition, command)
    assert tpl.is_file()
    with pytest.raises(AssertionError, match=message):
        test_python_setup_only_on_github_runners(tpl)
