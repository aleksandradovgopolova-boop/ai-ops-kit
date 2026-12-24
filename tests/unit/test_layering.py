"""Границы пакетов имеют силу, а не только имена (v3.32.0).

Переезд в `ai_ops_kit/*` (3.31.0) дал модулям осмысленные имена, но направление зависимостей не
проверял никто: `gates` мог импортировать `engops`, `shared` — что угодно, и это прошло бы молча.
`validate_layering.py` считает граф по коду и сверяет с `packages/layering.yaml`.

Замер: 12 взаимных зависимостей и 210 циклов длиннее двух. Строгий DAG покраснел бы на
всём сразу — такое правило выключают. Поэтому запрещено то, что нарушено НЕ БЫВАЕТ сегодня и
должно остаться таким: security/ui выше фундамента, зависимости у `shared`, импорт `cli`/`devtools`.
А то, что разрешено внутри ядра, с v3.34 держит ПОТОЛОК: `ratchet_errors` не даёт числу расти.

Главный риск такой проверки — оказаться тавтологией: она зелёная, потому что запрещает лишь то,
чего и так нет. Поэтому большинство тестов ниже — про ЗУБЫ: подсунуть синтетический граф с
нарушением и убедиться, что оно поймано и названо.

Три обязательных теста на capability (AGENTS.md):
  * positive     — реальный граф репозитория чист по объявленным правилам;
  * fail-closed  — каждый класс нарушения ловится (вверх по слоям, shared-не-лист, импорт devtools,
                   пакет вне слоёв), и протухшее исключение из реестра тоже;
  * side-effect  — граф строится по РЕАЛЬНОМУ коду: и плоское имя, и пакетное дают ребро.
"""
from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PKG / "validation"))

import validate_layering as vl  # noqa: E402


@pytest.fixture(scope="module")
def spec():
    return vl.load_spec()


@pytest.fixture(scope="module")
def _real_graph_snapshot():
    """Снимок настоящего графа; синтетические поверхности строятся отдельно."""
    return vl.build_graph()


@pytest.fixture
def real_graph(_real_graph_snapshot):
    return deepcopy(_real_graph_snapshot)


def test_repository_graph_respects_declared_layers(spec, real_graph):
    """positive: то, что есть в коде, укладывается в объявленные границы."""
    errors = vl.check(spec, real_graph)
    assert not errors, "нарушения слоёв:\n  " + "\n  ".join(errors)


def test_dynamic_import_literal_is_counted_as_an_edge():
    """F-03 (аудит 2026-09-09): __import__/import_module со строковым литералом — такое же ребро,
    как статический импорт, где бы ни стояло.

    Регресс-охрана против слепоты, из-за которой пять взаимных пар ядра показывались нулём: движок
    грузил engine-модули через __import__ внутри функций, и ast.Import их не видел. Тест видели
    падающим на прежнем `_imported_names` (до фикса он возвращал только статические имена).
    """
    src = (
        "import os\n"
        "from ai_ops_kit.shared import gitio\n"
        "def f():\n"
        "    return __import__('ai_ops_kit.engine.tool_broker')\n"
        "def g():\n"
        "    import importlib\n"
        "    return importlib.import_module('ai_ops_kit.gates.deploy_readiness')\n"
    )
    names = vl._imported_names(src, filename="fake.py")
    assert "ai_ops_kit.engine.tool_broker" in names, names        # __import__ литерал
    assert "ai_ops_kit.gates.deploy_readiness" in names, names    # importlib.import_module литерал
    assert "ai_ops_kit.shared" in names, names                    # статический импорт не потерян


def test_dynamic_import_by_variable_is_not_counted():
    """Честная граница инструмента: динамику по переменной статически не разрешить — её не считаем.

    Это НЕ дыра, а признание предела: `__import__(name)` с неизвестным `name` граф показать не
    может, и делать вид, что может, было бы той же ложью, что и прежний ноль.
    """
    src = "def f(name):\n    return __import__(name)\n"
    assert vl._imported_names(src, filename="fake.py") == []


