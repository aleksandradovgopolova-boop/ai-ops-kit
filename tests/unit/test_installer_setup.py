#!/usr/bin/env python3
"""`ai-ops setup <dir>` — единая установка вместо ручной цепочки init→doctor→onboard→bootstrap→
model --flow.

ЧТО ДОКАЗЫВАЕТСЯ (поведение, а не код возврата):
  1. на чистом git-репо `setup .` РЕАЛЬНО готовит managed-зону, детектит стек
     (`.ai/repository-profile.yaml`) и пишет черновики bootstrap;
  2. финальный экран ЧЕСТНО называет «осталось от тебя» — плейсхолдеры `.ai-ops.yaml`
     (провайдеры/имя проекта) не выдаются за заполненный конфиг;
  3. на НЕ-git каталоге — объяснимый отказ про `git init`, rc 2 (без сырого трейсбека);
  4. повторный `setup` идемпотентен: на уже установленном ките не падает;
  5. `setup` доводит до первого часа: проверяет целостность (doctor) и показывает первый час
     (`model --flow`), а не обрывается на форме вопросов (issue #612).

Общая инфраструктура — `_installer_helpers.py`; `setup` гоняется РЕАЛЬНЫМ подпроцессом
(`_run_cli`), как это делает пользователь: только так виден трейсбек, который in-process вызов
проглотил бы.
"""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest

from _installer_helpers import _git, _make_child_repo, _run_cli

# Модуль поднимает реальные установки кита (подпроцессы + копирование дерева) — 20–40 c на
# CI, то есть slow по определению маркера (pytest.ini). Снят с шарда `fast` под `--dist loadfile`
# в slow-шарды selftests, где есть запас; на КАЖДОМ PR по-прежнему выполняется. Issue #465.
pytestmark = [pytest.mark.unit, pytest.mark.slow]

KIT = Path(__file__).resolve().parents[2]
INSTALLER = KIT / "installer" / "ai_ops.py"


def _preview_snapshot(root):
    """Содержимое/режим/тип, включая индекс и refs; atime от чтения не является записью."""
    import hashlib
    import stat
    result = {}
    for path in [root, *sorted(root.rglob("*"))]:
        info = path.lstat()
        payload = (str(path.readlink()) if path.is_symlink() else
                   hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
        result[str(path.relative_to(root))] = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), payload)
    return result


