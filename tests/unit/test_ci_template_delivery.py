"""Исправление шаблона CI обязано ДОЕХАТЬ до уже подключённого репозитория.

НАЙДЕНО НА BACK-FILL 3.36.1. Кит починил путь child-валидатора и выпустил релиз; `ai-ops update`
в живом ребёнке отработал успешно — и оставил сломанный workflow нетронутым. Причина: файлы
`.github/workflows/ai-ops-*.yml` копировались ТОЛЬКО в `init` и только когда файла ещё нет,
а `update` их не касался вовсе. То есть исправление шаблона не могло доехать НИ ДО ОДНОГО
подключённого репозитория — никогда, ни при каком обновлении.

Второй слой того же дефекта: доставка стояла ПОСЛЕ раннего выхода «обновление не требуется», и при
совпадающей версии кита (шаблон исправлен внутри релиза) не выполнялась вовсе.

Три обязательных теста на capability:
  * positive     — своё нетронутое обновляется; сломанное чинится с сохранением прежнего файла;
  * fail-closed  — правку владельца кит НЕ перезаписывает молча, а называет; при совпадающей версии
                   доставка всё равно происходит;
  * side-effect  — повторный прогон не меняет ничего (иначе каждый update дёргал бы чужой git).
"""
from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[2]
VALIDATE = "ai-ops-validate.yml"


def _installer(child: Path):
    """Загрузить installer с REPO_ROOT = child: модуль читает корень при импорте."""
    import os
    old = os.getcwd()
    os.chdir(child)
    try:
        spec = importlib.util.spec_from_file_location(
            f"ai_ops_inst_{abs(hash(str(child)))}", KIT / "installer" / "ai_ops.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        os.chdir(old)


@pytest.fixture
def child(tmp_path):
    """Ребёнок с workflow'ами кита, но БЕЗ отпечатков — как всё, что подключено до 3.36.2."""
    root = tmp_path / "child"
    (root / ".github" / "workflows").mkdir(parents=True)
    (root / ".ai" / "runtime").mkdir(parents=True)
    for name in ("ai-ops-validate.yml", "ai-ops-update.yml", "ai-ops-record.yml"):
        shutil.copy2(KIT / "templates" / "ci" / name, root / ".github" / "workflows" / name)
    return root


def _break_path(child: Path):
    """Вернуть файл к состоянию, в котором он приехал ко всем детям 3.34–3.36.1."""
    p = child / ".github" / "workflows" / VALIDATE
    p.write_text(p.read_text(encoding="utf-8")
                 .replace('"$RUNNER_TEMP"/ai-ops-kit/ai_ops_kit/validation/',
                          "/tmp/ai-ops-kit/validation/")
                 .replace('"$RUNNER_TEMP/ai-ops-kit"', "/tmp/ai-ops-kit"), encoding="utf-8")
    return p


# ── positive ──────────────────────────────────────────────────────────────────────────────────

def test_broken_workflow_is_repaired_and_the_old_one_kept(child):
    """Главный случай: у ребёнка лежит старый шаблон, зовущий несуществующее."""
    p = _break_path(child)
    assert "/tmp/ai-ops-kit/validation/" in p.read_text(encoding="utf-8")
    inst = _installer(child)

    acts = inst._ci_setup().sync_ci_workflows(child)

    fixed = p.read_text(encoding="utf-8")
    assert "ai_ops_kit/validation/validate_ai_ops_child.py" in fixed, "путь не починен"
    assert "/tmp/ai-ops-kit" not in fixed, "клон в общий /tmp остался"
    act = next(a for a in acts if a["file"] == VALIDATE)
    assert act["action"] == "repaired"
    # Ничего не потеряно: прежний файл рядом и назван в отчёте.
    assert act["backup"], "прежний файл не сохранён"
    assert (p.parent / act["backup"]).is_file()


def test_no_stray_backup_when_git_already_keeps_the_old_file(child):
    """В git-репозитории прежнее содержимое в истории — класть рядом `.before-…` значит мусорить
    в чужом рабочем дереве. Гарантия «ничего не потеряно» при этом сохраняется."""
    import subprocess
    subprocess.run(["git", "init", "-q", str(child)], check=True)
    for cfg in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(child), "config", *cfg], check=True)
    _break_path(child)
    subprocess.run(["git", "-C", str(child), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(child), "commit", "-qm", "init"], check=True)

    inst = _installer(child)
    acts = inst._ci_setup().sync_ci_workflows(child)

    act = next(a for a in acts if a["file"] == VALIDATE)
    assert act["action"] == "repaired" and act["backup"] == "git"
    strays = list((child / ".github" / "workflows").glob("*.before-ai-ops-update"))
    assert not strays, f"мусор в рабочем дереве: {[p.name for p in strays]}"
    # И прежнее содержимое действительно достаётся из истории.
    old = subprocess.run(["git", "-C", str(child), "show", f"HEAD:.github/workflows/{VALIDATE}"],
                         capture_output=True, text=True, check=True).stdout
    assert "/tmp/ai-ops-kit" in old, "прежний файл не восстановим из git"