def test_every_package_is_placed_in_a_layer(spec):
    """Пакет без слоя — дыра в правиле: про него ничего нельзя ни запретить, ни разрешить."""
    declared = {p for layer in spec["layers"] for p in layer["packages"]}
    real = {d.name for d in (PKG / "ai_ops_kit").iterdir()
            if d.is_dir() and d.name != "__pycache__"}
    assert real == declared, f"вне слоёв: {sorted(real - declared)}; лишние: {sorted(declared - real)}"


@pytest.mark.parametrize("edge,expect", [
    (("gates", "intelligence"), "ВВЕРХ"),    # инвариант колец: Kernel не зависит от Intelligence
    (("engine", "intelligence"), "ВВЕРХ"),
    (("security", "gates"), "ВВЕРХ"),        # primitives не вправе тянуть ядро
    (("ui", "engine"), "ВВЕРХ"),
    (("shared", "context"), "foundation-is-a-leaf"),
    (("gates", "devtools"), "no-product-depends-on-devtools"),
    (("engine", "cli"), "ВВЕРХ"),            # точку входа не импортирует никто
])
def test_forbidden_edge_is_caught(spec, edge, expect):
    """fail-closed: каждый класс нарушения обязан быть пойман и НАЗВАН."""
    errors = vl.check(spec, {edge: {"synthetic -> synthetic"}})
    assert errors, f"нарушение {edge[0]} -> {edge[1]} прошло молча — правило не работает"
    assert any(expect in e for e in errors), (
        f"нарушение поймано, но названо непонятно (ждали '{expect}'): {errors}")


def test_intelligence_may_read_the_kernel(spec):
    """Кольцо Intelligence ЧИТАЕТ события ядра — вниз по слоям, это разрешено.

    Инвариант односторонний. Запретить обе стороны значило бы отрезать аналитику от данных,
    ради которых она существует, и правило перестало бы описывать реальную архитектуру.
    """
    # known_violations вычищаем: синтетический граф из одного ребра не содержит замороженных
    # нарушений, и проверка «исключение исчезло» иначе заглушила бы то, ради чего тест написан.
    rules_only = dict(spec, known_violations=[])
    assert not vl.check(rules_only, {("intelligence", "gates"): {"x -> y"}}), \
        "аналитике запрещено читать ядро — правило описывает не ту архитектуру"


def test_rings_invariant_is_declared_verified(spec):
    """Инвариант объявлен проверяемым — и это утверждение обязано быть правдой.

    До v3.33.2 он честно значился `unverifiable_today`, потому что `lifecycle` держал и ядро, и
    аналитику. Объявить его проверенным, не имея границы, было бы ровно той ложной декларацией,
    которую кит запрещает сам себе.
    """
    verified = {v["id"] for v in (spec.get("verified_invariants") or [])}
    assert "kernel-does-not-depend-on-intelligence" in verified
    assert not (spec.get("unverifiable_today") or []), \
        "остались непроверяемые утверждения — они должны быть перечислены, а не забыты"
    layers = {l["name"]: i for i, l in enumerate(spec["layers"])}
    assert layers["intelligence"] > layers["capabilities"], \
        "слой intelligence обязан стоять ВЫШЕ ядра, иначе инвариант не выражен"


def test_package_outside_layers_is_caught(spec):
    """fail-closed: новый пакет обязан быть объявлен, а не проскользнуть без правил."""
    errors = vl.check(spec, {("newpkg", "shared"): {"x -> y"}})
    assert any("вне слоёв" in e for e in errors), errors


def test_stale_known_violation_is_caught(real_graph):
    """fail-closed: реестр исключений вправе только сокращаться.

    Разрешение, пережившее свою причину, — тихая ложь: следующий прочитает его как «так можно».
    """
    spec = dict(vl.load_spec())
    spec["known_violations"] = ["security -> gates: выдуманное, в коде такого нет"]
    errors = vl.check(spec, real_graph)
    assert any("исчезло из кода" in e for e in errors), (
        "протухшее исключение не поймано — реестр превратится в кладбище")