@pytest.mark.parametrize("flags", [(), ("--minimal",)])
def test_setup_dry_run_preserves_fresh_dirty_git_repository(tmp_path, flags):
    import os
    import subprocess
    child = _make_child_repo(tmp_path / "проект с пробелами")
    (child / "src/calc.py").write_bytes(b"# owner staged edit\n")
    assert _git(child, "add", "src/calc.py").returncode == 0
    (child / "notes.txt").write_bytes(b"untracked owner data\n")
    external = tmp_path / "external"
    external.mkdir()
    (external / "keep.txt").write_bytes(b"owner outside target\n")
    private_config = external / "gitconfig"
    assert _git(child, "config", "--file", str(private_config), "trace2.perfTarget",
                str(external / "config-trace.log")).returncode == 0
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_TRACE", "GIT_REDIRECT_"))}
    env.update(PYTHONDONTWRITEBYTECODE="1", CODEX_HOME=str(external),
               GIT_TRACE=str(external / "trace.log"), GIT_TRACE2_EVENT=str(external / "events.log"),
               GIT_REDIRECT_STDERR=str(external / "redirect.log"), GIT_CONFIG_GLOBAL=str(private_config))
    # Контроль: эти настройки действительно пишут trace. Только private fixture, не global пользователя.
    control = subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=child, env=env,
                             capture_output=True, timeout=5)
    assert control.returncode == 0
    for name in ("trace.log", "events.log", "config-trace.log"):
        assert (external / name).is_file(), f"нет контрольного trace {name}"
    for name in ("trace.log", "events.log", "config-trace.log", "redirect.log"):
        (external / name).unlink(missing_ok=True)
    before, outside = _preview_snapshot(child), _preview_snapshot(external)
    result = _run_cli(child, "setup", ".", "--dry-run", *flags, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _preview_snapshot(child) == before
    assert _preview_snapshot(external) == outside
    assert "предпросмотр" in result.stdout.lower()
    assert "не запуск" in result.stdout.lower()


def test_setup_dry_run_preserves_existing_partial_installation(tmp_path):
    import os
    child = _make_child_repo(tmp_path / "child")
    (child / ".ai/managed").mkdir(parents=True)
    (child / ".ai/managed/owner.txt").write_bytes(b"partial install must stay unchanged")
    (child / ".ai-ops.yaml").write_bytes(b"install_profile: minimal\n")
    before = _preview_snapshot(child)
    result = _run_cli(child, "setup", ".", "--dry-run",
                      env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", CODEX_HOME=str(tmp_path / "codex")))
    assert result.returncode == 0, result.stdout + result.stderr
    assert _preview_snapshot(child) == before
    assert not (tmp_path / "codex").exists()


@pytest.mark.parametrize("interrupted", [False, True])
def test_setup_preview_timeout_or_cancel_reaps_actual_worker(tmp_path, monkeypatch, interrupted):
    import subprocess
    import sys
    import time
    _load_installer()._setup_ops()  # Штатный ленивый sibling-loader.
    import setup_run
    child = _make_child_repo(tmp_path / "child")
    marker = tmp_path / "worker-started"
    script = f"from pathlib import Path; import time; Path({str(marker)!r}).touch(); time.sleep(30)"
    real_popen, workers = subprocess.Popen, []

    def spawn(argv, **kwargs):
        assert Path(argv[0]).is_absolute()
        assert argv[1:] == ["rev-parse", "--is-inside-work-tree"]
        process = real_popen([sys.executable, "-c", script], **kwargs)
        workers.append(process)
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert marker.exists(), "реальный процесс не начал работу"
        if interrupted:
            def cancel(**kwargs):
                raise KeyboardInterrupt
            process.communicate = cancel
        return process

    before = _preview_snapshot(child)
    monkeypatch.setattr(setup_run.subprocess, "Popen", spawn)
    previous_handler = setup_run.signal.getsignal(setup_run.signal.SIGTERM)
    started = time.monotonic()
    try:
        assert setup_run.preview_setup(child, timeout=0.15) == 1
        assert marker.exists() and len(workers) == 1
        assert workers[0].poll() is not None, "свой worker остался работать"
        assert time.monotonic() - started < 4
        assert _preview_snapshot(child) == before
        assert setup_run.signal.getsignal(setup_run.signal.SIGTERM) == previous_handler
    finally:
        for process in workers:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)


def _load_installer():
    """Импортировать installer/ai_ops.py как модуль (он не пакет — грузим по пути)."""
    spec = importlib.util.spec_from_file_location("installer_ai_ops_setup_under_test", INSTALLER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def setup_template(tmp_path_factory):
    """Один реальный setup для проверок одинакового результата свежей установки."""
    root = _make_child_repo(tmp_path_factory.mktemp("setup-template") / "child")
    result = _run_cli(root, "setup", ".")
    assert result.returncode == 0, result.stdout + result.stderr
    return root, result


@pytest.fixture
def setup_copy(setup_template, tmp_path):
    """Копируем и рабочее дерево, и Git; вывод относится к реальному запуску шаблона."""
    root, result = setup_template
    child = tmp_path / "setup-copy"
    shutil.copytree(root, child)
    return child, result


def test_setup_prepares_managed_zone_detects_stack_and_bootstraps(setup_copy):
    """(1) Одна команда проходит цепочку: managed-зона + профиль стека + черновики bootstrap."""
    child, r = setup_copy
    assert r.returncode == 0, f"setup упал: rc={r.returncode}\n{r.stdout}\n{r.stderr}"
    # managed-зона на месте — установка состоялась
    assert (child / ".ai" / "managed").is_dir(), "managed-зона не создана"
    # onboard отработал ПОДПРОЦЕССОМ из managed — профиль стека записан
    assert (child / ".ai" / "repository-profile.yaml").is_file(), \
        "onboard не отработал: нет .ai/repository-profile.yaml"
    # bootstrap с --apply написал черновики направления/плана (артефакты контура планирования)
    prof_gaps = _run_cli(child, "doctor")
    assert "планирование" in prof_gaps.stdout, "doctor не видит контур планирования после setup"


def test_setup_names_what_is_left_to_the_human(setup_copy):
    """(2) Финал перечисляет «осталось от тебя» — незаполненный конфиг НЕ выдан за готовый."""
    child, r = setup_copy
    assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    out = r.stdout
    assert "Осталось от тебя" in out, "нет раздела «осталось от тебя» — остаток спрятан"
    # Плейсхолдеры .ai-ops.yaml (провайдеры/имя проекта) названы конкретно, а не общими словами.
    assert ".ai-ops.yaml" in out and (
        "провайдер" in out.lower() or "заготовк" in out.lower()), \
        "остаток конфига не назван — незаполненный .ai-ops.yaml выдан за готовый"
    # Коммит служебных файлов теперь делает САМ setup — он не должен оставаться «за человеком».
    assert "это делает человек" not in out, \
        "коммит всё ещё свален на человека, хотя setup фиксирует свои файлы сам"


def test_setup_reaches_first_hour_via_doctor_and_flow(setup_copy):
    """(5) `setup` доводит до первого часа: называет шаг проверки целостности (doctor) и шаг первого
    часа (model --flow), а не останавливается на подготовке формы вопросов (issue #612)."""
    child, r = setup_copy
    assert r.returncode == 0, f"setup упал: rc={r.returncode}\n{r.stdout}\n{r.stderr}"
    out = r.stdout
    assert "doctor" in out.lower(), "setup не проверяет целостность установки (нет шага doctor)"
    assert "первый час" in out.lower() and "model --flow" in out.lower(), \
        "setup не доводит до первого часа (нет шага model --flow)"
    # Первый час должен оставить форму ответов: `--flow` — надмножество обычного `model`, иначе
    # остаток «ответь на вопросы» не на что опереть. Минимальный репо даёт продуктовые вопросы.
    assert (child / ".ai" / "project" / "onboarding-answers.yaml").is_file(), \
        "первый час не оставил форму ответов — где человеку отвечать?"


def test_setup_on_non_git_dir_refuses_with_git_init_hint(tmp_path):
    """(3) Не-git каталог — честный отказ про `git init`, rc 2, без сырого трейсбека."""
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "file.txt").write_text("x\n", encoding="utf-8")
    r = _run_cli(plain, "setup", ".")
    assert r.returncode == 2, f"ожидался rc 2 на не-git, получен {r.returncode}\n{r.stdout}"
    assert "git init" in r.stdout, "отказ не подсказывает `git init`"
    assert "Traceback" not in r.stdout and "Traceback" not in r.stderr, \
        "не-git должен отказывать объяснимо, а не трейсбеком"
    # managed-зону в не-git каталоге не создаём
    assert not (plain / ".ai" / "managed").exists(), "в не-git каталоге не должно быть установки"


def test_setup_is_idempotent_on_already_installed(setup_copy):
    """(4) Повторный `setup` на уже установленном ките не падает (можно перезапускать)."""
    child, first = setup_copy
    assert first.returncode == 0, f"первый setup упал: {first.stdout}\n{first.stderr}"
    second = _run_cli(child, "setup", ".")
    assert second.returncode == 0, f"повторный setup упал: {second.stdout}\n{second.stderr}"
    # Идемпотентность названа человеку, а не молча проглочена.
    assert "уже была" in second.stdout or "перезапус" in second.stdout.lower(), \
        "повторный запуск не отмечен как идемпотентный"
    assert (child / ".ai" / "managed").is_dir()


def test_remaining_names_config_placeholders_in_process(setup_copy):
    """`_setup_remaining` называет незаполненный конфиг остатком — на свежей установке (in-process).

    Прямой вызов функции установщика: остаток «от человека» вычисляется из валидатора конфига, а
    не из общих слов, и заготовки `.ai-ops.yaml` НЕ выдаются за заполненный конфиг.
    """
    child, r = setup_copy
    assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    # Установка теперь сама выводит имя проекта из репозитория (#1205); заготовку ставим руками —
    # предмет теста в том, что кит её ЗАМЕЧАЕТ, а не в том, что установка её оставляет.
    import re as _re
    _cfg = child / ".ai-ops.yaml"
    _cfg.write_text(_re.sub(r"(?m)^(  name:\s*).*$", r"\g<1><project-name>",
                            _cfg.read_text(encoding="utf-8"), count=1), encoding="utf-8")
    installer = _load_installer()
    remaining = installer._setup_ops()._setup_remaining(child)
    joined = "\n".join(remaining)
    assert ".ai-ops.yaml" in joined, "остаток не называет конфиг с плейсхолдерами"
    # Коммит служебных файлов setup делает сам — его больше НЕТ в остатке «за человеком».
    assert not any("коммит" in item.lower() for item in remaining), \
        "коммит остался в остатке, хотя его теперь делает setup"


def test_remaining_depends_on_first_hour_stage_in_process(setup_copy):
    """`_setup_remaining` спрашивает ответы ПО СТАДИИ первого часа, а не по наличию формы.

    ready — вопросов не остаётся; needs_answers — просит ответить и перечисляет блокирующие;
    blocked_understanding — честно говорит, что репозиторий пока не читается."""
    child, r = setup_copy
    assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    setup_ops = _load_installer()._setup_ops()

    ready = {"kind": "first-hour", "stage": "ready",
             "next": {"next_best": {"id": "W1", "title": "нарезать монолит"}}}
    r_ready = setup_ops._setup_remaining(child, ready)
    assert not any("продуктовые вопросы" in x for x in r_ready), \
        "при stage=ready кит всё ещё просит ответить на вопросы — фактов же хватило"

    needs = {"kind": "first-hour", "stage": "needs_answers",
             "blocking_questions": [{"id": "primary_user", "ask": "кто главный пользователь?"}]}
    r_needs = setup_ops._setup_remaining(child, needs)
    assert any("продуктовые вопросы" in x for x in r_needs), "needs_answers не просит ответить"
    assert any("primary_user" in x for x in r_needs), "не перечислен блокирующий вопрос по id"

    blocked = {"kind": "first-hour", "stage": "blocked_understanding"}
    r_blocked = setup_ops._setup_remaining(child, blocked)
    assert any("не читается" in x for x in r_blocked), \
        "blocked_understanding не сказал честно, что репозиторий пока не читается"


def test_first_hour_done_lines_names_first_work_at_ready():
    """При stage=ready блок «сделано» называет первую работу человеческим языком."""
    setup_ops = _load_installer()._setup_ops()
    ready = {"kind": "first-hour", "stage": "ready",
             "next": {"next_best": {"id": "W1", "title": "нарезать монолит installer"}}}
    lines = setup_ops._first_hour_done_lines(ready)
    joined = "\n".join(lines)
    assert "направление и план собраны" in joined, "не сказано, что первый час пройден"
    assert "нарезать монолит installer" in joined, "не названа первая работа"
    assert any("Дальше имеет смысл взять" in x for x in lines), "первая работа названа не по-человечески"
    # needs_answers первую работу НЕ называет (её ещё нет).
    needs = {"kind": "first-hour", "stage": "needs_answers", "blocking_questions": []}
    assert not any("Дальше имеет смысл взять" in x for x in setup_ops._first_hour_done_lines(needs))


def test_first_result_lead_leads_with_result_per_stage(tmp_path):
    """`_first_result_lead` ВЕДЁТ первым результатом, а не строкой «установлено» (issue #1140).

    Прямой вызов: ready называет первую работу; needs_answers зовёт ответить без правки YAML;
    blocked честно говорит, что результата пока нет; неразобранный первый час не выдаёт
    «установлено» за результат. Строку про файл показывает, только если файл реально есть."""
    setup_ops = _load_installer()._setup_ops()

    ready = {"kind": "first-hour", "stage": "ready",
             "next": {"next_best": {"id": "W1", "title": "нарезать монолит"}}}
    lead_ready = "\n".join(setup_ops._first_result_lead(tmp_path, ready))
    assert "Первый результат" in lead_ready
    assert "нарезать монолит" in lead_ready
    # Результат назван ПРОТИВОПОСТАВЛЕНИЕМ «установлено», а не выдан за него.
    assert "не «кит установлен»" in lead_ready
    assert "AI Ops установлен одной командой" not in lead_ready
    # Файла ещё нет — ссылку на него не показываем (не обещаем несуществующее).
    assert "first-result.md" not in lead_ready

    # Создаём файл результата — тогда ссылка на него появляется.
    (tmp_path / ".ai" / "generated").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".ai" / "generated" / "first-result.md").write_text("x\n", encoding="utf-8")
    lead_with_file = "\n".join(setup_ops._first_result_lead(tmp_path, ready))
    assert ".ai/generated/first-result.md" in lead_with_file

    needs = {"kind": "first-hour", "stage": "needs_answers", "blocking_questions": []}
    lead_needs = "\n".join(setup_ops._first_result_lead(tmp_path, needs))
    assert "Первый результат" in lead_needs
    assert "--answer" in lead_needs and "YAML" in lead_needs

    blocked = {"kind": "first-hour", "stage": "blocked_understanding"}
    lead_blocked = "\n".join(setup_ops._first_result_lead(tmp_path, blocked))
    assert "первого результата пока нет" in lead_blocked.lower()

    # Первый час не разобрался (None / старый managed) — «установлено» за результат не выдаём.
    lead_none = "\n".join(setup_ops._first_result_lead(tmp_path, None))
    assert "вручную" in lead_none and "model --flow --apply" in lead_none


