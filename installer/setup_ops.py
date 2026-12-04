"""Команды установки: `init` (новый child) и `setup` (единая установка init→onboard→bootstrap→
model). Вынесено из `installer/ai_ops.py`.

Замкнутая группа: `cmd_init`/`cmd_setup` (зовутся из диспетчера `main`) и их приватные хелперы
(`_onboarding_summary`, `_setup_summary`/`_setup_remaining`, `_run_managed_intent`). Обе команды
запускаются из ПОЛНОГО клона кита (не из одинокой копии), поэтому ленивый импорт сателлита безопасен.

Монолит `ai_ops.py` стоит на потолке module-size — держим его ниже, вынося когезивные кластеры в
сателлиты (тот же приём, что `doctor`/`aux_commands`/`update_ops`/`selftest_ops`). `installer/` — НЕ
пакет; модуль грузится по sibling-пути. Общие с ядром функции и глобалы (`deliver_assets`,
`managed_set`, `materialize_runtime`, `_assets_report_line`, `write_provenance`, `PKG`/`AI_DIR`, …)
остаются в `ai_ops` и читаются через `_ao()`. Загрузчик `ai_ops._setup_ops()` кладёт сюда ЖИВЫЕ
глобалы работающего экземпляра установщика (`_AO_NS`).
"""
from __future__ import annotations

from functools import wraps
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

_HERE = Path(__file__).resolve()

# Живые глобалы установщика; проставляет `ai_ops._setup_ops()`. None -> прямой вызов (fallback).
_AO_NS = None


class _AoView:
    """Атрибутный доступ к namespace-словарю установщика (`ai_ops.__dict__`)."""
    __slots__ = ("_d",)

    def __init__(self, d):
        object.__setattr__(self, "_d", d)

    def __getattr__(self, name):
        try:
            return self._d[name]
        except KeyError:
            raise AttributeError(name) from None

    def __setattr__(self, name, value):
        # cmd_init временно подменяет глобалы установщика (AI_DIR/MANAGED), чтобы посеять артефакты в
        # целевой корень и восстановить их; присваивание пишет прямо в живой namespace установщика.
        self._d[name] = value


def _ao():
    """Доступ к модулю установщика (его глобалы и мелкие хелперы). См. модульный docstring."""
    if _AO_NS is not None:
        return _AoView(_AO_NS)
    if str(_HERE.parent) not in sys.path:
        sys.path.insert(0, str(_HERE.parent))
    import ai_ops
    return ai_ops


def _core():
    """Хаб общих функций установщика (installer/core.py) через живой экземпляр ai_ops."""
    return _ao()._core()


def _with_init_lock(command):
    @wraps(command)
    def run(target_dir, *, profile=None):
        from stack_profiles import install_lock, verify_new_install
        root = Path(target_dir).resolve()
        if not root.is_dir():
            return command(target_dir, profile=profile)
        try:
            with install_lock(root):
                if profile is not None:
                    verify_new_install(root, _ao().PKG, _core().manifest(), profile[1])
                return command(target_dir, profile=profile)
        except BlockingIOError:
            print("ОШИБКА: другая операция меняет установку в этом проекте")
            return 2
    return run


INIT_ALREADY_INSTALLED = 3