def test_graph_sees_every_import_style(tmp_path):
    """side-effect: ребро появляется от ЛЮБОЙ формы импорта, которой связывают модули.

    v3.33: форма `from ai_ops_kit.<пакет> import <модуль>` даёт module из ДВУХ частей. Проверка
    требовала трёх — и после перевода импортов увидела 4 ребра вместо 49, оставшись зелёной.
    Проверка, ослепшая на новой форме, хуже отсутствующей: она подтверждает границы, которых
    больше не видит.
    """
    surface = tmp_path / "ai_ops_kit"
    (surface / "alpha").mkdir(parents=True)
    (surface / "beta").mkdir(parents=True)
    (surface / "beta" / "target.py").write_text("X = 1\n", encoding="utf-8")
    (surface / "alpha" / "flat.py").write_text("import target\n", encoding="utf-8")
    (surface / "alpha" / "deep.py").write_text(
        "from ai_ops_kit.beta.target import X\n", encoding="utf-8")
    (surface / "alpha" / "shallow.py").write_text(
        "from ai_ops_kit.beta import target\n", encoding="utf-8")

    who = vl.build_graph(surface).get(("alpha", "beta"), set())
    for style in ("flat", "deep", "shallow"):
        assert any(style in w for w in who), f"форма '{style}' не дала ребра: {sorted(who)}"


def _nested_surface(tmp_path, files):
    surface = tmp_path / "ai_ops_kit"
    (surface / "beta").mkdir(parents=True)
    (surface / "beta" / "target.py").write_text("X = 1\n", encoding="utf-8")
    for rel, text in files.items():
        path = surface / "alpha" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return surface


@pytest.mark.parametrize("rel,text", [
    ("sub/bad.py", "from ai_ops_kit.beta import target\n"),           # вложенный модуль (#1484)
    ("__init__.py", "from ai_ops_kit.beta import target\n"),          # initializer пакета
    ("sub/__init__.py", "import ai_ops_kit.beta.target\n"),           # initializer подпакета
    ("rel.py", "from ..beta import target\n"),                        # относительный, из пакета
    ("sub/rel.py", "from ...beta.target import X\n"),                 # относительный, из подпакета
    ("sub/rel2.py", "from ... import beta\n"),                        # относительный без module
])
def test_graph_sees_nested_initializer_and_relative_imports(tmp_path, rel, text):
    """#1484: тот же импорт наверху был виден, во вложенном модуле и в __init__ — нет."""
    who = vl.build_graph(_nested_surface(tmp_path, {rel: text})).get(("alpha", "beta"), set())
    assert who, f"{rel}: ребро alpha -> beta не увидено"


def test_relative_import_inside_own_package_is_not_an_edge(tmp_path):
    surface = _nested_surface(tmp_path, {"sub/a.py": "from . import b\nfrom .. import other\n",
                                         "sub/b.py": "", "other.py": ""})
    assert vl.build_graph(surface) == {}


def test_ratchet_is_green_on_the_real_repository(spec, real_graph):
    """positive: замер в реестре совпадает с кодом, потолок не превышен."""
    errors = vl.ratchet_errors(spec, real_graph)
    assert not errors, "ратчет циклов:\n  " + "\n  ".join(errors)


def test_cycle_count_is_independent_of_traversal_order():
    """side-effect: считаются РАЗЛИЧНЫЕ циклы, а не обходы.

    Это и есть дефект, найденный в 3.34: baseline хранил 119 — число ротаций, то есть каждый цикл
    посчитан по разу с каждой своей вершины. На треугольнике такое даёт 3 вместо 1. Величина,
    зависящая от способа обхода, потолком быть не может: следующий замер посчитает иначе и получит
    другой ответ на неизменном коде.
    """
    triangle = {("a", "b"): {"x -> y"}, ("b", "c"): {"x -> y"}, ("c", "a"): {"x -> y"}}
    assert vl.cyclic_counts(triangle)["cycles_longer_than_two"] == 1
    assert vl.cyclic_counts(triangle)["mutual_pairs"] == 0

    # Цикл и обратный ему — разные связи в коде, оба обязаны считаться.
    both = {**triangle, ("b", "a"): {"x -> y"}, ("c", "b"): {"x -> y"},
            ("a", "c"): {"x -> y"}}
    counts = vl.cyclic_counts(both)
    assert counts["cycles_longer_than_two"] == 2, counts
    assert counts["mutual_pairs"] == 3, counts