def test_first_result_lead_names_project_state_right_under_the_header(tmp_path):
    """(#1200) Итог «в каком состоянии проект» стоит сразу под заголовком экрана; нет итога — нет строки."""
    setup_ops = _load_installer()._setup_ops()
    ready = {"kind": "first-hour", "stage": "ready",
             "health": {"verdict": "По коду и безопасности проект в порядке — срочно править нечего."}}
    lead = setup_ops._first_result_lead(tmp_path, ready)
    assert lead[1] == "Состояние проекта: По коду и безопасности проект в порядке — срочно править нечего."
    assert not any("Состояние проекта" in x
                   for x in setup_ops._first_result_lead(tmp_path, {"kind": "first-hour", "stage": "ready"}))


def test_setup_leaves_first_result_artifact_and_leads_with_it(setup_copy):
    """(issue #1140) Конец установки — первый РЕЗУЛЬТАТ: setup оставляет открываемый файл
    `.ai/generated/first-result.md` и ведёт им экран, а не строкой «AI Ops установлен»."""
    child, r = setup_copy
    assert r.returncode == 0, f"setup упал: {r.stdout}\n{r.stderr}"
    out = r.stdout
    # Файл первого результата создан и его можно открыть.
    artifact = child / ".ai" / "generated" / "first-result.md"
    assert artifact.is_file(), "setup не оставил файл первого результата .ai/generated/first-result.md"
    assert "Первый результат" in artifact.read_text(encoding="utf-8")
    # Экран ВЕДЁТ первым результатом и ссылается на файл — а не старой строкой «установлен одной…».
    assert "Первый результат" in out, "финальный экран не ведёт первым результатом"
    assert ".ai/generated/first-result.md" in out, "экран не показывает, где лежит первый результат"
    assert "AI Ops установлен одной командой" not in out, \
        "экран всё ещё ведёт строкой «установлено», а не результатом"


