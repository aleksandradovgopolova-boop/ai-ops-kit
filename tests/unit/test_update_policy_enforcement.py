"""F-022: `parent.update_policy` ЧИТАЕТСЯ и исполняется.

НАХОДКА. Поле обязательно по схеме конфига дочки (`enum: [pr, manual]`), манифест объявляет
`silent_update: forbidden`, а `init` печатает владельцу вслух: «обновления — только через ваш PR».
Замер 2026-08-12: значение не читала ни одна строка кода. Найдено в поле — дочка с
`update_policy: pr` получила 3.36.4 -> 3.36.8 НА МЕСТЕ, посреди продуктовой задачи, и её
`last-update-report.json` показывал `pull_request: null`, `human_approval_required: false`.

Тот же класс, что R-31 (объявленная проверка не вызывалась), но дороже: поле ОБЯЗАТЕЛЬНОЕ — владелец
не может его не заполнить, — и обещание дано лично, на первом экране после установки.

Здесь проверяется поведение целиком, на РЕАЛЬНОЙ дочке (git init -> ai-ops init -> update), потому
что предмет находки — именно то, что происходит с рабочим деревом владельца.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]
INSTALLER = KIT / "installer" / "ai_ops.py"


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)


def _run(root, *args, timeout=600):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run([sys.executable, str(INSTALLER), *args], cwd=str(root),
                          capture_output=True, text=True, timeout=timeout, env=env)


def _policy(root, value):
    cfg = root / ".ai-ops.yaml"
    text = cfg.read_text(encoding="utf-8")
    if "update_policy:" in text:
        text = "\n".join(
            (f"  update_policy: {value}" if line.strip().startswith("update_policy:") else line)
            for line in text.splitlines()) + "\n"
    cfg.write_text(text, encoding="utf-8")


def _drop_policy(root):
    cfg = root / ".ai-ops.yaml"
    cfg.write_text("\n".join(l for l in cfg.read_text(encoding="utf-8").splitlines()
                             if not l.strip().startswith("update_policy:")) + "\n",
                   encoding="utf-8")


@pytest.fixture(scope="module")
def installed_at_older(tmp_path_factory):
    """Дочка с установленным китом и версией НИЖЕ пакета — вход, на котором update осмыслен."""
    root = tmp_path_factory.mktemp("child") / "repo"
    root.mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    _git(root, "init", "-q", "-b", "main", ".")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")

    r = _run(root, "init", ".")
    assert r.returncode == 0, f"init упал: {r.stdout[-800:]}\n{r.stderr[-800:]}"
    cfg = root / ".ai-ops.yaml"
    cfg.write_text("\n".join(
        ("  installed_version: 3.0.0" if l.strip().startswith("installed_version:") else l)
        for l in cfg.read_text(encoding="utf-8").splitlines()) + "\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "ai-ops init + понижение версии")
    return root


@pytest.fixture
def child(installed_at_older, tmp_path):
    """Своя копия установленной дочки на каждый тест: update меняет состояние."""
    dst = tmp_path / "repo"
    shutil.copytree(installed_at_older, dst)
    return dst


@pytest.fixture(scope="module")
def prepared_update_template(installed_at_older, tmp_path_factory):
    """Один реальный update для проверок одного и того же результата policy=pr."""
    root = tmp_path_factory.mktemp("prepared-update") / "repo"
    shutil.copytree(installed_at_older, root)
    _policy(root, "pr")
    before = (root / ".ai-ops.yaml").read_text(encoding="utf-8")
    result = _run(root, "update")
    assert result.returncode == 0, result.stdout + result.stderr
    return root, result, before


@pytest.fixture
def prepared_update_copy(prepared_update_template, tmp_path):
    """Независимая копия результата, включая refs/index Git и локальный отчёт."""
    root, result, before = prepared_update_template
    child = tmp_path / "prepared-update-copy"
    shutil.copytree(root, child)
    return child, result, before


def _report(root):
    return json.loads((root / ".ai" / "runtime" / "last-update-report.json").read_text(encoding="utf-8"))


def _branches(root):
    return _git(root, "branch", "--list", "ai-ops/*").stdout.split()


# ─── fail-closed: policy pr не даёт применить на месте ───────────────────────────────────────────
@pytest.mark.slow
def test_policy_pr_does_not_touch_the_working_tree(prepared_update_copy):
    """Главное обещание: при `update_policy: pr` рабочее дерево владельца остаётся как было."""
    child, r, before = prepared_update_copy

    assert r.returncode == 0, f"{r.stdout[-800:]}\n{r.stderr[-800:]}"

    assert (child / ".ai-ops.yaml").read_text(encoding="utf-8") == before, (
        "конфиг дочки изменён на месте — политика `pr` снова не исполняется")
    assert _git(child, "status", "--porcelain").stdout.strip() == "", (
        "в рабочем дереве остались изменения — silent update вернулся")
    assert _git(child, "branch", "--show-current").stdout.strip() == "main", "ветка дерева сменилась"
    assert _git(child, "worktree", "list").stdout.count("\n") == 1, (
        "временный worktree обновления не убран")


@pytest.mark.slow
def test_policy_pr_prepares_a_branch_with_the_change(prepared_update_copy):
    """Обновление не потеряно, а отложено: ветка есть и версия в ней поднята."""
    child, r, before = prepared_update_copy
    assert r.returncode == 0, r.stdout[-500:]

    branches = _branches(child)
    assert branches, f"ветка обновления не создана:\n{r.stdout[-500:]}"
    branch = branches[0]
    target = (KIT / "VERSION").read_text(encoding="utf-8").strip()
    head = _git(KIT, "rev-parse", "HEAD").stdout.strip()
    assert branch == f"ai-ops/update-v{target}-{head}", branch
    shown = _git(child, "show", f"{branch}:.ai-ops.yaml").stdout
    assert "installed_version: 3.0.0" not in shown, "в ветке осталась старая версия"


@pytest.mark.slow
def test_prepared_branch_message_names_the_security_surface(prepared_update_copy):
    """#1157: тело PR обновления говорит, что выпуск привозит по безопасности — и пустое тоже.

    Поставка в этой дочке уже совпадает с пакетом, новых адресов нет — и это сказано словом
    «ничего», а не отсутствием раздела (молчание читалось бы как «не проверяли»)."""
    child, r, before = prepared_update_copy
    assert r.returncode == 0, r.stdout[-500:]
    body = _git(child, "log", "-1", "--format=%B", _branches(child)[0]).stdout
    assert "Что этот выпуск привозит по безопасности" in body, body
    assert "ничего:" in body, body


@pytest.mark.slow
def test_prepared_branch_does_not_carry_the_backup(prepared_update_copy):
    """Дифф обязан быть ОТСМАТРИВАЕМЫМ: бэкап managed-слоя в PR не едет.

    ЗАМЕР при первой живой проверке: без правила в `.gitignore` подготовленный PR содержал 612
    файлов, из которых 609 — копия managed-слоя из `.ai/runtime/backups/`. Дифф, который нельзя
    отсмотреть, — тот же ложный green: «отревьюено» превращается в «пролистано».
    """
    child, r, before = prepared_update_copy
    assert r.returncode == 0
    branch = _branches(child)[0]
    files = _git(child, "diff", "--name-only", f"main..{branch}").stdout.split()

    assert files, "в ветке нет изменений вовсе"
    assert not [f for f in files if f.startswith(".ai/runtime/backups/")], (
        f"бэкап managed-слоя уехал в update-PR ({len(files)} файлов) — дифф не отсмотреть")
    assert len(files) < 50, f"слишком широкий дифф для обновления версии: {len(files)} файлов"


@pytest.mark.slow
def test_report_survives_and_names_the_deferral(prepared_update_copy):
    """Отчёт остаётся У ВЛАДЕЛЬЦА и называет отложенное решение.

    Вложенный прогон пишет отчёт в свой корень — временный worktree, который удаляется. Именно этот
    файл позволил найти F-022 (`pull_request: null` при `update_policy: pr`), поэтому он обязан
    выжить и сказать правду.
    """
    child, r, before = prepared_update_copy
    assert r.returncode == 0

    rep = _report(child)
    from ai_ops_kit.validation.validate_research_artifacts import check_schema
    schema = json.loads((KIT / "schemas/update-result.schema.json").read_bytes())
    assert check_schema(rep, schema) == []
    assert rep["applied_in_place"] is False
    assert rep["human_approval_required"] is True, "решение человека объявлено ненужным"
    assert rep["pull_request"], "поле pull_request снова пустое — это и была улика F-022"
    assert rep["pull_request"] == rep["deferred_to_branch"] == _branches(child)[0]
    assert rep["candidate_head"] == _git(child, "rev-parse", rep["deferred_to_branch"]).stdout.strip()
    assert rep["candidate_base"] == _git(child, "rev-parse", "HEAD").stdout.strip()
    assert _git(child, "rev-parse", rep["candidate_head"] + "^@").stdout.splitlines() == [rep["candidate_base"]]
    assert rep["update_policy"] == "pr"
    assert "Что этот выпуск привозит по безопасности" in rep["security_surface"]["text"]


@pytest.mark.slow
def test_missing_policy_is_treated_as_pr(child):
    """Отсутствие обязательного поля — не разрешение молчать.

    Конфиг без него это старая или повреждённая установка; самый мягкий вывод из самого
    подозрительного состояния был бы худшим выбором.
    """
    _drop_policy(child)
    before = (child / ".ai-ops.yaml").read_text(encoding="utf-8")
    assert _run(child, "update").returncode == 0
    assert (child / ".ai-ops.yaml").read_text(encoding="utf-8") == before
    assert _branches(child), "без политики обновление применилось молча"


@pytest.mark.slow
def test_existing_branch_is_not_silently_extended(prepared_update_copy):
    """Готовая ветка обновления — не место для дозаписи: отказ с объяснением, дерево не тронуто."""
    child, r, before = prepared_update_copy
    assert r.returncode == 0
    branch = _branches(child)[0]
    before = (child / ".ai-ops.yaml").read_text(encoding="utf-8")

    again = _run(child, "update")
    assert again.returncode != 0, "вторая подготовка прошла молча"
    assert branch in again.stdout and "уже существует" in again.stdout, again.stdout[-400:]
    assert (child / ".ai-ops.yaml").read_text(encoding="utf-8") == before


@pytest.mark.slow
def test_legacy_update_branch_does_not_block_a_new_prepare(child):
    """Занятая ветка прежнего имени не место для дозаписи и не стопор новой подготовки."""
    _policy(child, "pr")
    target = (KIT / "VERSION").read_text(encoding="utf-8").strip()
    legacy = f"ai-ops/update-v{target}"
    assert _git(child, "branch", legacy).returncode == 0
    legacy_sha = _git(child, "rev-parse", legacy).stdout.strip()
    before = (child / ".ai-ops.yaml").read_text(encoding="utf-8")

    result = _run(child, "update")
    assert result.returncode == 0, result.stdout[-500:] + result.stderr[-500:]
    head = _git(KIT, "rev-parse", "HEAD").stdout.strip()
    prepared = f"ai-ops/update-v{target}-{head}"
    assert prepared in _branches(child), _branches(child)
    assert _report(child)["deferred_to_branch"] == prepared
    assert _git(child, "rev-parse", legacy).stdout.strip() == legacy_sha, (
        "кит дописал обновление в занятую ветку прежнего имени")
    assert (child / ".ai-ops.yaml").read_text(encoding="utf-8") == before
    assert _git(child, "status", "--porcelain").stdout.strip() == ""


@pytest.mark.unit
def test_ci_template_names_update_branch_by_version_and_kit_commit():
    """Иначе два обновления одной версии снова делят одну ветку."""
    text = (KIT / "templates" / "ci" / "ai-ops-update.yml").read_text(encoding="utf-8")
    assert 'BRANCH="ai-ops/update-v$TO"' not in text
    assert text.count('BRANCH="ai-ops/update-v$TO-$KIT_SHA"') == 2
    assert text.count("needs.resolve.outputs.kit_sha") >= 2
    assert "^[0-9a-f]{40}$" in text


@pytest.mark.unit
def test_update_pr_step_refuses_without_full_kit_sha(tmp_path):
    """Без полного коммита кита ветка снова получила бы имя только по версии."""
    import yaml
    doc = yaml.safe_load((KIT / "templates" / "ci" / "ai-ops-update.yml").read_text(encoding="utf-8"))
    script = next(s for s in doc["jobs"]["update"]["steps"]
                  if s.get("name") == "Открыть PR с обновлением")["run"]
    stubs = tmp_path / "bin"
    stubs.mkdir()
    log = tmp_path / "calls.log"
    (stubs / "git").write_text('#!/bin/sh\necho "git $*" >> "$CALL_LOG"\n'
                               '[ "$1" = diff ] && exit 1\n'
                               '[ "$1" = status ] && echo " M x"\nexit 0\n', encoding="utf-8")
    (stubs / "gh").write_text('#!/bin/sh\necho "gh $*" >> "$CALL_LOG"\nexit 0\n', encoding="utf-8")
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
           "CALL_LOG": str(log), "HAS_PAT": "false", "TO": "4.19.1", "FROM": "4.19.0",
           "GH_TOKEN": "x", "KIT_SHA": "short"}
    result = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "полный SHA" in result.stdout
    calls = log.read_text(encoding="utf-8") if log.exists() else ""
    assert "checkout" not in calls and "pr create" not in calls


# ─── positive: пути, где применение на месте легитимно ───────────────────────────────────────────
@pytest.mark.slow
def test_in_place_flag_applies_in_place(child):
    """Путь CI: `--in-place` применяет как раньше и ветку не создаёт — PR открывает workflow."""
    _policy(child, "pr")
    r = _run(child, "update", "--in-place")
    assert r.returncode == 0, r.stdout[-500:]

    assert "installed_version: 3.0.0" not in (child / ".ai-ops.yaml").read_text(encoding="utf-8"), (
        "с --in-place обновление не применилось — CI-путь сломан")
    assert not _branches(child), "с --in-place кит всё равно создал ветку"
    # #1157: CI-шаблон собирает тело PR из отчёта — раздел безопасности обязан лежать в нём.
    sec = _report(child)["security_surface"]
    assert sec["status"] == "nothing" and "ничего:" in sec["text"], sec


@pytest.mark.slow
def test_policy_manual_applies_in_place(child):
    """`manual` — осознанный выбор владельца обновляться руками: применение на месте легитимно."""
    _policy(child, "manual")
    assert _run(child, "update").returncode == 0
    assert "installed_version: 3.0.0" not in (child / ".ai-ops.yaml").read_text(encoding="utf-8")
    assert not _branches(child)


# ─── шаблон CI обязан просить применение на месте явно ───────────────────────────────────────────
@pytest.mark.unit
def test_ci_template_passes_in_place():
    """Иначе workflow получил бы ветку в ветке и пустой diff.

    Проверка дешёвая, а связь неочевидная: шаблон и флаг лежат в разных файлах, и рассинхрон
    проявился бы только на живом обновлении дочки.
    """
    text = (KIT / "templates" / "ci" / "ai-ops-update.yml").read_text(encoding="utf-8")
    line = next((l for l in text.splitlines() if "ai_ops.py update" in l and not l.strip().startswith("#")), "")
    assert line, "в шаблоне нет вызова `ai_ops.py update`"
    assert "--in-place" in line, f"шаблон CI не просит применение на месте: {line.strip()}"


@pytest.mark.slow
def test_update_fixture_copy_isolation(prepared_update_copy, prepared_update_template):
    """Изменения managed/config и Git копии не меняют общий источник следующих тестов."""
    child = prepared_update_copy[0]
    source = prepared_update_template[0]
    paths = (".ai-ops.yaml", ".ai/managed/registry/agents.yaml")
    original = {rel: (source / rel).read_bytes() for rel in paths}
    source_head = _git(source, "rev-parse", "HEAD").stdout
    source_index = (source / ".git/index").read_bytes()
    for rel in paths:
        (child / rel).write_bytes(original[rel] + b"\n# copy isolation proof\n")
        assert (child / rel).read_bytes() != original[rel]
    assert _git(child, "checkout", "-qb", "fixture-isolation-proof").returncode == 0
    assert _git(child, "add", *paths).returncode == 0
    assert _git(child, "commit", "-qm", "fixture isolation proof").returncode == 0
    assert _git(child, "rev-parse", "HEAD").stdout != source_head
    assert {rel: (source / rel).read_bytes() for rel in paths} == original
    assert _git(source, "rev-parse", "HEAD").stdout == source_head
    assert (source / ".git/index").read_bytes() == source_index
    assert not _git(source, "branch", "--list", "fixture-isolation-proof").stdout.strip()


@pytest.mark.slow
def test_deferred_update_keeps_owner_driver_and_personal_prompts(child, tmp_path, monkeypatch):
    cfg = child / ".git/config"
    for key in ("name", "driver"):
        assert _git(child, "config", f"merge.ai-ops-plan.{key}", "owner-value").returncode == 0
    config_before = cfg.read_bytes()
    shared = tmp_path / "owner-home"
    prompts = shared / "prompts"
    prompts.mkdir(parents=True)
    names = sorted((child / ".ai/generated/codex/prompts").glob("*.md"))
    assert names
    personal = prompts / names[0].name
    personal.write_bytes(b"owner prompt\r\n")
    monkeypatch.setenv("CODEX_HOME", str(shared))
    result = _run(child, "update")
    assert result.returncode == 0, result.stdout[-1000:]
    branch, = _branches(child)
    version = _git(child, "show", f"{branch}:.ai/managed/VERSION").stdout.strip()
    assert version == (KIT / "VERSION").read_text(encoding="utf-8").strip()
    report = _report(child)
    assert cfg.read_bytes() == config_before
    assert [(p.name, p.read_bytes()) for p in prompts.iterdir()] == [(personal.name, b"owner prompt\r\n")]
    assert report["plan_merge_driver"] == "deferred"
    assert report["commands_installed"]["codex_generated"] > 0 and report["commands_installed"]["codex_prompts"] == 0


@pytest.mark.slow
def test_explicit_update_finishes_host_commands_after_branch_merge(prepared_update_copy, tmp_path, monkeypatch):
    child, _, _ = prepared_update_copy
    branch, = _branches(child)
    assert _git(child, "merge", "--ff-only", branch).returncode == 0
    host = tmp_path / "profile"
    prompts = host / "prompts"
    prompts.mkdir(parents=True)
    monkeypatch.setenv("CODEX_HOME", str(host))
    owner = prompts / "personal.md"
    owner.write_bytes(b"owner data")
    generated = child / ".ai/generated/codex/prompts"
    expected = (generated / "ai-run.md").read_bytes()
    (generated / "unlisted.md").write_bytes(b"outside declared command surface")
    result = _run(child, "update", "--in-place")
    assert result.returncode == 0, result.stdout[-1000:]
    assert (prompts / "ai-run.md").read_bytes() == expected
    assert not (prompts / "unlisted.md").exists() and owner.read_bytes() == b"owner data"
    assert _report(child)["commands_installed"]["codex_prompts"] > 0
    before_retry = (prompts / "ai-run.md").stat().st_mtime_ns
    assert _run(child, "update", "--in-place").returncode == 0
    assert (prompts / "ai-run.md").stat().st_mtime_ns == before_retry


@pytest.mark.slow
def test_host_prompt_directory_collision_rolls_back(prepared_update_copy, tmp_path, monkeypatch):
    child, _, _ = prepared_update_copy
    branch, = _branches(child)
    assert _git(child, "merge", "--ff-only", branch).returncode == 0
    home = tmp_path / "owner-profile"
    directory = home / "prompts/ai-run.md"
    directory.mkdir(parents=True)
    owner_file = directory / "original"
    owner_file.write_bytes(b"owner content")
    monkeypatch.setenv("CODEX_HOME", str(home))
    result = _run(child, "update", "--in-place")
    assert result.returncode == 1
    from ai_ops_kit.validation.validate_research_artifacts import check_schema
    report = _report(child)
    assert report["status"] == "rolled_back"
    assert check_schema(report, json.loads((KIT / "schemas/update-result.schema.json").read_bytes())) == []
    assert sorted((p.relative_to(home).as_posix() for p in home.rglob("*") if p.is_file())) == ["prompts/ai-run.md/original"]
    assert owner_file.read_bytes() == b"owner content"