def test_ratchet_sees_the_real_graph(spec, real_graph):
    """side-effect: доказать, что счёт меняется от РЕАЛЬНОГО графа, ПРЕЖДЕ чем верить реакции.

    Без этого шага тест «потолок не превышен» зелёный и на сломанном счётчике, всегда
    возвращающем ноль.
    """
    edges = real_graph
    base = vl.cyclic_counts(edges)

    # РЕБРО ВЫБИРАЕТСЯ ИЗ ГРАФА, а не вписано именем. Здесь стояло `("gates", "providers")`, и
    # тест упал, когда эту пару развязали (`usage_ledger` переехал в `shared`, 2026-08-12) — то есть
    # охранник мешал ровно той работе, ради которой стоит. Предмет проверки — «счётчик реагирует
    # на реальный граф», а не «эта пара существует».
    victim = next((e for e in edges if (e[1], e[0]) in edges), None)
    if victim is not None:
        # Долг ещё есть: снятие реального ребра обязано УМЕНЬШИТЬ замер.
        without = {e: w for e, w in edges.items() if e != victim}
        after = vl.cyclic_counts(without)
        assert after["mutual_pairs"] == base["mutual_pairs"] - 1, (
            f"снятие реального ребра {victim} не изменило замер: {base} -> {after}")
        assert after["cycles_longer_than_two"] <= base["cycles_longer_than_two"]
    else:
        # Долг дошёл до нуля (v3.38 K5: mutual_pairs 0) — реального ребра для снятия больше нет,
        # и это успех, а не поломка охранника. Реакцию счётчика проверяем в обратную сторону:
        # впрыскиваем синтетическое обратное ребро к любому существующему — замер обязан ВЫРАСТИ.
        # Сломанный счётчик, всегда возвращающий ноль, этот тест продолжает ловить.
        assert base["mutual_pairs"] == 0, base
        assert edges, "в графе нет ни одного межпакетного ребра — нечем проверять счётчик"
        src, dst = next(iter(edges))
        injected = dict(edges)
        injected[(dst, src)] = injected.get((dst, src), 0) + 1
        after = vl.cyclic_counts(injected)
        assert after["mutual_pairs"] == 1, (
            f"впрыск обратного ребра ({dst},{src}) не поднял замер: {base} -> {after}")


@pytest.mark.parametrize("key", ["mutual_pairs", "cycles_longer_than_two"])
def test_ratchet_catches_a_new_cycle(spec, key, real_graph):
    """fail-closed: новая взаимная связь внутри ядра краснеет, хотя слоями она разрешена.

    `check` о таких рёбрах молчит намеренно — они внутри `capabilities`. Именно поэтому нужен
    потолок: без него «не запрещено» читается как «расти можно».
    """
    tightened = dict(spec, baseline=dict(spec["baseline"], **{key: spec["baseline"][key] - 1}))
    errors = vl.ratchet_errors(tightened, real_graph)
    assert any(f"ратчет {key}" in e and "при потолке" in e for e in errors), errors


@pytest.mark.parametrize("declared", [None, "31", True, {}])
def test_ratchet_without_a_number_is_not_green(spec, declared, real_graph):
    """fail-closed: потолок без числа — не «ограничений нет», а нечем проверять.

    Пустой или испорченный baseline обязан краснеть. Иначе достаточно стереть ключ, чтобы ратчет
    молча перестал существовать — ровно так опустошение registry/tracks.yaml проходило до #39.
    """
    broken = dict(spec, baseline={k: v for k, v in spec["baseline"].items()
                                 if k != "mutual_pairs"})
    if declared is not None:
        broken["baseline"] = dict(broken["baseline"], mutual_pairs=declared)
    errors = vl.ratchet_errors(broken, real_graph)
    assert any("нет числа" in e for e in errors), (declared, errors)


def test_graph_covers_the_real_repository(real_graph):
    """Страховка от тихой слепоты: связей между пакетами заведомо больше горстки.

    Точное число — предмет рефакторинга, а вот обвал до единиц означает, что сломался разбор,
    а не что код стал чище. Порог намеренно грубый: он ловит поломку парсера, а не колебания.
    """
    edges = real_graph
    assert len(edges) >= 20, (
        f"межпакетных рёбер всего {len(edges)} — так не бывает при 95 модулях; "
        "скорее всего разбор импортов перестал понимать используемую форму")