def test_setup_names_blocking_questions_at_needs_answers(setup_copy):
    """(needs_answers, подпроцесс) минимальный репозиторий даёт вопросы: экран просит ответить и
    перечисляет блокирующие с их id — человек видит, чего именно не хватает."""
    child, r = setup_copy
    assert r.returncode == 0, f"setup упал: {r.stdout}\n{r.stderr}"
    out = r.stdout
    assert "продуктовые вопросы" in out, "не попросил ответить на продуктовые вопросы"
    # Блокирующие вопросы перечислены с id в [скобках] под пунктом остатка.
    import re as _re
    assert _re.search(r"—\s*\[[a-z_]+\]", out), \
        f"блокирующие вопросы не перечислены с id:\n{out[-800:]}"


def test_setup_commits_only_kit_files_not_foreign(child):
    """(C) setup фиксирует ТОЛЬКО пути кита; посторонний файл рабочего дерева остаётся не тронут.

    Кладём посторонний файл ДО установки и проверяем, что после setup он остался незакоммиченным
    (untracked), а служебные файлы кита (`.ai-ops.yaml`) — закоммичены."""
    foreign = child / "MY-OWN-NOTES.txt"
    foreign.write_text("личные заметки пользователя\n", encoding="utf-8")
    r = _run_cli(child, "setup", ".")
    assert r.returncode == 0, f"setup упал: {r.stdout}\n{r.stderr}"
    # Экран называет фиксацию как СДЕЛАННОЕ.
    assert "закоммичены" in r.stdout, f"не сказано, что setup зафиксировал свои файлы:\n{r.stdout[-600:]}"
    # Служебные файлы кита — под контролем git (закоммичены).
    tracked = _git(child, "ls-files").stdout.splitlines()
    assert ".ai-ops.yaml" in tracked, "setup не зафиксировал .ai-ops.yaml"
    assert any(t.startswith(".ai/") for t in tracked), "setup не зафиксировал .ai/"
    # Посторонний файл НЕ закоммичен: git его не отслеживает.
    assert "MY-OWN-NOTES.txt" not in tracked, \
        "setup закоммитил посторонний файл пользователя — граница фиксации нарушена"
    status = _git(child, "status", "--porcelain", "MY-OWN-NOTES.txt").stdout
    assert status.strip().startswith("??"), \
        f"посторонний файл должен остаться нетронутым (untracked), а статус: {status!r}"