def test_state_names_the_defect_before_anything_is_written(child):
    """`doctor` обязан видеть поломку БЕЗ обновления — иначе о ней узнают из красного CI."""
    _break_path(child)
    inst = _installer(child)
    row = next(r for r in inst._ci_setup().ci_workflow_state(child) if r["file"] == VALIDATE)
    assert row["broken"], "сломанный workflow не назван сломанным"
    assert any("validation/validate_ai_ops_child.py" in b for b in row["broken"])


# ── fail-closed ───────────────────────────────────────────────────────────────────────────────

def test_owner_edits_are_not_overwritten_silently(child):
    """Правку владельца кит не трогает — и ГОВОРИТ об этом, а не молчит."""
    inst = _installer(child)
    inst._ci_setup().sync_ci_workflows(child)                       # отпечатки появились: файл наш
    p = child / ".github" / "workflows" / VALIDATE
    mine = p.read_text(encoding="utf-8") + "\n# правка владельца\n"
    p.write_text(mine, encoding="utf-8")

    acts = inst._ci_setup().sync_ci_workflows(child)

    assert p.read_text(encoding="utf-8") == mine, "чужая правка перезаписана молча"
    act = next(a for a in acts if a["file"] == VALIDATE)
    assert act["action"] == "left-alone" and act["was"] == "edited"
    assert "правил" in inst._ci_setup()._ci_report_line(acts)


def test_explicit_refresh_overwrites_but_keeps_a_copy(child):
    """`--refresh-ci` — осознанное решение человека, и даже оно ничего не теряет."""
    inst = _installer(child)
    inst._ci_setup().sync_ci_workflows(child)
    p = child / ".github" / "workflows" / VALIDATE
    p.write_text(p.read_text(encoding="utf-8") + "\n# правка владельца\n", encoding="utf-8")

    acts = inst._ci_setup().sync_ci_workflows(child, refresh=True)

    act = next(a for a in acts if a["file"] == VALIDATE)
    assert act["action"] == "overwritten" and act["backup"]
    assert "правка владельца" in (p.parent / act["backup"]).read_text(encoding="utf-8")


def test_unknown_origin_is_not_called_an_owner_edit(child):
    """«Происхождение неизвестно» != «правил владелец»: подменять признание утверждением нельзя."""
    inst = _installer(child)
    p = child / ".github" / "workflows" / VALIDATE
    p.write_text(p.read_text(encoding="utf-8") + "\n# что-то\n", encoding="utf-8")
    row = next(r for r in inst._ci_setup().ci_workflow_state(child) if r["file"] == VALIDATE)
    assert row["state"] == "unknown", row


# ── side-effect proof ─────────────────────────────────────────────────────────────────────────

def test_second_run_changes_nothing(child):
    """Идемпотентность: update зовут часто, и каждый раз дёргать чужой git недопустимо."""
    inst = _installer(child)
    _break_path(child)
    inst._ci_setup().sync_ci_workflows(child)
    before = {p.name: p.read_text(encoding="utf-8")
              for p in (child / ".github" / "workflows").iterdir()}

    acts = inst._ci_setup().sync_ci_workflows(child)

    after = {p.name: p.read_text(encoding="utf-8")
             for p in (child / ".github" / "workflows").iterdir()}
    assert after == before, "повторный прогон переписал файлы"
    assert not [a for a in acts if a["action"] != "left-alone"], acts