@_with_init_lock
def cmd_init(target_dir, *, profile=None):
    """Установка в новый child (для второго пилота)."""
    root = Path(target_dir).resolve()
    # Кит ставится ТОЛЬКО в git-репозиторий: движок изолирует прогон в worktree, фиксирует
    # коммит и собирает evidence на точном SHA. Без git установка была бы ложным зелёным —
    # `init` отчитался бы успехом, а `run` упал бы позже и невнятно.
    if not root.is_dir():
        print(f"ОШИБКА: каталога {root} нет — создайте его и инициализируйте git (git init).")
        return 2
    if not _core()._is_git_worktree(root):
        print(f"ОШИБКА: {root} — не git-репозиторий (или git недоступен). Кит ставится в "
              f"git-репозиторий: движок работает через worktree/коммит и собирает evidence "
              f"на точном SHA. Выполните `git init` (и первый коммит), затем повторите init.")
        return 2
    ai = root / ".ai"
    # #1634: отметка «установка идёт» снимается только в конце. Осталась — прошлый init прерван, и
    # повтор ДОВОДИТ установку, а не отвечает «уже установлено». Код 3 — «уже установлено»: 1 даёт
    # и любое необработанное исключение Python, и setup путал сбой init с успехом.
    marker = ai / "runtime" / "install-in-progress"
    if (ai / "managed").exists() and not marker.is_file():
        print(f"{ai} уже существует — используйте update."); return INIT_ALREADY_INSTALLED
    if marker.is_file():
        print("предыдущая установка прервана — довожу её.")
    for zone in ("managed", "project", "custom", "generated", "runtime"):
        (ai / zone).mkdir(parents=True, exist_ok=True)
    marker.write_text("init начат; снимается в конце установки\n", encoding="utf-8", newline="\n")
    _core().ensure_zone_markers(root)
    for src, rel in _core().managed_set():
        dst = ai / "managed" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        _core().copy_managed_file(src, dst, rel)
    # checksums/provenance в целевом корне
    saved = _ao().MANAGED
    _ao().MANAGED = ai / "managed"
    n = _core().write_checksums(_ao().MANAGED)
    _core().write_provenance(_core().pkg_version(), _ao().MANAGED, note="Initial install by ai-ops init.")
    # v3.35.1: back-fill обязательного контекста делает и `init`, а не только `update`. Прежде свежая
    # установка ОСТАВЛЯЛА ЗА СОБОЙ известный пробел (`✗ нет в оверлее: ProductStatus.md, now.md`),
    # который закрывал лишь следующий `update` — а вердикт doctor его игнорировал и печатал `OK`.
    # Как только вердикт стал следовать за худшей строкой, стало видно: пробел был настоящий, просто
    # про него молчали. Ставить кит и сразу иметь замечание — плохой первый экран.
    _saved_ai = _ao().AI_DIR
    _ao().AI_DIR = ai
    try:
        # Сателлит читает ЖИВОЙ AI_DIR через `import ai_ops` (self-register выше) — подмена видна ему.
        _ao()._child_scaffolding()._backfill_required_context()
    finally:
        _ao().AI_DIR = _saved_ai
    _ao().MANAGED = saved
    cfg = root / ".ai-ops.yaml"
    if not cfg.exists():
        import re
        example = _ao().PKG / "examples" / "child-config.example.yaml"
        text = example.read_text(encoding="utf-8")
        # подставить актуальную версию и совместимый диапазон, иначе provenance (пакет)
        # разойдётся с конфигом и validate упадёт сразу после install (см. child-валидатор)
        text = re.sub(r"(installed_version:\s*)\S+", rf"\g<1>{_core().pkg_version()}", text, count=1)
        text = re.sub(r'(allowed_version_range:\s*)"[^"]*"',
                      rf'\g<1>"{_core().compatible_range_for(_core().pkg_version())}"', text, count=1)
        # parent.source: реальный URL parent-репо из git remote (иначе CI-автообновление
        # не сможет склонировать parent — в заготовке остаётся плейсхолдер)
        psrc = _core().parent_source()
        if psrc:
            text = re.sub(r"(^\s*source:\s*)\S+", rf"\g<1>{psrc}", text, count=1, flags=re.M)
        # КАНАЛ ПИШЕМ ТОТ, ЧТО РЕАЛЬНО ОТДАЁМ (19.08.2026, аудит). В заготовке стоит `stable`, и
        # он попадал в КАЖДУЮ установку — при том, что сам пакет заработал `qualification`, а
        # ежедневный workflow приносит ветку по умолчанию, то есть `edge`. Владелец получал
        # объявление строже реальности и никак об этом не узнавал.
        # Поднять канал — одна строка в `.ai-ops.yaml`, и `doctor` скажет, выполнимо ли это
        # сегодня. Писать за владельца обещание, которого мы не держим, — нельзя.
        _pc = _core().package_channel()
        if _pc:
            text = re.sub(r"(^\s*update_channel:\s*)\S+", rf"\g<1>{_pc}", text, count=1, flags=re.M)
        # SR-4: дочка объявляет версию стандарта, под которую установлена (не версию пакета).
        _sv = _core().package_standard_version()
        if _sv is not None:
            text = re.sub(r"(^standard:\n(?:.*\n)*?\s*version:\s*)\S+", rf"\g<1>{_sv}",
                          text, count=1, flags=re.M)
        # ИМЯ ПРОЕКТА — ИЗ РЕПОЗИТОРИЯ, А НЕ ЗАГОТОВКА (#1205, репетиция на «Нитях»): имя однозначно
        # выводится, а `<project-name>` оставался и его вписывал помощник. Не вывелось — заготовка
        # остаётся, и doctor честно о ней скажет (B2-25): выдумывать имя нельзя.
        pname = _project_name(root)
        if pname:
            text = re.sub(r"(^\s*name:\s*)<project-name>\s*$", rf"\g<1>{pname}", text, count=1,
                          flags=re.M)
        if profile is not None:
            from stack_profiles import configure_template
            text = configure_template(text, profile)
        import install_profile
        if install_profile.read(root) == "minimal":      # #1644: выбор профиля живёт в конфиге дочки
            text = text.rstrip("\n") + "\n\n# Профиль установки (#1644): minimal — правила и хуки; full — всё.\n" \
                "install_profile: minimal\n# CI-workflow кита в минимальном профиле — по выбору: true и ./ai-ops update.\n" \
                "ci_workflows: false\n"
        cfg.write_text(text, encoding="utf-8", newline="\n")
        edit_hint = ("providers" if pname else "project.name и providers") if psrc else \
            ("providers и parent.source" if pname else "project.name, providers и parent.source")
        print(f"создана заготовка {cfg} (версия {_core().pkg_version()}; "
              f"source {'из git remote' if psrc else 'placeholder — заполните'}) — отредактируйте {edit_hint}.")
    # ТА ЖЕ доставка, что и в `update` (v3.36.2): установка и обновление зовут одну функцию,
    # поэтому разойтись не могут. Прежде эти шаги были выписаны здесь по одному, а в `update`
    # часть из них стояла за ранним выходом — и не выполнялась вовсе.
    _assets = _core().deliver_assets(root)
    _line = _core()._assets_report_line(_assets)
    if _line.strip():
        print(_line.strip())
    synced = (_core().sync_skills(root, selected=set(profile[1])) if profile is not None
              else _core().sync_skills(root))
    if synced:
        print(f"синхронизированы скиллы в .claude/skills/: {', '.join(synced)}")
    # подключить runtime: сгенерировать и установить команды туда, где их видит раннер
    mat = _core().materialize_runtime(root)
    if mat["claude_commands"]:
        print(f"установлены команды runtime в .claude/commands/ ({mat['claude_commands']} шт.) "
              "— среда (Claude Code) видит маршруты сразу.")
    if mat["codex_prompts"]:
        print(f"установлены Codex-промпты в $CODEX_HOME/prompts/ ({mat['codex_prompts']} шт.).")
    elif mat["codex_generated"]:
        print(f"Codex-промпты сгенерированы в .ai/generated/codex/prompts/ ({mat['codex_generated']} шт.); "
              "CODEX_HOME не задан — при работе с Codex слинкуйте $CODEX_HOME/prompts на эту папку.")
    # онбординг: положить рядом объяснение ценности простым языком и показать его
    ob_src = _ao().PKG / "docs" / "ONBOARDING.md"
    ob_dst = root / "AI-OPS-ONBOARDING.md"      # не затираем собственный ONBOARDING.md репо
    if ob_src.exists() and not ob_dst.exists():
        shutil.copy2(ob_src, ob_dst)
    marker.unlink(missing_ok=True)
    print(f"установлено в {root} (версия {_core().pkg_version()}, {n} файлов). Закоммитьте и настройте CI.")
    print(_onboarding_summary(ob_dst if ob_dst.exists() else None))
    print_console_offer(root)
    return 0


