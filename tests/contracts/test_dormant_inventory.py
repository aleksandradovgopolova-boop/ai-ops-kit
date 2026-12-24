"""«Построено» не равно «проведено в контур»: ратчет против дормантного инвентаря.

ПОВОД — АУДИТ 10 РОЛЕЙ (2026-09-04). Кит накопил модули, которые НАПИСАНЫ и протестированы, но не
проведены ни в один рабочий контур: их не импортирует ни один не-тестовый файл. Опасность —
ложная зрелость: цель помечена достигнутой, а кода в рабочем пути нет. Пять ролей аудита назвали
это главной бедой («кит судит больше, чем строит»): модуль есть, тест есть, ЕДЕТ в дочку — а
вызывается только из тестов и из самого себя.

ЧЕМ ЭТО ОТЛИЧАЕТСЯ ОТ `test_capability_reachability`. Тот тест меряет ДОСТИЖИМОСТЬ из точки входа
и по построению считает достижимым ЛЮБОЙ модуль с блоком `if __name__ == "__main__"` (его можно
позвать процессом). Поэтому дормантный CLI-модуль там «достижим» — и остаётся невидимым. Здесь
меряется другое, ортогональное: СКОЛЬКО не-тестовых файлов его ИМПОРТИРУЮТ. Ноль импортеров —
модуль не встроен в контур, даже если у него есть свой `main`.

ЧТО ЗНАЧИТ «ПРОВЕДЁН В КОНТУР» (wired). У модуля есть хотя бы один НЕ-ТЕСТОВЫЙ импортер — файл вне
`tests/`, живущий в достижимом из точки входа коде. Импорт из теста НЕ считается (тест доказывает
поведение, но не встраивает модуль в работу продукта). Самоимпорт НЕ считается (контур из одного
себя — не контур).

ЛЕГИТИМНЫЕ 0-ИМПОРТЕРНЫЕ ВХОДЫ (allowlist, у каждого причина). Не всякий модуль с нулём импортеров
дормантен — часть их запускается ПРОЦЕССОМ, а не импортом:
  * `ai_ops_kit/validation/*` — валидаторы: гейты зовут их отдельным процессом (`python -m …`);
  * `ai_ops_kit/devtools/*` — харнессы разработки самого кита (бенчмарки, мутационные пробы),
    в дочку не едут (DEV_ONLY), запускаются вручную процессом;
  * поимённые CLI-входы, которые РЕАЛЬНО зовёт поверхность рантайм-диспетча (`commands/**`):
    их дочка запускает по имени файла, а не импортирует.
Allowlist — не индульгенция «плодить такие модули», а честный перечень входов, у которых нулевой
импорт — норма по устройству. Любой вход сюда попадает с причиной.

ГЕНУИННО ДОРМАНТНЫЕ (`KNOWN_DORMANT`) — потолок-ратчет. Остальные 0-импортерные модули написаны и
привязаны к цели (часть целей кит уже считает достигнутой — см. `planning/plan.yaml`), но в контур
не проведены. Их текущий набор ЗАМОРОЖЕН как ПОТОЛОК. Механизм — как `known_violations` у слоёв и
`KNOWN_UNREACHABLE` у достижимости: список вправе только СОКРАЩАТЬСЯ. Провели модуль в контур
(появился не-тестовый импортер) или объявили его легит-входом — он обязан УЙТИ из `KNOWN_DORMANT`.
НОВЫЙ дормантный модуль сверх потолка — красное: так «построено, но не проведено» перестаёт
проходить молча. Разбор самих известных-дормантных модулей (провести или снять) — отдельные
работы; задача этого теста — ИЗМЕРИТЬ и не дать долгу расти.

СТРОГОСТЬ. Находки-инвентарь — advisory (печатаются, чтобы человек видел долг), но МЕХАНИЗМ
настоящий: assert на то, что потолок не растёт, и ратчет вниз на самом списке.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

from ai_ops_kit.devtools.process_entries import process_entries

PKG_ROOT = Path(__file__).resolve().parents[2]
PKG = "ai_ops_kit"

# --- Легитимные 0-импортерные входы: запускаются процессом, а не импортом. ---
# Слои, где нулевой импорт — норма по устройству: валидаторы и dev-харнессы зовут процессом. С #1526
# одного префикса мало: процессный вход обязан НАЙТИСЬ (ai_ops_kit/devtools/process_entries.py) —
# реестр, CI, другой модуль, команда запуска в документации, живой или ночной прогон.
ALLOWLIST_PREFIXES: tuple[str, ...] = (
    f"{PKG}.validation.",   # валидаторы: гейты зовут их отдельным процессом (см. quality/gates.yaml)
    f"{PKG}.devtools.",     # харнессы разработки кита (DEV_ONLY): бенчмарки, пробы — запуск вручную
)

# Поимённые CLI-входы, которые РЕАЛЬНО зовёт поверхность рантайм-диспетча `commands/**`.
# Дочка запускает их по имени файла (`python3 .ai/managed/ai_ops_kit/…`), а не импортирует —
# поэтому нулевой импорт для них ожидаем и легитимен. Каждый — с точной ссылкой на команду.
ALLOWLIST_MODULES: dict[str, str] = {
    f"{PKG}.devtools.windows_quarantine":
        "tests/conftest.py пропускает тесты из карантина Windows (#1641); импортер — корневой "
        "conftest pytest, то есть рабочий путь обязательной джобы, а не тест",
    f"{PKG}.intelligence.nightly_review":
        "commands/maintenance/night-review.md зовёт процессом; Robin запускает по расписанию. "
        "С P1 №8/№9 ТАКЖЕ импортируется cli/ai_ops_cli для `review all` (обзор продукта по "
        "требованию) — запись оставлена, т.к. process-вход по расписанию сохраняется",
    f"{PKG}.lifecycle.merge_memory":
        "commands/task/ai-finish-task.md зовёт `ai_ops_kit.lifecycle.merge_memory record …`",
    f"{PKG}.lifecycle.run_report":
        "templates/ci/ai-ops-record.yml и commands/task/ai-finish-task.md запускают "
        "`python3 -m ai_ops_kit.lifecycle.run_report … --record` отдельным процессом",
    f"{PKG}.cli.entry":
        "точка входа `ai-ops` из pyproject.toml -> [project.scripts]; console_scripts запускает "
        "процессом (pip/pipx), а не импортом — нулевой импортер здесь норма по устройству",
    f"{PKG}.planning.plan_merge_driver":
        "git merge-driver для plan.yaml: git запускает процессом по `merge.ai-ops-plan.driver` "
        "(как console_scripts), а не импортом — нулевой импортер норма по устройству",
    f"{PKG}.engine.ai_route":
        "ре-экспорт-шим (K5, 2026-09-10): маршрутизатор переехал в shared/ai_route; старый путь "
        "оставлен для кросс-версионного импорта `from ai_ops_kit.engine import ai_route` — так его "
        "зовёт smoke-валидатор ПРЕЖНЕГО тега при апдейте дочки. 0 импортёров внутри кита — норма по "
        "устройству: рантайм (workitem/run_plan/валидаторы) зовёт shared/ai_route напрямую.",
}

# --- Замороженный потолок генуинно-дормантных модулей (2026-09-05, аудит 10 ролей). ---
# 0 не-тестовых импортеров, НЕ легит-вход, привязан к цели (часть — достигнутой). Список вправе
# только СОКРАЩАТЬСЯ: провели в контур (появился импортер) или объявили легит-входом — убрать
# отсюда. Имя здесь — признанный долг «построено, но не проведено», а НЕ разрешение плодить такое.
KNOWN_DORMANT: dict[str, str] = {
    # `gates/gate_result_v2` (вскрыт #1526) СНЯТ 2026-11-12 (#1530): ни разу не был в рабочем пути
    # проверок; удалён вместе со схемой gate-result-v2, статья AC-06 конституции помечена снятой.
    # `engine/parallel_live` УБРАН ИЗ СПИСКА 2026-09-06 (#542): он ПРОВЕДЁН В КОНТУР. Тонкий диспетч
    # `engine/parallel_live_dispatch` импортирует `run_live_concurrent` и вызывается из живого
    # run-пути по явному opt-in `ai-ops run --parallel` (cli/ai_ops_cli). Появился не-тестовый
    # импортёр — по правилу «список только сокращается» имя обязано уйти; об этом сказал бы
    # `test_known_dormant_list_only_shrinks` (краснел бы, останься имя, раз модуль больше не дормантен).
    # `intelligence/artifact_reality_check` СНЯТ ИЗ ПОСТАВКИ 2026-09-07 (#589, веха 4.2): не
    # проведён и не отложен, а УДАЛЁН как дормантный дубль. Его предмет (ссылки артефактов ведут в
    # существующие файлы) уже покрывают шипнутые validate_references/validate_cross_artifacts,
    # которые агрегирует nightly_review; своих тестов не было. Файл удалён -> имя ушло из потолка.
    # `intelligence/decision_loop` УБРАН ИЗ СПИСКА 2026-09-07 (#564): он ПРОВЕДЁН В КОНТУР. Маршрут
    # `run --execute`/`do` (cli/ai_ops_cli._decision_contract_gate) импортирует decision_loop и зовёт
    # has_feature_decision_contract — для триггерного профиля (сигнал feature_decision_declared)
    # отсутствие Decision-контракта закрывает продвижение fail-closed. Появился не-тестовый импортёр
    # (cli — слой entrypoints, выше intelligence: импорт вниз разрешён) -> по правилу «список только
    # сокращается» имя обязано уйти; иначе test_known_dormant_list_only_shrinks покраснел бы.
    # `intelligence/evolution_triggers` УБРАН ИЗ СПИСКА 2026-09-07 (#584): ПРОВЕДЁН В КОНТУР.
    # Пост-релизный путь `cli/post_release_loop._assess_evolution` импортирует его и зовёт `report()`
    # (ADR↔product-health) в `run_post_release`; cli — слой entrypoints, выше intelligence, импорт
    # вниз разрешён. Появился не-тестовый импортёр -> по правилу «список только сокращается» имя ушло.
    # `intelligence/outcome_analytics` УБРАН ИЗ СПИСКА 2026-09-07 (#584): ПРОВЕДЁН В КОНТУР.
    # `cli/post_release_loop._assess_cost_analytics` импортирует его и зовёт `collect_analytics()` в
    # `run_post_release` — стоимостная/эффект-аналитика ПОД пост-релизным путём (не второй outcome-
    # вердикт: тот остаётся за #566). Не-тестовый импортёр появился -> имя обязано было уйти отсюда.
    # `intelligence/refactoring_advisor` СНЯТ ИЗ ПОСТАВКИ 2026-09-07 (#589, веха 4.2): удалён как
    # дормантный груз. Грубые строковые эвристики (большие файлы/сложные функции) дублировали
    # реальные защёлки func-size/file-size кита; своих тестов не было, полевого пути к вызову нет.
    # `intelligence/session_watch` СНЯТ ИЗ ПОСТАВКИ 2026-09-07 (#589, веха 4.2): удалён как ДУБЛЬ уже
    # проведённого `engops/session_guardrails` (classify_context/recommend, пороги compact/
    # new_session), который зовут cli (ai_ops_cli) и engine (ai_ops_run_lifecycle). Порог сессии уже
    # считается и всплывает — второй счётчик в intelligence-слое был мёртвым. Решение по разрешениям,
    # а не по «ползунку автономности»: ночной путь ограничен механизмами nightly_review.run_autofix
    # (worktree-only, черновой PR, никогда main, ноль вызовов модели, kill-switch), а не порогом.
    # `intelligence/watch_contract` СНЯТ ИЗ ПОСТАВКИ 2026-09-07 (#589, веха 4.2): удалён как дормантное
    # леса. Заявленный потребитель nightly_review его НЕ импортировал и пошёл другим устройством
    # (жёсткий CHECKS + install_schedule); схему WatchContract никто не производил и не читал. Ночной
    # МЕХАНИЗМ при этом цел и проведён (commands/maintenance/night-review.md -> nightly_review).
    f"{PKG}.security.security_review_cascade":
        "PARK (#589, 2026-09-07): asymmetric fail-closed security-судья, ЯВНО experimental/"
        "qualification-only (докстринг модуля), с тестами (tests/unit/test_security_review_cascade). "
        "НЕ удаляем — ждёт КОНКРЕТНОГО: НОВОГО held-out на более сильной/иной модели, дающего "
        "0 unsafe_pass И порог автономности; до тех пор strict-security за человеком (#5). Сохранён "
        "как воспроизводимый отрицательный эксперимент + инфраструктура будущих Bench, не moat-про-запас",
    # storybook_query УБРАН из KNOWN_DORMANT (#613, 2026-09-07): построен живой потребитель
    # UI-контекста — context_compiler.build_payload при ui_changed вкладывает навигацию по дизайн-
    # системе (related_stories + каталог компонентов) в контекст пишущего агента. Больше не дормантен.
}


def _dotted(p: Path) -> str:
    return ".".join(p.relative_to(PKG_ROOT).with_suffix("").parts)


def _pkg_modules() -> dict[str, Path]:
    """Все модули пакета (без `__init__.py` и `__pycache__`) — dotted-имя -> путь."""
    return {_dotted(p): p for p in (PKG_ROOT / PKG).rglob("*.py")
            if "__pycache__" not in p.parts and p.name != "__init__.py"}


def _is_test_path(p: Path) -> bool:
    """Тестовый ли файл — импорт из него НЕ считается проводкой в контур."""
    return "tests" in p.parts or p.name.startswith("test_") or p.name == "conftest.py"


# Не-исходные деревья ПОД корнем репо: gitignored git-worktree'ы (`.ai/worktrees/<…>/ai_ops_kit/…`),
# editable-установки (`.venv/…/site-packages/ai_ops_kit/…`), кэши и артефакты сборки. Их `.py` — КОПИИ
# пакета, а не рабочий код; засчитать их в импортёры значило бы счесть дормантный модуль проведённым
# в контур из-за собственной копии. В чистом клоне CI их нет — потому тест там зелён; фильтр держит
# корректность и локально (в worktree с populated `.ai/` или при editable-инсталле с `.venv` внутри).
SKIP_DIRS = frozenset({
    ".git", ".ai", ".claude", ".venv", "venv", "env", "node_modules",
    "build", "dist", ".tox", ".mypy_cache", ".pytest_cache", "__pycache__", "site-packages",
})


def _is_skipped(p: Path, root: Path = PKG_ROOT) -> bool:
    """Лежит ли путь в не-исходном дереве ПОД `root` (копия пакета/кэш/venv) — тогда в обходе игнор.

    Сегменты сверяются ОТНОСИТЕЛЬНО `root`, а не по абсолютному пути: сам корень репозитория может
    лежать ПОД каталогом с именем из SKIP_DIRS — кит держит рабочие копии в `.ai/worktrees/` и
    `.claude/worktrees/`, и полный путь тогда содержит `.ai`/`.claude` как ПРЕДКА корня. Матч по
    абсолютным сегментам отбросил бы ВЕСЬ пакет из-за имени вышестоящей папки (все модули стали бы
    «0 импортёров» → ложный дормант). Смотрим только то, что НИЖЕ корня.
    """
    try:
        parts = set(p.relative_to(root).parts)
    except ValueError:
        parts = set(p.parts)          # путь вне корня (в обходе не встречается) — на всякий по полному
    return bool(SKIP_DIRS & parts)


def _imports_in(path: Path, known: set[str]) -> set[str]:
    """Модули пакета, импортируемые файлом (включая функционально-локальные импорты)."""
    out: set[str] = set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="ignore"))
    except (SyntaxError, OSError):
        return out
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith(PKG):
            if n.module in known:
                out.add(n.module)
            for alias in n.names:
                cand = f"{n.module}.{alias.name}"
                if cand in known:
                    out.add(cand)
        elif isinstance(n, ast.Import):
            for alias in n.names:
                if alias.name in known:
                    out.add(alias.name)
    return out


def _nontest_importers(modules: dict[str, Path]) -> dict[str, set[str]]:
    """Для каждого модуля — множество НЕ-ТЕСТОВЫХ файлов, которые его импортируют (без самоимпорта)."""
    known = set(modules)
    importers: dict[str, set[str]] = {m: set() for m in modules}
    pkg_dir = PKG_ROOT / PKG
    for p in PKG_ROOT.rglob("*.py"):
        if _is_skipped(p) or _is_test_path(p):   # копии пакета вне рабочего дерева — не импортёры
            continue
        src = _dotted(p) if p.is_relative_to(pkg_dir) else str(p.relative_to(PKG_ROOT))
        for imp in _imports_in(p, known):
            if imp != src:  # самоимпорт не встраивает модуль в контур
                importers[imp].add(src)
    return importers


def _find_dormant(zero_importer: set[str], allow_prefixes: tuple[str, ...],
                  allow_modules: set[str], entries: set[str] = frozenset()) -> set[str]:
    """Чистая классификация: из 0-импортерных вычесть легит-входы -> генуинно дормантные.

    Отдельная функция без обращения к диску — чтобы посадить синтетический модуль и проверить
    детектор на данных, а не на реальном дереве.
    """
    # #1526: префикс даёт право на вход, но сам вход должен НАЙТИСЬ (process_entries).
    return {m for m in zero_importer
            if m not in allow_modules and not (m.startswith(allow_prefixes) and m in entries)}


def _dormant_now(modules=None, importers=None) -> set[str]:
    """Генуинно-дормантные модули; без входов — свежий снимок для внешних проверок."""
    modules = _pkg_modules() if modules is None else modules
    importers = _nontest_importers(modules) if importers is None else importers
    zero = {m for m in modules if not importers[m]}
    entries = set(process_entries(PKG_ROOT, modules, SKIP_DIRS))
    return _find_dormant(zero, ALLOWLIST_PREFIXES, set(ALLOWLIST_MODULES), entries)


@pytest.fixture(scope="module")
def importer_inventory():
    modules = _pkg_modules()
    return modules, _nontest_importers(modules)


@pytest.fixture(scope="module")
def dormant_inventory(importer_inventory):
    return frozenset(_dormant_now(*importer_inventory))


@pytest.mark.contract
def test_importer_counter_is_correct_on_known_facts(tmp_path, importer_inventory):
    """Счётчик импортеров верен: дормант=0, проведённый>0, самоимпорт и тест-импорт не считаются."""
    modules, importers = importer_inventory

    # Реальные факты дерева. `security_review_cascade` остаётся дормантным (0 импортеров, PARK #589)
    # — берём его как эталон нуля; `decision_loop` с #564 ПРОВЕДЁН в маршрут, поэтому импортер уже есть.
    assert importers[f"{PKG}.security.security_review_cascade"] == set(), \
        "security_review_cascade обязан иметь 0 не-тестовых импортеров (дормантный факт)"
    assert len(importers[f"{PKG}.intelligence.decision_loop"]) >= 1, \
        "decision_loop проведён в маршрут (#564) — у него обязан быть не-тестовый импортер (cli)"
    assert len(importers[f"{PKG}.engine.pipeline_evidence"]) >= 1, \
        "pipeline_evidence импортируется рабочим кодом — счётчик не должен занулять всё подряд"
    assert max((len(v) for v in importers.values()), default=0) >= 5, \
        "в пакете есть широко импортируемые модули — счётчик их обязан видеть"

    # Синтетика: временный файл, импортирующий реальный модуль, засчитывается как импортёр.
    known = set(modules)
    probe = tmp_path / "probe_importer.py"
    probe.write_text("from ai_ops_kit.security import security_review_cascade\n", encoding="utf-8")
    assert f"{PKG}.security.security_review_cascade" in _imports_in(probe, known)

    # Самоимпорт не должен считаться проводкой: файл, «импортирующий сам себя», даёт 0.
    self_ref = _find_dormant({"pkg.mod.self"}, (), set())
    assert self_ref == {"pkg.mod.self"}


@pytest.mark.contract
def test_no_new_built_not_wired_module_beyond_ceiling(dormant_inventory):
    """РАТЧЕТ (вверх нельзя): новый 0-импортерный модуль вне allowlist и вне потолка — красное."""
    dormant = dormant_inventory
    # advisory: инвентарь дормантного печатается, чтобы человек видел долг (pytest покажет на ошибке).
    print("\nДормантный инвентарь (0 не-тестовых импортеров, не легит-вход):")
    for m in sorted(dormant):
        print(f"  - {m}")
    new_dormant = dormant - set(KNOWN_DORMANT)
    assert not new_dormant, (
        "построено, но НЕ проведено в контур: у этих модулей 0 не-тестовых импортеров, они не в "
        "allowlist легит-входов и не в замороженном потолке KNOWN_DORMANT:\n  "
        + "\n  ".join(sorted(new_dormant))
        + "\nПроведите модуль в рабочий путь (не-тестовый импортер), либо объявите легит-вход в "
          "ALLOWLIST_MODULES с причиной, либо, если это признанный долг, внесите в KNOWN_DORMANT.")


@pytest.mark.contract
def test_known_dormant_list_only_shrinks(dormant_inventory):
    """Ратчет вниз: каждая строка потолка (а) существует и (б) всё ещё дормантна (0 импортеров)."""
    missing = [m for m in sorted(KNOWN_DORMANT)
               if not (PKG_ROOT / (m.replace(".", "/") + ".py")).is_file()]
    assert not missing, (
        "в KNOWN_DORMANT перечислены модули, которых нет — список стал кладбищем:\n  "
        + "\n  ".join(missing))
    dormant = dormant_inventory
    resurrected = [m for m in sorted(KNOWN_DORMANT) if m not in dormant]
    assert not resurrected, (
        "эти модули БОЛЬШЕ не дормантны — их провели в контур или объявили легит-входом. Уберите их "
        "из KNOWN_DORMANT, иначе потолок перестаёт что-либо значить:\n  " + "\n  ".join(resurrected))


@pytest.mark.contract
def test_legitimate_standalone_entry_is_not_flagged(importer_inventory, dormant_inventory):
    """Легит-вход (валидатор и диспетчируемый CLI-main) НЕ попадает в дормантные, хотя 0 импортеров."""
    _, importers = importer_inventory
    dormant = dormant_inventory

    validator = f"{PKG}.validation.validate_layering"
    assert importers[validator] == set(), "валидатор ожидаемо без импортеров (его зовут процессом)"
    assert validator not in dormant, "валидатор с найденным процессным входом — не дормант"

    # nightly_review — легит process-вход (Robin/night-review.md зовут по расписанию), НО с P1 №8/№9
    # он ПРОВЕДЁН В КОНТУР: cli/human_facade импортирует его для `review all` (полный обзор продукта по
    # требованию — символ `_review_all` вынесен из ai_ops_cli в спутник human_facade ратчетом
    # module-size). Импорт вниз по слоям (cli=entrypoints выше intelligence) разрешён. Значит у него
    # есть легит-импортёр — и он не дормант уже поэтому, не только по allowlist. Проверка заодно
    # держит проводку `review all` (без импорта обзор продукта по требованию не запускается).
    dispatched = f"{PKG}.intelligence.nightly_review"
    assert importers[dispatched] == {f"{PKG}.cli.human_facade"}, (
        "review all обязан импортировать nightly_review из cli (иначе обзор продукта не проведён)")
    assert dispatched not in dormant, "проведённый в контур обзор (review all) — не дормант"


@pytest.mark.contract
def test_planted_new_dormant_module_reddens():
    """Синтетика: новый 0-импортерный модуль вне allowlist, привязанный к done, ломает ратчет."""
    planted = f"{PKG}.intelligence.brand_new_orphan"
    zero_importer = set(KNOWN_DORMANT) | {planted}

    dormant = _find_dormant(zero_importer, ALLOWLIST_PREFIXES, set(ALLOWLIST_MODULES))
    assert planted in dormant, "детектор обязан отнести новый неподключённый модуль к дормантным"

    new_beyond_ceiling = dormant - set(KNOWN_DORMANT)
    assert new_beyond_ceiling == {planted}, \
        "ратчет обязан покраснеть ровно на новом дормантном модуле сверх потолка"

    # #1526: префикс сам по себе входом не является. Новый валидатор, которого никто не зовёт, —
    # дормант; тот же валидатор с найденным процессным входом ратчет не трогает.
    entry = f"{PKG}.validation.validate_brand_new"
    unrun = _find_dormant({entry}, ALLOWLIST_PREFIXES, set(ALLOWLIST_MODULES))
    assert entry in unrun, "валидатор без процессного входа обязан считаться неподключённым"
    run = _find_dormant({entry}, ALLOWLIST_PREFIXES, set(ALLOWLIST_MODULES), {entry})
    assert entry not in run, "валидатор с найденным входом — легит-вход, не дормант"


@pytest.mark.contract
def test_non_source_trees_are_not_counted_as_importers(importer_inventory):
    """Копии пакета вне рабочего дерева НЕ считаются импортёрами (иначе дормант ложно «проведён»).

    Обход идёт от КОРНЯ репо, а под ним могут лежать не-исходные деревья с полными копиями пакета:
    gitignored git-worktree (`.ai/worktrees/…`) и editable-установка (`.venv/…/site-packages/…`).
    Их файл `import ai_ops_kit.<модуль>` не должен зачесть дормантный модуль проведённым в контур.
    """
    copy_paths = [
        PKG_ROOT / ".ai" / "worktrees" / "x" / "ai_ops_kit" / "engine" / "foo.py",
        PKG_ROOT / ".venv" / "lib" / "python3.12" / "site-packages"
        / "ai_ops_kit" / "security" / "security_review_cascade.py",
        PKG_ROOT / "node_modules" / "pkg" / "x.py",
        PKG_ROOT / "build" / "lib" / "ai_ops_kit" / "engine" / "bar.py",
    ]
    for p in copy_paths:
        assert _is_skipped(p), f"путь-копия обязан отбрасываться обходом: {p}"

    # Настоящий исходник (в ai_ops_kit/ или installer/) обходом НЕ отбрасывается.
    assert not _is_skipped(PKG_ROOT / "ai_ops_kit" / "engine" / "tool_broker.py")
    assert not _is_skipped(PKG_ROOT / "installer" / "ai_ops.py")

    # Интеграция: реальный обход зовёт предикат — на текущем дереве security_review_cascade остаётся
    # 0-импортерным даже если рядом (в .ai/.venv) лежит его копия, потому что такие деревья пропускаются.
    _, importers = importer_inventory
    assert importers[f"{PKG}.security.security_review_cascade"] == set(), \
        "security_review_cascade обязан остаться дормантным — копии из не-исходных деревьев не в счёт"


@pytest.mark.contract
def test_skip_predicate_ignores_ancestor_named_like_non_source(tmp_path):
    """Корень репо может лежать ПОД каталогом из SKIP_DIRS — предикат смотрит путь ОТНОСИТЕЛЬНО корня.

    Кит держит рабочие копии в `.ai/worktrees/` и `.claude/worktrees/`: полный путь до корня тогда
    содержит `.ai`/`.claude` как ПРЕДКА. Матч по абсолютным сегментам отбросил бы ВЕСЬ пакет из-за
    имени вышестоящей папки — каждый модуль стал бы «0 импортёров», и весь инвентарь превратился бы в
    ложный дормант. Этот тест воспроизводит сценарий синтетическим корнем (в CI корень лежит в
    /home/runner/… без таких предков, поэтому иначе регресс там не виден).
    """
    root = tmp_path / ".claude" / "worktrees" / "wt"        # корень ПОД .claude — как у самого кита
    src = root / "ai_ops_kit" / "engine" / "tool_broker.py"
    nested_copy = root / ".ai" / "worktrees" / "c" / "ai_ops_kit" / "engine" / "x.py"

    # Настоящий исходник НЕ скипается, хотя абсолютный путь содержит .claude как предок корня.
    assert not _is_skipped(src, root=root), \
        "исходник под корнем-в-.claude обязан считаться исходником (сегмент-предок не в счёт)"
    # Копия ПОД корнем (в .ai/worktrees) — скипается по сегменту НИЖЕ корня.
    assert _is_skipped(nested_copy, root=root), \
        "копия пакета под корнем обязана отбрасываться"