def _locked_command_body(tree, name):
    """Выбираем фактический обработчик через вызов внутри install_lock."""
    import ast
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    if name == "cmd_init":
        assert any(getattr(node, "id", "") == "_with_init_lock" for node in functions[name].decorator_list)
        return functions[name]
    locked = next(n for n in ast.walk(functions[name]) if isinstance(n, ast.With)
                  and any(isinstance(item.context_expr, ast.Call)
                          and getattr(item.context_expr.func, "id", "") == "install_lock" for item in n.items))
    call = next(n.value for n in locked.body if isinstance(n, ast.Return))
    assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    return functions[call.func.id]


def test_delivery_happens_even_when_the_version_matches(child):
    """ВТОРОЙ СЛОЙ ДЕФЕКТА: доставка стояла после раннего выхода «обновление не требуется».

    Проверяем разбором, что вызов идёт ДО этого выхода, — иначе ребёнок с актуальной версией и
    сломанным CI не чинится никогда, а именно в таком состоянии и находятся все подключённые репо.
    """
    import ast
    # cmd_update вынесена в сателлит installer/update_ops.py; deliver_assets там — `_ao().deliver_assets()`.
    src = (KIT / "installer" / "update_ops.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = _locked_command_body(tree, "cmd_update")
    deliver = next((n.lineno for n in ast.walk(fn) if isinstance(n, ast.Call)
                    and (getattr(n.func, "id", "") == "deliver_assets"
                         or getattr(n.func, "attr", "") == "deliver_assets")), None)
    # Другие законные ранние выходы (например, версия вне allowed range) не являются no-op.
    same_version = next(n for n in ast.walk(fn) if isinstance(n, ast.If)
                        and any(isinstance(c, ast.Compare) and isinstance(c.left, ast.Name)
                                and c.left.id == "inst" and len(c.ops) == 1
                                and isinstance(c.ops[0], ast.Eq) and len(c.comparators) == 1
                                and isinstance(c.comparators[0], ast.Name)
                                and c.comparators[0].id == "target" for c in ast.walk(n.test)))
    early = next((n.lineno for n in ast.walk(same_version) if isinstance(n, ast.Return)
                  and isinstance(n.value, ast.Constant) and n.value.value == 0), None)
    assert deliver and early, "не нашлось ни вызова доставки, ни раннего выхода"
    assert deliver < early, ("доставка стоит после раннего выхода — ребёнок с совпадающей версией "
                             "не получит ни исправленного CI, ни остальных ассетов")


def test_install_and_update_deliver_the_same_things():
    """Установка и обновление обязаны звать ОДНУ функцию доставки.

    Пока шаги были выписаны в каждой команде по отдельности, они и разошлись: `init` ставил
    CI-шаблоны, `update` не трогал их вовсе. Расхождение теперь невозможно по построению — и это
    проверяется, а не подразумевается.
    """
    import ast
    # deliver_assets вынесена в под-хаб installer/asset_ops.py (финальный разрез монолита); парсим её там.
    src = (KIT / "installer" / "asset_ops.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    # cmd_update -> installer/update_ops.py, cmd_init -> installer/setup_ops.py (разрез монолита) —
    # парсим каждую там, где она живёт; собираем и bare-name, и Attribute-вызовы (доставка через `_ao().`).
    src_by_cmd = {"cmd_update": (KIT / "installer" / "update_ops.py").read_text(encoding="utf-8"),
                  "cmd_init": (KIT / "installer" / "setup_ops.py").read_text(encoding="utf-8")}
    calls = {}
    for name in ("cmd_update", "cmd_init"):
        cmd_tree = ast.parse(src_by_cmd[name])
        fn = _locked_command_body(cmd_tree, name)
        calls[name] = ({getattr(c.func, "id", "") for c in ast.walk(fn) if isinstance(c, ast.Call)}
                       | {getattr(c.func, "attr", "") for c in ast.walk(fn) if isinstance(c, ast.Call)})
    for name in ("cmd_update", "cmd_init"):
        assert "deliver_assets" in calls[name], f"{name} не зовёт общую доставку"
    # И сама доставка действительно включает CI-шаблоны и маркеры зон. Синхронизация CI вынесена в
    # сателлит `ci_setup`, поэтому зовётся как `_ci_setup().sync_ci_workflows(...)` — это Attribute-вызов,
    # а не bare-name; собираем и имена функций, и имена атрибутов, чтобы увидеть обе формы.
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "deliver_assets")
    inside = set()
    for c in ast.walk(fn):
        if isinstance(c, ast.Call):
            if isinstance(c.func, ast.Name):
                inside.add(c.func.id)
            elif isinstance(c.func, ast.Attribute):
                inside.add(c.func.attr)
    assert {"asset_inventory", "action"} <= inside, inside
    inventory_tree = ast.parse((KIT / "installer" / "managed_state.py").read_text(encoding="utf-8"))
    inventory = next(n for n in ast.walk(inventory_tree)
                     if isinstance(n, ast.FunctionDef) and n.name == "asset_inventory")
    inventory_calls = {getattr(c.func, "id", "") or getattr(c.func, "attr", "")
                       for c in ast.walk(inventory) if isinstance(c, ast.Call)}
    assert {"sync_ci_workflows", "ensure_zone_markers"} <= inventory_calls, inventory_calls


def test_audit_workflow_scheduled_delivered_and_runs_product_audit(tmp_path):
    """Периодический аудит (`continuous_audit_runs_periodically`): ai-ops-audit.yml зарегистрирован,
    запускается ПО РАСПИСАНИЮ (cron, не только руками), зовёт `ai-ops audit product` и реально
    доставляется дочке. «По расписанию» — это и есть недостающая половина к аудиту «по требованию».

    Мутация: убрать ai-ops-audit.yml из CI_TEMPLATES -> доставка файла не происходит, тест краснеет.
    """
    inst = _installer(tmp_path)
    assert "ai-ops-audit.yml" in inst.CI_TEMPLATES               # доставляется init/update
    wf = (KIT / "templates" / "ci" / "ai-ops-audit.yml").read_text(encoding="utf-8")
    assert "schedule:" in wf and "cron:" in wf                   # РАСПИСАНИЕ, не только workflow_dispatch
    assert "audit product" in wf                                 # зовёт именно продуктовый аудит
    served = tmp_path / "served"
    (served / ".github" / "workflows").mkdir(parents=True)
    (served / ".ai" / "runtime").mkdir(parents=True)
    inst._ci_setup().sync_ci_workflows(served)
    assert (served / ".github" / "workflows" / "ai-ops-audit.yml").is_file()   # доехал до дочки


# ── превью Storybook в PR: workflow-шаблон, гейтимый UI-продуктом ──────────────────────────────
#
# ROADMAP «Storybook preview в PR». Кит доставляет дочке CI-workflow, который на PR с UI-изменениями
# собирает Storybook СОБСТВЕННЫМ build-скриптом дочки и выкладывает статическую сборку артефактом CI
# + комментарий в PR. Границы, которые кит держит осознанно: он НЕ ставит зависимости и НЕ запускает
# `storybook init` (это владелец), превью = локальный CI-артефакт без внешних сервисов/секретов, а на
# репозиторий БЕЗ Storybook-билда workflow не навязывается (job скипается честно, а доставка гейтится).

def _yaml():
    import yaml
    return yaml


def test_storybook_preview_template_gates_on_ui_paths_and_build_script():
    """(а) Шаблон валиден (YAML), гейтится на UI-пути + наличие build-скрипта, без внешних сервисов.

    Мутация: снять `if steps.detect.outputs.has` со сборки/upload -> workflow собирал бы и на репо
    без Storybook (падение вместо честного скипа) — но это уже поведение раннера; здесь держим
    структуру: путь-фильтр, честный детект билд-скрипта, upload-artifact, комментарий, НИКАКИХ секретов.
    """
    src = (KIT / "templates" / "ci" / "ai-ops-storybook-preview.yml").read_text(encoding="utf-8")
    doc = _yaml().safe_load(src)
    assert doc["name"] == "ai-ops-storybook-preview"
    on = doc.get(True) or doc.get("on")          # YAML 1.1: голый ключ `on` парсится как булево True
    assert "paths" in on["pull_request"], "триггер не сужен путями — workflow бежал бы на любом PR"
    paths = on["pull_request"]["paths"]
    assert any(".storybook" in p for p in paths) and any(p.endswith("tsx") for p in paths)
    # ЧЕСТНЫЙ ГЕЙТ наличия build-скрипта Storybook (буквальная проверка, как в ui_readiness)
    assert "build-storybook" in src and "storybook build" in src
    assert "steps.detect.outputs.has == 'true'" in src, "сборка не гейтится наличием билд-скрипта"
    # превью = CI-артефакт статической сборки, БЕЗ внешнего хостинга/секретов
    assert "actions/upload-artifact@" in src and "storybook-static" in src
    assert "secrets." not in src, "секретов быть не должно — превью локальное (артефакт CI)"
    # НИКАКИХ внешних сервисов: все экшены — первопартийные GitHub (actions/* или github/*), никаких
    # Chromatic/Netlify/anchore-подобных сторонних загрузчиков. Заодно закреплены версионным тегом
    # (как во всех workflow кита), а не плавающим `@main`.
    import re
    refs = [r.rstrip() for r in re.findall(r"uses:\s*([^\s]+)", src)]
    assert refs, "в workflow нет ни одного экшена — нечего проверять"
    for ref in refs:
        name = ref.split("@")[0]
        assert name.startswith(("actions/", "github/")), f"сторонний экшен запрещён границей: {ref}"
        assert "@" in ref and not ref.endswith("@main"), f"экшен не закреплён версией: {ref}"
    # комментарий в PR со ссылкой на артефакт (наименьшие права: pull-requests: write)
    assert doc["permissions"] == {"contents": "read"}
    assert doc["jobs"]["storybook-preview"]["permissions"].get("pull-requests") == "write"
    assert "createComment" in src or "comment" in src.lower()


def test_storybook_preview_is_declared_conditional_not_unconditional():
    """Шаблон зарегистрирован в наборе доставки, но объявлен УСЛОВНЫМ — едет не всем дочкам.

    Мутация: убрать имя из CI_TEMPLATES -> файл не доставляется вообще; убрать из
    CONDITIONAL_CI_TEMPLATES -> поехал бы всем дочкам, включая бэкенд-репо. Тест держит обе стороны.
    """
    inst = _installer(Path.cwd())
    assert "ai-ops-storybook-preview.yml" in inst.CI_TEMPLATES          # в наборе доставки
    assert "ai-ops-storybook-preview.yml" in inst.CONDITIONAL_CI_TEMPLATES  # но условный
    # и предикат условности реально подключён в сателлите доставки
    assert "ai-ops-storybook-preview.yml" in inst._ci_setup()._CONDITIONAL_CI


def _served_child(tmp_path, *, ui: bool):
    served = tmp_path / ("ui" if ui else "backend")
    (served / ".github" / "workflows").mkdir(parents=True)
    (served / ".ai" / "runtime").mkdir(parents=True)
    if ui:
        (served / ".storybook").mkdir()
        (served / "package.json").write_text(
            '{"devDependencies":{"@storybook/react":"^8"},'
            '"scripts":{"build-storybook":"storybook build"}}', encoding="utf-8")
    return served


def test_storybook_preview_delivered_to_ui_child(tmp_path):
    """(б) Доставка проводит workflow в дочку — но ТОЛЬКО когда это UI-продукт (Storybook налицо)."""
    inst = _installer(tmp_path)
    served = _served_child(tmp_path, ui=True)
    inst._ci_setup().sync_ci_workflows(served)
    assert (served / ".github" / "workflows" / "ai-ops-storybook-preview.yml").is_file(), \
        "UI-продукт не получил workflow превью"


def test_storybook_preview_withheld_from_non_ui_child(tmp_path):
    """Консервативный гейт: репозиторий без Storybook workflow превью НЕ получает (не сорим им).

    Это не «absent/opted-out», а неприменимость по природе репозитория — кит гейтит доставку сам,
    не перекладывая решение на владельца бэкенд-репо. Остальные (безусловные) workflow при этом едут.
    """
    inst = _installer(tmp_path)
    served = _served_child(tmp_path, ui=False)
    inst._ci_setup().sync_ci_workflows(served)
    assert not (served / ".github" / "workflows" / "ai-ops-storybook-preview.yml").exists(), \
        "бэкенд-репо не должен получать workflow превью Storybook"
    # безусловные workflow всё равно доставлены — гейт узкий, только для условного шаблона
    assert (served / ".github" / "workflows" / "ai-ops-validate.yml").is_file()


# ── зоны переживают клон ──────────────────────────────────────────────────────────────────────

def test_empty_zone_survives_a_clone(tmp_path):
    """CI РЕБЁНКА НАШЁЛ ЭТО В ПЕРВЫЙ ЖЕ ПРОГОН, который наконец запустился: `.ai/custom/` пуста,
    git пустых каталогов не хранит, и после клона child-валидатор справедливо говорит «нет зоны
    custom/». Локально при этом всё цело — каталог на диске есть.

    Проверяем не «файл создан», а СВОЙСТВО: после `git clone` зона на месте.
    """
    import subprocess
    root = tmp_path / "child"
    for zone in ("managed", "project", "custom", "generated", "runtime"):
        (root / ".ai" / zone).mkdir(parents=True)
    (root / ".ai" / "managed" / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    for cfg in (("user.email", "t@t"), ("user.name", "t")):
        subprocess.run(["git", "-C", str(root), "config", *cfg], check=True)

    inst = _installer(root)
    made = inst.ensure_zone_markers(root)
    assert any("custom" in m for m in made), made

    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "init"], check=True)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(root), str(clone)], check=True)
    assert (clone / ".ai" / "custom").is_dir(), "зона не пережила клон — установка выглядит неполной"

    # Идемпотентность: зона с содержимым маркера не получает и повторно ничего не создаёт.
    assert inst.ensure_zone_markers(root) == []