def print_console_offer(root):
    if (root / ".ai/managed/dashboard/build_data.py").is_file():
        from ai_ops_kit.planning.first_hour import console_offer
        offer = console_offer(root)
        if offer:
            print(offer["message"])
    from ai_ops_kit.lifecycle.release_choice import offer as release_offer
    question = release_offer(root)              # автовыпуск включает человек, а не кит
    if question:
        print(question)


def _run_managed_intent(root: Path, intent: str, *extra, run):
    """Запуск из доставленного слоя; stdout/stderr сразу сохраняются журналом установки."""
    import os
    managed = root / ".ai" / "managed"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
    env["PYTHONPATH"] = str(managed) + os.pathsep + env.get("PYTHONPATH", "")
    if intent == "doctor":       # #1644: doctor дочки не нуждается в CLI движка (его нет в минимальном)
        args = [str(managed / "ai_ops_kit" / "lifecycle" / "child_doctor.py"), str(root), *extra]
    else:
        args = [str(managed / "ai_ops_kit" / "cli" / "ai_ops_cli.py"), intent, str(root), *extra]
    result = run.command(intent, [sys.executable, "-u", *args], env=env)
    return result.returncode, (result.stdout + result.stderr).strip()


# Стадии первого часа (контракт `ai_ops_kit/planning/first_hour.py`, поле `stage`). Дублируем
# строками, а не импортом: installer/ — не пакет, и завязывать финальный экран на импорт движка
# из managed-слоя дороже, чем держать три литерала синхронно с контрактом.
_STAGE_READY = "ready"
_STAGE_NEEDS_ANSWERS = "needs_answers"
_STAGE_BLOCKED = "blocked_understanding"