# ── #1205: имя проекта выводится из репозитория, а не остаётся заготовкой ─────────────────────────


def _bare_repo(tmp_path, name="work"):
    import subprocess
    root = tmp_path / name
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def test_project_name_from_origin_remote(tmp_path):
    import subprocess
    setup_ops = _load_installer()._setup_ops()
    root = _bare_repo(tmp_path)
    (root / "package.json").write_text('{"name": "niti-init"}', encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "remote", "add", "origin",
                    "https://github.com/acme/niti.git"], check=True)
    assert setup_ops._project_name(root) == "niti"          # remote однозначнее манифеста


def test_project_name_from_manifest_without_remote(tmp_path):
    setup_ops = _load_installer()._setup_ops()
    root = _bare_repo(tmp_path)
    (root / "pyproject.toml").write_text('[project]\nname = "okoshko"\n', encoding="utf-8")
    assert setup_ops._project_name(root) == "okoshko"
    root2 = _bare_repo(tmp_path, "other")
    (root2 / "package.json").write_text('{"name": "@acme/web-app"}', encoding="utf-8")
    assert setup_ops._project_name(root2) == "web-app"      # scope пакета — не имя проекта


def test_project_name_falls_back_to_the_main_repo_dir(tmp_path):
    setup_ops = _load_installer()._setup_ops()
    root = _bare_repo(tmp_path, "shop")
    assert setup_ops._project_name(root) == "shop"


