"""Витрина возможностей не расходится с реальностью — и честно показывает built≠wired.

ПОВОД (#569). Два независимых ревью подряд переоценили ОТСУТСТВИЕ: помечали как дыры то, что уже
построено. Разрыв между кодом и тем, что о продукте можно ПРОЧИТАТЬ, — дефект обнаружимости.
Лекарство — витрина, ВЫВЕДЕННАЯ из реестров и кода (`ai_ops_kit/devtools/capability_inventory.py`),
а не написанная руками. Эти тесты держат её честной:

  * built≠wired витрины == живой сигнал dormant-inventory (переиспользуем тот же детектор);
  * страница `docs/capability-map.md` СГЕНЕРИРОВАНА, а не отредактирована рукой (иначе снова
    разойдётся): committed == render;
  * появилась built-but-unwired возможность, не отражённая честно, — краснеет;
  * сводные числа выведены из реестров, а не захардкожены.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from ai_ops_kit.devtools import capability_inventory as ci

PKG_ROOT = Path(__file__).resolve().parents[2]


def _dormant_test_module():
    """Загрузить сам тест dormant-inventory по пути — чтобы переиспользовать его живой детектор."""
    path = PKG_ROOT / "tests" / "contracts" / "test_dormant_inventory.py"
    spec = importlib.util.spec_from_file_location("_dormant_inventory_probe", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def expected_dormant():
    return frozenset(_dormant_test_module()._dormant_now())


@pytest.fixture(scope="module")
def actual_inventory():
    return ci.build_inventory()


@pytest.mark.contract
def test_built_not_wired_matches_the_dormant_signal(expected_dormant, actual_inventory):
    """Раздел built≠wired витрины ТОЧНО совпадает с живым `_dormant_now()`.

    Это и есть переиспользование сигнала dormant-inventory: если детекторы разойдутся (кто-то
    захардкодил витрину или сменил allowlist только в одном месте) — красное.
    """
    assert set(actual_inventory["built_not_wired"]) == expected_dormant, (
        "built≠wired витрины разошёлся с сигналом test_dormant_inventory — витрина перестала быть "
        "выведенной из того же детектора")


@pytest.mark.contract
def test_named_process_entries_have_documented_reasons():
    """Поимённые исключения — реальные входы, а не способ скрыть дормантный код."""
    assert ci.ALLOWLIST_MODULES == set(ci.ALLOWLIST_REASONS)
    assert all(reason.strip() for reason in ci.ALLOWLIST_REASONS.values())
    module = "ai_ops_kit.lifecycle.run_report"
    template = PKG_ROOT / "templates/ci/ai-ops-record.yml"
    assert "-m " + module in template.read_text(encoding="utf-8")
    assert "templates/ci/ai-ops-record.yml" in ci.ALLOWLIST_REASONS[module]


@pytest.mark.contract
def test_committed_page_is_generated_not_hand_written(actual_inventory):
    """`docs/capability-map.md` == вывод генератора. Отредактировали руками или устарело — красное."""
    page = PKG_ROOT / ci.PAGE_REL
    assert page.is_file(), (
        f"{ci.PAGE_REL} нет — сгенерируйте: python3 -m ai_ops_kit.devtools.capability_inventory --write")
    assert page.read_text(encoding="utf-8") == ci.render_markdown(actual_inventory), (
        f"{ci.PAGE_REL} устарел или правлен рукой — перегенерируйте: "
        f"python3 -m ai_ops_kit.devtools.capability_inventory --write")


@pytest.mark.contract
def test_every_built_not_wired_module_is_shown_honestly_on_the_page(expected_dormant):
    """Каждый дормантный модуль ПРИСУТСТВУЕТ на странице как built≠wired — не пропущен молча."""
    text = (PKG_ROOT / ci.PAGE_REL).read_text(encoding="utf-8")
    missing = []
    for mod in sorted(expected_dormant):
        rel = mod.replace(".", "/") + ".py"
        if rel not in text:
            missing.append(rel)
    assert not missing, (
        "built≠wired возможности есть в коде, но НЕ отражены честно на витрине: " + ", ".join(missing))


@pytest.mark.contract
def test_a_new_built_not_wired_module_would_surface(tmp_path, monkeypatch):
    """Появился новый built≠wired модуль — витрина его ПОКАЖЕТ (детектор считает по дереву, не по списку).

    Сажаем модуль-сироту (0 не-тестовых импортёров, вне allowlist) во ВРЕМЕННОЕ дерево пакета и
    перенаправляем туда сканер генератора (`ci.PKG`), а не пишем в живой ai_ops_kit/ — иначе файл
    видят соседние contract-тесты в том же прогоне (reachability/no_fake) и падают на нём. Так
    проверяется, что значения выведены из дерева, а не захардкожены списком, и тест изолирован.
    """
    pkg = tmp_path / ci.PKG_NAME / "intelligence"
    pkg.mkdir(parents=True)
    (tmp_path / ci.PKG_NAME / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "brand_new_orphan_probe.py").write_text("x = 1\n", encoding="utf-8")
    monkeypatch.setattr(ci, "PKG", tmp_path)
    found = set(ci.dormant_modules())
    assert "ai_ops_kit.intelligence.brand_new_orphan_probe" in found, (
        "витрина не увидела новый неподключённый модуль — значит она не выведена из дерева")


@pytest.mark.contract
def test_summary_counts_are_derived_from_registries_not_hardcoded(actual_inventory):
    """Сводные числа взяты из реестров/кода: гейты — из gates.yaml, роли — из agents.yaml, команды — из INTENTS."""
    import yaml

    inv = actual_inventory
    gates = yaml.safe_load((PKG_ROOT / "quality" / "gates.yaml").read_text(encoding="utf-8"))["gates"]
    agents = yaml.safe_load((PKG_ROOT / "registry" / "agents.yaml").read_text(encoding="utf-8"))["agents"]
    intents = ci._cli_assign("INTENTS")

    assert inv["counts"]["gates_total"] == len(gates)
    assert inv["counts"]["gates_enforced"] + inv["counts"]["gates_advisory"] == len(gates)
    assert inv["counts"]["roles"] == len(agents)
    assert inv["counts"]["commands"] == len(intents)
    # И перекрёстная сверка: то, что генератор прочитал AST-разбором cli, совпадает с импортом cli.
    from ai_ops_kit.cli import ai_ops_cli
    assert set(intents) == set(ai_ops_cli.INTENTS)