# ЕДИНСТВЕННЫЕ пути, которые setup вправе зафиксировать сам: их создаёт установка. Продуктовые
# файлы (planning/, features/, код и любые правки пользователя) сюда НЕ входят и не коммитятся.
_KIT_PATHS = (".ai", ".ai-ops.yaml", ".claude/skills", ".claude/commands", "AI-OPS-ONBOARDING.md")


def _parse_first_hour_json(out: str):
    """Разобрать JSON первого часа из вывода `model --flow --apply --json`. -> dict | None.

    None означает «не разобралось»: старый managed-слой без `--json`/`--apply` у `model`,
    argparse-ошибка или посторонний вывод. Вызывающий на None НЕ падает, а ведёт себя как раньше.
    Вывод объединяет stdout+stderr, поэтому берём срез от первого `{` до последнего `}` (терпим
    предупреждения вокруг), а не всю строку. Проверяем `kind`, чтобы не принять чужой JSON."""
    if not out:
        return None
    s = out.strip()
    start, end = s.find("{"), s.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(s[start:end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict) or data.get("kind") != "first-hour":
        return None
    return data


def _first_hour_done_lines(first_hour):
    """Строки блока «сделано» по СТАДИИ первого часа. -> list[str].

    Вынесено из cmd_setup, чтобы наименование первой работы (stage=ready) проверялось юнит-тестом
    без полного прогона. blocked_understanding в «сделано» ничего не добавляет — честная строка про
    нечитаемый репозиторий уходит в «осталось от тебя»."""
    if not first_hour:
        return []
    stage = first_hour.get("stage")
    lines = []
    if stage == _STAGE_READY:
        lines.append("первый час пройден: направление и план собраны")
        nb = (first_hour.get("next") or {}).get("next_best") or {}
        title = nb.get("title") or nb.get("id")
        if title:
            lines.append(f"Дальше имеет смысл взять: {title}")
    elif stage == _STAGE_NEEDS_ANSWERS:
        lines.append("первый час показан: что понято и что осталось узнать")
    return lines


def _commit_kit_files(root: Path, *, run=None):
    """Зафиксировать ТОЛЬКО служебные файлы кита (создаваемые установкой). -> (committed, detail).

    Жёсткое ограничение: трогаем лишь пути из `_KIT_PATHS`, и НИКОГДА `git add -A`.
    `git commit -m … -- <paths>` фиксирует ровно указанные пути и не затрагивает остальной индекс и
    рабочее дерево пользователя — это и есть защита продуктовых файлов. Идемпотентно: если по этим
    путям нет изменений -> (False, «уже зафиксированы»). Все git-вызовы обёрнуты; сбой git не роняет
    setup — возвращаем (False, «ошибка git: …»), а вызывающий помещает это в «не получилось»."""
    paths = [p for p in _KIT_PATHS if (root / p).exists()]
    if not paths:
        return False, "служебных файлов кита не найдено"
    # Защита и для уже установленных дочек со старым блоком .gitignore.
    paths.append(":(exclude).ai/runtime/setup")

    def _git(*args):
        command = ["git", "-C", str(root), *args]
        if run is not None:
            accepted = (0, 1) if args[0] == "diff" else (0,)
            return run.command("git-" + args[0], command, accepted=accepted)
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")

    try:
        # git add считает даже отрицательный pathspec игнорируемого каталога ошибкой.
        # Логи защищены локальным .gitignore; commit/diff дополнительно исключают их явно.
        add = _git("add", "--", *[path for path in paths if not path.startswith(":(exclude)")])
        if add.returncode != 0:
            return False, f"ошибка git add: {(add.stderr or add.stdout).strip()[:200]}"
        # Есть ли что коммитить по ЭТИМ путям? diff --cached --quiet: код 0 — нет изменений, 1 — есть.
        staged = _git("diff", "--cached", "--quiet", "--", *paths)
        if staged.returncode == 0:
            return False, "файлы кита уже зафиксированы"
        version = _core().pkg_version()
        commit = _git("commit", "-m", f"chore: install AI Ops Kit {version}", "--", *paths)
        if commit.returncode != 0:
            return False, f"ошибка git commit: {(commit.stderr or commit.stdout).strip()[:200]}"
        return True, f"коммит «chore: install AI Ops Kit {version}»"
    except OSError as e:
        return False, f"ошибка git: {e}"


def _setup_remaining(root: Path, first_hour=None):
    """Список «осталось от тебя» — ПО ФАКТУ, а не общими словами.

    Автоматизировать нельзя две вещи, и setup их не прячет: секреты/провайдеры в `.ai-ops.yaml` и
    ответы на продуктовые вопросы (`ai-ops model`). Финальный коммит служебных файлов кита раньше
    тоже был здесь — теперь его делает сам setup (`_commit_kit_files`), поэтому из остатка он убран.
    Перечень плейсхолдеров конфига берём у валидатора `validate_child_config_filled`, а не угадываем.

    Пункт про ответы зависит от СТАДИИ первого часа (`first_hour`), а не от простого наличия файла
    формы: при stage=ready фактов хватило — вопросов не осталось; при needs_answers называем, каких
    именно; при blocked_understanding честно говорим, что репозиторий пока не читается. Если
    first_hour не разобрался (None) — прежнее поведение по наличию формы (обратная совместимость).
    """
    out = []
    # 1) Плейсхолдеры .ai-ops.yaml: провайдеры/токены и project.name вписывает ТОЛЬКО человек.
    try:
        if str(_ao().PKG) not in sys.path:
            sys.path.insert(0, str(_ao().PKG))
        from ai_ops_kit.validation import validate_child_config_filled as _cfgfill
        _cfg = _cfgfill.assess(str(root))
    except Exception as _e:  # noqa: BLE001 — недоступность проверки не прячем за «всё готово»
        out.append(f"проверьте .ai-ops.yaml вручную (автопроверку выполнить не удалось: {_e})")
        _cfg = None
    if _cfg and _cfg.get("placeholders"):
        fields = ", ".join(p["field"] for p in _cfg["placeholders"])
        out.append(f"впишите в .ai-ops.yaml значения проекта (сейчас заготовки: {fields}) — "
                   f"имя продукта и доступы провайдеров вписывает человек, кит их не знает")
    # 2) Ответы на вопросы онбординга — ПО СТАДИИ первого часа, а не по простому наличию формы.
    _answers = root / ".ai" / "project" / "onboarding-answers.yaml"
    stage = (first_hour or {}).get("stage") if first_hour else None
    _answers_hint = ("ответьте на продуктовые вопросы: `ai-ops model` (форма — "
                     ".ai/project/onboarding-answers.yaml)")
    if first_hour is None:
        # Первый час не разобрался (старый слой/сбой) — прежнее поведение: по наличию формы.
        if _answers.is_file():
            out.append(_answers_hint)
    elif stage == _STAGE_NEEDS_ANSWERS:
        out.append(_answers_hint)
        # Назвать, каких ИМЕННО ответов не хватает, чтобы человек видел, что закрыть.
        for q in first_hour.get("blocking_questions") or []:
            qid = q.get("id") or "?"
            text = (q.get("ask") or "").strip()
            out.append(f"  — [{qid}] {text}" if text else f"  — [{qid}]")
    elif stage == _STAGE_BLOCKED:
        out.append("репозиторий пока не читается — начните с `ai-ops model` "
                   "(без этого направление собрать не из чего)")
    # stage == ready: пункт про ответы НЕ добавляем — фактов хватило, вопросов не осталось.
    # 3) CI: если workflow-ов нет, включить их (иначе гейты кита в PR не отработают). Пункт про
    #    финальный коммит убран — служебные файлы кита фиксирует сам setup (`_commit_kit_files`).
    _wf = root / ".github" / "workflows"
    if not (_wf.is_dir() and any(_wf.glob("*.yml"))):
        out.append("включите CI (.github/workflows) — без него quality-гейты в PR не запускаются")
    return out


_NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _project_name(root: Path):
    """Имя проекта из репозитория. -> str | None. Порядок — от самого однозначного (#1205).

    1) имя репозитория в `origin` (`…/niti.git` -> `niti`); 2) имя из манифеста (`pyproject.toml`
    [project].name, `package.json` name без scope); 3) имя каталога ОСНОВНОГО репозитория (через
    `git-common-dir`: у рабочей копии в `.claude/worktrees/<x>` своё имя каталога — не имя проекта).
    Ничего подходящего -> None: заготовка остаётся, выдумывать имя нельзя."""
    def _git(*args):
        try:
            r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=10)
            return r.stdout.strip() if r.returncode == 0 else ""
        except (OSError, subprocess.TimeoutExpired):
            return ""
    cands = []
    url = _git("remote", "get-url", "origin")
    if url:
        cands.append(re.sub(r"\.git$", "", url.rstrip("/")).rsplit("/", 1)[-1].rsplit(":", 1)[-1])
    try:
        m = re.search(r"""(?ms)^\[project\].*?^name\s*=\s*["']([^"']+)["']""",
                      (root / "pyproject.toml").read_text(encoding="utf-8"))
        if m:
            cands.append(m.group(1))
    except OSError:
        pass
    try:
        cands.append(str(json.loads((root / "package.json").read_text(encoding="utf-8"))
                         .get("name") or "").rsplit("/", 1)[-1])
    except (OSError, ValueError, AttributeError):
        pass
    common = _git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if common:
        cands.append(Path(common).parent.name)
    return next((c for c in cands if c and _NAME_OK.match(c)), None)