def test_project_name_is_none_when_nothing_fits(tmp_path):
    """Ничего пригодного -> None: заготовка остаётся, имя не выдумывается."""
    setup_ops = _load_installer()._setup_ops()
    root = tmp_path / "Мой проект"
    root.mkdir()
    assert setup_ops._project_name(root) is None


def test_setup_journals_real_steps_and_excludes_logs_from_commit(setup_template):
    """Положительный путь и доказательство: setup создал файлы, журнал остался локальным."""
    import json
    child, result = setup_template
    assert result.returncode == 0, result.stdout + result.stderr
    assert (child / ".ai/managed/.checksums.json").is_file()
    journals = list((child / ".ai/runtime/setup").glob("*/events.jsonl"))
    assert len(journals) == 1
    rows = [json.loads(line) for line in journals[0].read_text(encoding="utf-8").splitlines()]
    completed = [row["step"] for row in rows if row["event"] == "step_finished"]
    assert completed[:7] == ["preflight", "source", "init", "doctor", "onboard", "bootstrap", "model"]
    assert rows[-1]["status"] == "completed"
    assert journals[0].as_posix() in result.stdout or str(journals[0]) in result.stdout   # путь в родном виде ОС
    tracked = _git(child, "ls-files", ".ai/runtime/setup").stdout
    assert tracked == ""
    assert _git(child, "check-ignore", str(journals[0])).returncode == 0