def test_fingerprints_go_to_the_served_repo_not_the_current_one(tmp_path, monkeypatch):
    """Отпечатки пишутся В ТОТ репозиторий, который обслуживают.

    Первая версия брала путь из глобального `REPO_ROOT`, и `sync_ci_workflows(other_root)` писал
    отпечатки в текущий каталог. Поймано тем, что в коммит САМОГО КИТА попал чужой
    `.ai/runtime/ci-templates.json` — то есть кит наследил в себе, обслуживая другого.
    """
    here = tmp_path / "current"
    (here / ".github" / "workflows").mkdir(parents=True)
    served = tmp_path / "served"
    (served / ".github" / "workflows").mkdir(parents=True)
    for name in ("ai-ops-validate.yml", "ai-ops-update.yml", "ai-ops-record.yml"):
        shutil.copy2(KIT / "templates" / "ci" / name, served / ".github" / "workflows" / name)

    inst = _installer(here)                      # REPO_ROOT = here
    inst._ci_setup().sync_ci_workflows(served)               # обслуживаем ДРУГОЙ репозиторий

    assert (served / ".ai" / "runtime" / "ci-templates.json").is_file(), \
        "отпечатки не попали в обслуживаемый репозиторий"
    assert not (here / ".ai").exists(), "кит наследил в текущем репозитории, обслуживая чужой"