def _first_result_lead(root: Path, first_hour):
    """Верхний блок финального экрана: ПЕРВЫЙ РЕЗУЛЬТАТ, а не «установлено». -> list[str].

    Конец установки — первый полезный результат, а строка «кит установлен» уходит в подробности
    ниже. Стадия первого часа решает, что здесь стоит: собранный план (ready), нужные ответы
    (needs_answers), честное «пока не из чего» (blocked) или — если старый managed-слой не отдал
    первый час — приглашение собрать результат вручную. Файл результата (`.ai/generated/
    first-result.md`) называем ссылкой, только если он реально есть."""
    stage = (first_hour or {}).get("stage") if first_hour else None
    have_file = (root / ".ai" / "generated" / "first-result.md").is_file()
    lines = ["═══ Первый результат ═══"]
    # #1200: в каком состоянии проект сейчас — итог одной фразой, если первый час его посчитал.
    health = (first_hour or {}).get("health") if first_hour else None
    if isinstance(health, dict) and health.get("verdict"):
        lines.append(f"Состояние проекта: {health['verdict']}")
    if stage == _STAGE_READY:
        lines.append("Кит понял репозиторий и собрал направление и план продукта из фактов —")
        lines.append("это результат, а не «кит установлен».")
        nb = (first_hour.get("next") or {}).get("next_best") or {}
        title = nb.get("title") or nb.get("id")
        if title:
            lines.append(f"Первой имеет смысл взять: {title}")
        if have_file:
            lines.append("Результат целиком (языком человека): .ai/generated/first-result.md")
        lines.append("Продолжить: `ai-ops next` — очередь работ и рекомендация.")
    elif stage == _STAGE_NEEDS_ANSWERS:
        lines.append("Кит разобрался в репозитории — это первый результат. Направление собрать пока")
        lines.append("не из чего: часть фактов знает только человек, из кода их не вывести.")
        if have_file:
            lines.append("Что понято и какие вопросы открыты: .ai/generated/first-result.md")
        lines.append('Ответить (без правки YAML): `ai-ops model --answer <вопрос> "<ответ>"`,')
        lines.append("потом `ai-ops model --flow --apply` — соберу направление, план и первую работу.")
    elif stage == _STAGE_BLOCKED:
        lines.append("Честно: первого результата пока нет — репозиторий не прочитался, направление")
        lines.append("собирать не из чего.")
        lines.append("Проверь доступ к дереву репозитория и повтори: `ai-ops model --flow --apply`.")
    else:
        # Первый час не разобрался (старый managed-слой / сбой парсинга) — «установлено» за результат
        # не выдаём, а честно зовём собрать его вручную.
        lines.append("Установка прошла. Первый результат этой версией показать не удалось —")
        lines.append("собери его вручную: `ai-ops model --flow --apply`.")
    return lines