def test_setup_short_budget_stops_with_journal_and_nonzero_result(child):
    """Fail-closed: исчерпанный бюджет не начинает установку и не объявляет готовность."""
    import json
    result = _run_cli(child, "setup", ".", "--timeout-seconds", "0.000001")
    assert result.returncode == 1, result.stdout + result.stderr
    assert not (child / ".ai/managed").exists()
    journals = list((child / ".ai/runtime/setup").glob("*/events.jsonl"))
    assert len(journals) == 1
    rows = [json.loads(line) for line in journals[0].read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["status"] == "timeout"
    assert "Вывод сохранён" in result.stdout


@pytest.mark.parametrize("budget", ["0", "-1", "nan", "inf", "words"])
def test_setup_invalid_budget_refuses_before_writing_files(child, budget):
    result = _run_cli(child, "setup", ".", "--timeout-seconds", budget)
    assert result.returncode == 2
    assert not (child / ".ai").exists()


def test_setup_refuses_damaged_installation_before_onboarding(installed_copy):
    """Реальная порча managed доказана до проверки: doctor обязан остановить продолжение."""
    import json
    child = installed_copy
    target = child / ".ai/managed/registry/agents.yaml"
    original = target.read_text(encoding="utf-8")
    target.write_text(original + "\n# changed after installation\n", encoding="utf-8", newline="\n")
    assert target.read_text(encoding="utf-8") != original
    result = _run_cli(child, "setup", ".")
    assert result.returncode == 1, result.stdout + result.stderr
    journal = next((child / ".ai/runtime/setup").glob("*/events.jsonl"))
    rows = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    started = [row["step"] for row in rows if row["event"] == "step_started"]
    assert "doctor" in started
    assert "onboard" not in started and "git-commit" not in started
    assert rows[-1]["status"] == "failed"


def test_setup_old_gitignore_does_not_commit_attempt_logs(setup_copy):
    child, result = setup_copy
    assert result.returncode == 0, result.stdout + result.stderr
    ignore = child / ".gitignore"
    ignore.write_text(ignore.read_text(encoding="utf-8").replace(".ai/runtime/setup/\n", ""),
                      encoding="utf-8", newline="\n")
    result = _run_cli(child, "setup", ".")
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(list((child / ".ai/runtime/setup").glob("*/events.jsonl"))) == 2
    assert _git(child, "ls-files", ".ai/runtime/setup").stdout == ""


@pytest.mark.slow
def test_setup_fixture_copy_isolation(setup_copy, setup_template):
    """Изменения managed/config и Git копии не меняют общий источник следующих тестов."""
    child = setup_copy[0]
    source = setup_template[0]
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