def test_storybook_preview_runs_the_childs_actual_script_name_not_a_hardcoded_one():
    """Полевая находка ии-среда (2026-09-16): рассинхрон в шаблоне ai-ops-storybook-preview.yml.

    Обнаружение принимает ЛЮБОЙ скрипт, чья команда собирает Storybook (имя произвольное:
    `build-storybook` / `build:storybook` / `storybook:build`), а сборка звала ЗАШИТЫЙ
    `npm run build-storybook`. Если у дочки скрипт назван иначе — обнаружение проходит, а запуск
    падает на несуществующем имени. Фикс: сборка зовёт РЕАЛЬНОЕ имя из detect.

    Мутация: вернуть `npm run build-storybook` -> тест краснеет.
    """
    tpl = (KIT / "templates" / "ci" / "ai-ops-storybook-preview.yml").read_text(encoding="utf-8")
    # Сборка НЕ зашивает имя скрипта…
    assert "npm run build-storybook" not in tpl, \
        "сборка Storybook зашивает имя `build-storybook` — упадёт у дочки с иначе названным скриптом"
    # …а зовёт РЕАЛЬНОЕ имя, зарезолвленное шагом detect.
    assert 'npm run "${{ steps.detect.outputs.script }}"' in tpl, \
        "сборка Storybook должна звать реальное имя скрипта из detect"
    # detect ЭКСПОРТИРУЕТ имя скрипта (script=…), а не только факт наличия.
    assert "script=" in tpl, "detect должен резолвить и отдавать реальное имя скрипта"
    # УЖЕ СОБРАННЫЙ Storybook (проект собирает вне этого CI) не пропускается, а выкладывается как есть.
    assert "prebuilt=" in tpl, "detect должен учитывать уже готовую статику Storybook"
    assert "storybook-static" in tpl, "готовая статика выкладывается как артефакт storybook-static"