def _setup_summary(root: Path, steps_done, steps_failed, first_hour=None):
    """Один финальный экран, который ВЕДЁТ первым результатом, а не строкой «установлено».

    `first_hour` — разобранный результат `model --flow --apply --json` (или None): по нему и верхний
    блок (первый результат), и остаток «ответь на вопросы» зависят от стадии первого часа."""
    print()
    for line in _first_result_lead(root, first_hour):
        print(line)
    print("\nЧто кит сделал по пути (одной командой):")
    for s in steps_done:
        print(f"  • {s}")
    if steps_failed:
        print("\nНе получилось (называю шаг, за успех не выдаю):")
        for name, detail in steps_failed:
            first = (detail.splitlines()[0][:200] if detail else "")
            print(f"  • {name}" + (f" — {first}" if first else ""))
    print("\nОсталось от тебя (это по своей природе за человеком — секреты и решения кит не делает):")
    for r in _setup_remaining(root, first_hour):
        print(f"  • {r}")


def _engine_steps(root, *, apply, run, done, failed):
    """Шаги 3–5 полного профиля: стек, черновик, первый час. -> разобранный первый час или None."""
    # 3) onboard — детект стека → .ai/repository-profile.yaml.
    print("→ шаг 3/5: определяю стек (onboard)")
    orc, oout = _run_managed_intent(root, "onboard", run=run)
    if orc == 0:
        done.append("стек репозитория определён (.ai/repository-profile.yaml)")
    else:
        failed.append(("определение стека (onboard)", oout))

    # 4) bootstrap — черновики направления/плана ИЗ ФАКТОВ (реальный план не трогает).
    print("→ шаг 4/5: черновик направления и плана (bootstrap)")
    brc, bout = _run_managed_intent(root, "bootstrap", *(("--apply",) if apply else ()), run=run)
    if brc == 0:
        done.append("черновик направления и плана из фактов репозитория"
                    + ("" if apply else " (показан, без записи — --dry-run)"))
    else:
        failed.append(("черновик направления/плана (bootstrap)", bout))

    # 5) model --flow --apply --json — первый час ДО КОНЦА и СТРУКТУРНО. `--apply` безопасен: при
    #    needs_answers/blocked_understanding first_hour возвращается ДО apply (гейт честности в
    #    planning/first_hour.py — есть блокирующие вопросы или конфликты → ничего лишнего не пишется);
    #    при ready он собирает направление/план и считает первую работу, и экран её называет. `--flow`
    #    надмножество обычного `model` — форма вопросов пишется в любом случае. Шаг НЕ блокирует
    #    установку: setup неинтерактивен, ответы всё равно за человеком.
    print("→ шаг 5/5: первый час — что понял и что нужно (model --flow)")
    mrc, mout = _run_managed_intent(root, "model", "--flow", "--apply", "--json", run=run)
    first_hour = _parse_first_hour_json(mout)
    if first_hour is None:
        # Старый managed-слой без `--json`/`--apply`, argparse-ошибка или посторонний вывод — НЕ
        # роняем setup: помечаем шаг и ведём себя как раньше (остаток «ответь на вопросы» по форме).
        failed.append(("первый час (model --flow)", mout))
    else:
        done.extend(_first_hour_done_lines(first_hour))
    return first_hour