def test_all_workflow_templates_cancel_superseded_pr_runs():
    """Полевая находка ии-среда (2026-09-16): у CI-шаблонов не было ни отмены устаревших прогонов,
    ни кэша — прогоны копились в очереди. Здесь фиксируем ОТМЕНУ.

    Каждый workflow-шаблон (кроме dependabot.yml — это не workflow) обязан нести `concurrency` с
    БЕЗОПАСНЫМ выражением отмены: гасить только PR-прогоны, никогда — push в main / schedule /
    release / record (там потеря прогона = дыра в проверке или записи). Мутация: убрать блок из
    любого шаблона -> тест краснеет.
    """
    import glob
    safe = "cancel-in-progress: ${{ github.event_name == 'pull_request' }}"
    for f in sorted(glob.glob(str(KIT / "templates" / "ci" / "*.yml"))):
        if f.endswith("dependabot.yml"):
            continue
        txt = Path(f).read_text(encoding="utf-8")
        assert "concurrency:" in txt, f"{Path(f).name}: нет concurrency — устаревшие прогоны не отменяются"
        assert safe in txt, (
            f"{Path(f).name}: cancel-in-progress должен гасить ТОЛЬКО PR "
            f"(event_name == 'pull_request'), иначе отмена съест прогон main/record/release")