def _setup_steps(root, *, apply, run):
    """Единая установка вместо ручной цепочки init → doctor → onboard → bootstrap → model --flow.

    Та же последовательность, что описывает скилл `ai-ops` (единый источник истины первого часа):
    установка → проверка целостности → стек → черновик → первый час одним нарративом. Отличие от
    ручного пути только в интерактиве: `setup` неинтерактивен, поэтому первый час здесь показывается
    (`model --flow`, честно останавливается на «нужны ответы»), а ответы человек вписывает потом.

    Проходит цепочку сама и печатает ОДИН экран: «сделано автоматически» и «осталось от тебя».
    Делает ВСЁ автоматизируемое; две вещи автоматизировать нельзя и она их честно называет, а не
    прячет: токены/провайдеры и `project.name` в `.ai-ops.yaml` и ответы на продуктовые вопросы.
    Секретов не вводит. КОММИТИТ ровно свои служебные файлы (`.ai/`, `.ai-ops.yaml`, `.claude/…`,
    онбординг) — продуктовые файлы и правки пользователя НИКОГДА (`_commit_kit_files`). Первый час
    доводит до конца: при достатке фактов называет первую работу; иначе честно останавливается на
    «нужны ответы» (гейт честности в first_hour — setup его не обходит). Идемпотентна.

    apply=True (по умолчанию): bootstrap РЕАЛЬНО пишет отсутствующие черновики направления/плана.
    apply=False (`--dry-run`): bootstrap только показывает, что создал бы, ничего не записывая.
    """
    done, failed = [], []

    # 1) init — идемпотентно: уже установлено (rc 3) не роняет setup, прерванная установка доводится.
    print("→ шаг 1/5: managed-зона (init)")
    import os
    result = run.command("init", [sys.executable, "-u", str(_ao().HERE), "init", str(root)],
                         env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1",
                                  PYTHONIOENCODING="utf-8"),
                         accepted=(0, INIT_ALREADY_INSTALLED))
    print(result.stdout, end="", flush=True)
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr, flush=True)
    rc = result.returncode
    if rc not in (0, INIT_ALREADY_INSTALLED):
        # #1634: любой иной код — сбой init (включая исключение Python, rc 1), а не «уже было».
        print(f"\nУстановка НЕ завершена: init упал (код {rc}, см. сообщение выше). Следующий шаг: "
              f"устраните причину и повторите `ai-ops setup {root}` — он доведёт установку.")
        return 2
    done.append("managed-зона на месте" if rc == INIT_ALREADY_INSTALLED else "managed-зона создана")
    if rc == INIT_ALREADY_INSTALLED:
        print("· managed-зона уже была — обновляю состояние (setup можно перезапускать).")

    # 2) doctor — целостность установки ИЗНУТРИ репозитория (тот же интент, что `./ai-ops doctor`).
    #    Скилл ставит проверку сразу после init: если установка неполна, всё ниже ничего не доказывает.
    #    При неполной установке не запускаем анализ/запись поверх повреждённого managed-слоя.
    print("→ шаг 2/5: проверяю целостность установки (doctor)")
    drc, dout = _run_managed_intent(root, "doctor", run=run)
    if drc == 0:
        done.append("целостность установки проверена (doctor)")
    else:
        failed.append(("проверка целостности (doctor)", dout))
        _setup_summary(root, done, failed)
        print("Установка неполна: дальнейшие шаги не запускались. Подробности в журнале.", flush=True)
        return 1

    # #1644: минимальный профиль — правила и хуки без движка: стек, черновик и первый час — шаги
    # движка, его в поставке нет. Установка честно говорит, что поставлено, и как включить полный.
    import install_profile
    if install_profile.read(root) == "minimal":
        done.append("минимальный профиль: правила и хуки без движка и CI-workflow "
                    "(полный — install_profile: full и ./ai-ops update)")
        first_hour = None
    else:
        first_hour = _engine_steps(root, apply=apply, run=run, done=done, failed=failed)

    # Финал автоматизируемого: setup фиксирует СВОИ служебные файлы (только пути установки).
    print("→ фиксирую служебные файлы кита (только пути установки, продуктовые — никогда)")
    committed, cdetail = _commit_kit_files(root, run=run)
    if committed:
        done.append(f"служебные файлы кита закоммичены — {cdetail}")
    elif cdetail.startswith("ошибка"):
        failed.append(("фиксация файлов кита", cdetail))
    else:
        done.append(f"служебные файлы кита: {cdetail}")

    _setup_summary(root, done, failed, first_hour)

    # Код возврата: 0 — автоматизируемое прошло (человеческие шаги остаются, это норма);
    # 1 — упал автоматизируемый шаг (onboard/bootstrap), сбой за успех не выдаём; жёсткий провал
    # init/предпроверки уже вернул 2 выше. Неполный doctor остановил цепочку раньше;
    # сбои подпроцессов дополнительно отражены в итоговом статусе журнала.
    hard = [name for name, _ in failed
            if name.startswith("определение стека") or name.startswith("черновик")]
    return 1 if hard else 0