def test_storybook_preview_caches_npm_only_with_lockfile():
    """Кэш npm ускоряет сборку Storybook, но включается ТОЛЬКО при наличии lock-файла: без него
    ключ кэша нестабилен, а setup-node cache и вовсе падает. Гейт по hashFiles защищает проекты
    без lock-файла от поломки (полевая находка ии-среда, часть про кэш)."""
    tpl = (KIT / "templates" / "ci" / "ai-ops-storybook-preview.yml").read_text(encoding="utf-8")
    assert "actions/cache@" in tpl, "нет кэша npm — установка зависимостей не ускоряется"
    assert "hashFiles('**/package-lock.json'" in tpl, "кэш npm должен включаться только при lock-файле"


def test_portable_selector_is_delivered_only_to_its_six_stock_workflows(tmp_path):
    inst = _installer(tmp_path)
    served = tmp_path / "served"
    (served / ".github/workflows").mkdir(parents=True)
    (served / ".ai/runtime").mkdir(parents=True)
    assert not list((served / ".github/workflows").iterdir())
    inst._ci_setup().sync_ci_workflows(served)
    actual = {p.name: p.read_bytes() for p in (served / ".github/workflows").glob("*.yml")}
    selected = {name for name, raw in actual.items() if b"vars.CI_RUNNER_PORTABLE" in raw}
    assert selected == {"ai-ops-codeql.yml", "ai-ops-feature-catalog.yml", "ai-ops-feature-coverage.yml",
                        "ai-ops-lint.yml", "ai-ops-secret-scan.yml", "ai-ops-validate.yml"}
    for name in selected:
        assert actual[name] == (KIT / "templates/ci" / name).read_bytes()
    inst._ci_setup().sync_ci_workflows(served)
    assert {p.name: p.read_bytes() for p in (served / ".github/workflows").glob("*.yml")} == actual


@pytest.mark.parametrize("workflow", ["ai-ops-feature-catalog.yml", "ai-ops-feature-coverage.yml",
                                     "ai-ops-lint.yml", "ai-ops-validate.yml"])
def test_portable_missing_python_prerequisite_really_fails_closed(tmp_path, workflow):
    import os
    import subprocess
    import yaml
    doc = yaml.safe_load((KIT / "templates/ci" / workflow).read_text(encoding="utf-8"))
    job = next(iter(doc["jobs"].values()))
    step = next(s for s in job["steps"] if s.get("name", "").startswith("Проверить python и pyyaml"))
    assert "vars.CI_RUNNER_PORTABLE" in step["if"]
    assert not step.get("continue-on-error")
    witness = tmp_path / "python-was-called"
    binary = tmp_path / "bin"
    binary.mkdir()
    python = binary / "python3"
    python.write_text('#!/bin/sh\nprintf called > "$PREREQUISITE_WITNESS"\nexit 17\n', encoding="utf-8")
    python.chmod(0o755)
    run = step["run"].replace("${{ vars.CI_RUNNER_LINUX }}", "existing-linux-label")
    result = subprocess.run(["bash", "-c", run], cwd=tmp_path,
                            env=dict(os.environ, PATH=str(binary) + os.pathsep + os.environ["PATH"],
                                     PREREQUISITE_WITNESS=str(witness)), capture_output=True, text=True, timeout=10)
    assert witness.read_text() == "called"
    assert result.returncode == 1 and "нет python3 с pyyaml" in result.stdout