def _onboarding_summary(onboarding_path):
    where = f"\nПодробнее — {onboarding_path.name} рядом с репозиторием." if onboarding_path else ""
    return (
        "\n─── AI Ops Kit подключён ───\n"
        "Что вы теперь можете (простым языком):\n"
        "  • на каждый тип задачи — готовый маршрут (фича/UI/аналитика/исследование/\n"
        "    запуск/ИИ-фича/решение), а не старт с чистого листа;\n"
        "  • качество проверяется само (тесты, ревью, аналитика, доступность,\n"
        "    адаптивность — по умолчанию, до PR);\n"
        "  • умения по потребности: аккуратный UI, e2e-проверки в браузере, польз.\n"
        "    документация со скриншотами, демо-видео, разбор сессий, поиск узких мест,\n"
        "    разрешение компромиссов, принятие решений;\n"
        "  • знания не устаревают незаметно; обновления — только через ваш PR;\n"
        "  • кит честен: чего не умеет или не проверено — говорит прямо.\n"
        "Кит работает С человеком, а не вместо него — ускоряет и страхует, приёмка за вами."
        + where
        + "\n\nДальше — просто наберите:  ai-ops   (кит покажет простым языком, что можно попросить)."
        "\nНовый репозиторий? Первый шаг:  ai-ops model   — соберу понимание о проекте и предложу задачи."
    )


def cmd_setup(target_dir, *, apply=True, timeout=150.0):
    """Установка с общим бюджетом, постоянным журналом и безопасным повторным запуском."""
    from setup_run import SetupRun, SetupStopped
    root = Path(target_dir).resolve()
    if not root.is_dir():
        print(f"ОШИБКА: каталога {root} нет. Создайте его и выполните git init и первый коммит.")
        return 2
    try:
        with SetupRun(root, timeout=timeout) as run:
            check = run.command("preflight", ["git", "rev-parse", "--is-inside-work-tree"])
            if check.returncode != 0 or check.stdout.strip() != "true":
                run.status = "failed"
                print(f"ОШИБКА: {root} — не git-репозиторий. Выполните git init и первый коммит.")
                return 2
            source = run.command("source", ["git", "rev-parse", "--verify", "--quiet", "HEAD"], accepted=(0, 1))
            run.event("source_revision", sha=source.stdout.strip() if source.returncode == 0 else None)
            code = _setup_steps(root, apply=apply, run=run)
            if code != 0:
                run.status = "failed"
                return code
            return 0 if run.status == "completed" else 1
    except (SetupStopped, KeyboardInterrupt) as error:
        print(f"Установка остановлена: {str(error) or 'получен сигнал прерывания'}. "
              "Вывод сохранён. Повторите setup с тем же путём; готовность будет проверена заново.", flush=True)
        return 1
    except OSError as error:
        print(f"Установка не завершена: {error}", flush=True)
        return 1
