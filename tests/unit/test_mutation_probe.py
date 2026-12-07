"""Мутационные пробы: контур ловит класс «объявлено — не исполняется» (2026-08-14).

ПОВОД — ЗАМЕР, а не дисциплина ради дисциплины. PR #118 прошёл пять кругов свежего ревью: 36
находок, шесть уровня HIGH, и НИ ОДНУ не поймали 11 обязательных джоб CI. Восемь правок того дня
были «покрыты тестами» и не проверялись ничем — снятие проверки оставляло тесты зелёными. Правило
«мутируй исправление» жило в `rules/core/field-lessons.yaml` как ПРОЗА и исполнялось ровно настолько,
насколько исполнитель о нём помнил.

Три обязательных теста на capability:
  * positive     — реестр проб кита прогоняется, и КАЖДЫЙ мутант умирает (это и есть контур);
  * fail-closed  — выживший мутант, красная база, неоднозначный и отсутствующий образец: каждый
                   исход называется, и ни один не выдаётся за успех;
  * side-effect  — прогон НЕ портит дерево, которое проверяет (мутация живёт только в копии).
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest
import yaml

from ai_ops_kit.devtools import mutation_probe as mp
from ai_ops_kit.validation import validate_mutation_probes as vmp

PKG_ROOT = Path(__file__).resolve().parents[2]

GUARDED = '''def keep(value):
    if value is None:
        return "отказ"
    return "ок"
'''
TEST_SRC = '''from guarded import keep

def test_none_is_refused():
    assert keep(None) == "отказ"
'''


def _mini_repo(tmp_path, guard_body=GUARDED, test_body=TEST_SRC):
    """Крошечное дерево с одной охраной и одним тестом — прогон проб на нём быстрый и настоящий."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "VERSION").write_text("0.0.1\n", encoding="utf-8")
    (tmp_path / "guarded.py").write_text(guard_body, encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_guarded.py").write_text(test_body, encoding="utf-8")
    return tmp_path


def _probes(tmp_path, **over):
    probe = {"id": "guard-refuses-none", "file": "guarded.py",
             "find": "    if value is None:", "replace_with": "    if False:",
             "tests": ["tests/test_guarded.py"], "why": "охрана отказа — смысл функции"}
    probe.update(over)
    (tmp_path / "quality").mkdir(exist_ok=True)
    (tmp_path / "quality" / "mutation-probes.yaml").write_text(
        yaml.safe_dump({"schema_version": 1, "kind": "mutation-probes", "probes": [probe]},
                       allow_unicode=True, sort_keys=False), encoding="utf-8")
    return tmp_path


# ─── positive ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.slow
@pytest.mark.nightly  # ~6 мин (гоняет все пробы): снят с пути PR в ночь (замер CI 2026-09-03, #462)
def test_every_declared_probe_of_the_kit_kills_its_mutant():
    """ГЛАВНЫЙ тест этой работы: охрана каждого механизма кита действительно чем-то проверяется.

    Это не про аккуратность автора: выживший мутант означает, что механизм держится на честном слове
    и его можно молча снести, оставив контур зелёным. Ровно тот класс, который 11 джоб CI не видят.
    """
    # Выпуск делит реестр между машинами: AI_OPS_MUTATION_SHARD=K/N (2026-12-07). Без переменной —
    # весь реестр, как в nightly-quality.
    probes = mp.load_probes(PKG_ROOT)
    spec = os.environ.get("AI_OPS_MUTATION_SHARD", "")
    ids = mp.shard_ids(probes, *map(int, spec.split("/"))) if spec else [p["id"] for p in probes]
    assert ids, f"часть {spec} пуста — проверять нечего"
    rep = mp.run(PKG_ROOT, only=ids, workers=4)

    assert rep["checked"] == len(ids), "часть реестра потеряна при распределении"
    assert rep["checked"] > 0, "реестр проб пуст — контур ничего не охраняет"
    assert rep["survived"] == [], (
        f"мутанты ВЫЖИЛИ (охрана не проверяется ничем): {rep['survived']}")
    assert rep["not_verified"] == [], (
        f"пробы не проверены — неизвестность не считается успехом: {rep['not_verified']}")


def test_a_killed_mutant_is_reported_as_killed(tmp_path):
    """Механизм отличает убитого мутанта от выжившего на настоящем прогоне, а не по обещанию."""
    root = _probes(_mini_repo(tmp_path))

    rep = mp.run(root, python=sys.executable)

    assert [p["outcome"] for p in rep["probes"]] == ["killed"], rep["probes"]
    assert rep["survived"] == [] and rep["not_verified"] == []
    assert rep["probes"][0]["execution"]["failed_tests"] == [
        "tests.test_guarded::test_none_is_refused"]


# ─── fail-closed ───────────────────────────────────────────────────────────────────────────────

def test_a_surviving_mutant_is_named_not_swallowed(tmp_path):
    """Тест, не проверяющий охрану, ловится: мутант выжил -> это ДЕФЕКТ, а не «всё зелено».

    Здесь тест проверяет ровно то, что мутация не меняет («ок» при непустом значении), — так и
    выглядят восемь правок дня, которые «были покрыты тестами».
    """
    weak_test = 'from guarded import keep\n\ndef test_ok_path():\n    assert keep(1) == "ок"\n'
    root = _probes(_mini_repo(tmp_path, test_body=weak_test))

    rep = mp.run(root, python=sys.executable)

    assert rep["survived"] == ["guard-refuses-none"], rep["probes"]
    assert "не проверяется" in rep["probes"][0]["reason"]


def test_a_red_baseline_is_not_a_killed_mutant(tmp_path):
    """Красная база — «не проверено», а не «мутант убит»: тест падал бы и без мутации.

    Без этого различения механизм давал бы самый вредный вид зелёного: чем хуже тесты, тем «лучше»
    результат проб. Тот же инвариант, что `unavailable != 0`.
    """
    broken = 'from guarded import keep\n\ndef test_broken():\n    assert keep(1) == "не то"\n'
    root = _probes(_mini_repo(tmp_path, test_body=broken))

    rep = mp.run(root, python=sys.executable)

    assert rep["not_verified"] == ["guard-refuses-none"], rep["probes"]
    assert "базовый прогон КРАСНЫЙ" in rep["probes"][0]["reason"]


def test_an_ambiguous_or_missing_pattern_is_not_verified(tmp_path):
    """Образец, встречающийся дважды или ноль раз, — неоднозначная мутация, а не успех."""
    twice = GUARDED + '\ndef also(value):\n    if value is None:\n        return "отказ"\n'
    root = _probes(_mini_repo(tmp_path, guard_body=twice))
    rep = mp.run(root, python=sys.executable)
    assert rep["not_verified"] == ["guard-refuses-none"]
    assert "встречается 2" in rep["probes"][0]["reason"]

    gone = _probes(_mini_repo(tmp_path / "b", guard_body='def keep(v):\n    return "ок"\n'))
    rep2 = mp.run(gone, python=sys.executable)
    assert rep2["not_verified"] == ["guard-refuses-none"], rep2["probes"]


def test_the_registry_catches_a_pattern_that_drifted_from_the_code():
    """Быстрая половина контура: реестр не может молча отстать от кода.

    Проба, чей образец больше не встречается, ничего не проверяет — и это ровно тот способ, которым
    механизм проверок умирает незаметно. Валидатор обязан назвать это ошибкой.
    """
    drifted = {"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "p", "file": "VERSION", "find": "такой строки в файле нет",
         "replace_with": "x", "tests": ["tests/unit/test_mutation_probe.py"], "why": "почему"}]}

    errors = vmp.check(drifted, root=PKG_ROOT)

    assert any("НЕ НАЙДЕН" in e for e in errors), errors


def test_a_probe_without_a_reason_is_rejected():
    """Проба без `why` через месяц станет обрядом, который снимут первым."""
    errors = vmp.check({"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "p", "file": "VERSION", "find": "0", "replace_with": "1", "tests": []}]})

    assert any("why" in e for e in errors), errors


def test_a_mechanism_with_guards_but_no_seam_probe_is_rejected():
    """ТРЕБОВАНИЕ ПРИЁМКИ: у механизма с охранными пробами обязана быть проба ШВА.

    Охранная проба доказывает, что проверка ВНУТРИ механизма чем-то проверяется. Она не доказывает,
    что механизм кто-то ЗОВЁТ. Оба дефекта дня были именно такими: сверки критериев не существовало, а
    отчёт сообщал `delivered`; после разноса плана `ai-ops next` перестал советовать работу, потому что
    историю не подали потребителю. Механизм в обоих случаях был исправен — шов нет.
    """
    only_guards = {"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "g", "kind": "guard", "file": "mech.py", "find": "a", "replace_with": "b",
         "tests": ["t"], "why": "охрана"}]}

    errors = vmp.check(only_guards)

    assert any("НЕТ пробы шва" in e and "mech.py" in e for e in errors), errors


def test_a_seam_probe_in_the_consumer_covers_the_mechanism():
    """Шовная проба живёт в ПОТРЕБИТЕЛЕ и называет, вызов чего защищает (`covers`).

    Иначе правило требовало бы ломать вызов внутри самого механизма — то есть ровно не то, что нужно
    проверить: вызов приходит извне.
    """
    ok = {"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "g", "kind": "guard", "file": "mech.py", "find": "a", "replace_with": "b",
         "tests": ["t"], "why": "охрана"},
        {"id": "s", "kind": "seam", "covers": ["mech.py"], "file": "consumer.py",
         "find": "call(", "replace_with": "skip(", "tests": ["t2"], "why": "шов"}]}

    assert [e for e in vmp.check(ok) if "шва" in e] == []

    # Шов без `covers` — ошибка: он ломается в ПОТРЕБИТЕЛЕ, а защищает другой механизм, и без
    # `covers` реестр не отвечает, вызов чего именно проверяется.
    no_covers = {"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "s", "kind": "seam", "file": "consumer.py", "find": "a", "replace_with": "b",
         "tests": ["t"], "why": "шов"}]}
    assert any("без covers" in e for e in vmp.check(no_covers)), vmp.check(no_covers)
    wrong = {"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "g", "kind": "guard", "covers": ["mech.py"], "file": "mech.py", "find": "a",
         "replace_with": "b", "tests": ["t"], "why": "охрана"}]}
    assert any("covers указан при kind=guard" in e for e in vmp.check(wrong)), vmp.check(wrong)


def test_an_unknown_probe_kind_is_rejected():
    """Вид пробы вне словаря — не «наверное guard», а ошибка: тихое приведение скрыло бы опечатку."""
    errors = vmp.check({"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "p", "kind": "shov", "file": "m.py", "find": "a", "replace_with": "b",
         "tests": ["t"], "why": "почему"}]})

    assert any("kind 'shov'" in e for e in errors), errors


def test_a_mutation_that_changes_nothing_is_rejected():
    """`replace_with` == `find`: такой мутант «убит» всегда, и проба лжёт о защите."""
    errors = vmp.check({"schema_version": 1, "kind": "mutation-probes", "probes": [
        {"id": "p", "file": "VERSION", "find": "0", "replace_with": "0",
         "tests": ["t"], "why": "почему"}]})

    assert any("ничего не меняет" in e for e in errors), errors


# ─── side-effect proof ─────────────────────────────────────────────────────────────────────────

def test_the_run_does_not_touch_the_tree_it_checks(tmp_path):
    """Прогон, который может испортить проверяемое дерево, в контур не годится.

    Замер: за 14.08.2026 правка «на месте» дважды оставляла мутацию в рабочем дереве после
    исключения, и один раз это заметилось только сверкой с бэкапом. Поэтому мутация живёт в копии,
    и это проверяется побайтово — ПРЕЖДЕ, чем смотреть на вердикт прогона.
    """
    root = _probes(_mini_repo(tmp_path))
    before = {p.relative_to(root): p.read_bytes()
              for p in root.rglob("*") if p.is_file()}

    rep = mp.run(root, python=sys.executable)

    after = {p.relative_to(root): p.read_bytes()
             for p in root.rglob("*") if p.is_file() and "__pycache__" not in str(p)}
    for rel, data in before.items():
        assert after.get(rel) == data, f"прогон изменил {rel} в проверяемом дереве"
    assert rep["probes"], "нечего проверять — тест смотрит не на тот прогон"


def test_only_selected_probes_run_when_asked(tmp_path):
    """`--only` сужает прогон: иначе локальная проверка одной охраны стоила бы всего реестра."""
    root = _probes(_mini_repo(tmp_path))

    rep = mp.run(root, only=["takoj-proby-net"], python=sys.executable)

    assert rep["checked"] == 0 and rep["survived"] == []


def test_parallel_private_copies_match_serial_outcomes_and_preserve_source(tmp_path):
    root = _probes(_mini_repo(tmp_path))
    (root / "tests/test_second.py").write_text('from guarded import keep\ndef test_ok(): assert keep(1) == "ок"\n', encoding="utf-8")
    registry = root / "quality/mutation-probes.yaml"
    doc = yaml.safe_load(registry.read_text(encoding="utf-8"))
    doc["probes"].append({"id": "ok-return", "file": "guarded.py", "find": 'return "ок"',
                          "replace_with": 'return "сломано"', "tests": ["tests/test_second.py"], "why": "return"})
    registry.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
    before = (root / "guarded.py").read_bytes()
    serial = mp.run(root, python=sys.executable, workers=1)
    parallel = mp.run(root, python=sys.executable, workers=2)
    assert parallel == serial
    assert [p["id"] for p in parallel["probes"]] == ["guard-refuses-none", "ok-return"]
    assert [p["outcome"] for p in parallel["probes"]] == ["killed", "killed"]
    assert (root / "guarded.py").read_bytes() == before


@pytest.mark.parametrize("workers", [0, 5, True, 1.5])
def test_invalid_parallelism_refuses_before_execution(tmp_path, workers):
    with pytest.raises(ValueError, match="workers"):
        mp.run(tmp_path, workers=workers)


def test_mutant_timeout_is_unknown_not_killed(tmp_path, monkeypatch):
    root = _probes(_mini_repo(tmp_path))
    green = {"executed": 1, "failed_tests": [], "errors": 0, "unsupported": 0}
    calls = iter([(0, "baseline green", green), (124, "timeout", None)])
    monkeypatch.setattr(mp, "_pytest", lambda *args: next(calls))
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"]
    assert result["probes"][0]["outcome"] == "not_verified"


def test_mutation_target_cannot_escape_copy(tmp_path):
    root = _probes(_mini_repo(tmp_path / "repo"), file="../external.py")
    external = tmp_path / "external.py"
    external.write_text(GUARDED, encoding="utf-8")
    result = mp.run(root, workers=2)
    assert result["not_verified"] == ["guard-refuses-none"]
    assert external.read_text(encoding="utf-8") == GUARDED


@pytest.mark.parametrize("directory", ["build", "dist"])
def test_generated_output_does_not_contaminate_mutation_copy(tmp_path, directory):
    source = ("from pathlib import Path\nfrom guarded import keep\n"
              f"def test_guard():\n    assert not Path('{directory}').exists()\n"
              "    assert keep(None) == 'отказ'\n")
    root = _probes(_mini_repo(tmp_path, test_body=source))
    generated = root / directory / "stale.py"
    generated.parent.mkdir()
    generated.write_text("stale = 1\n", encoding="utf-8")
    assert generated.is_file()
    result = mp.run(root, python=sys.executable)
    assert result["checked"] == 1
    assert result["not_verified"] == [] and result["survived"] == []
    assert result["probes"][0]["outcome"] == "killed"
    assert generated.read_text(encoding="utf-8") == "stale = 1\n"
    assert (root / "guarded.py").read_text(encoding="utf-8") == GUARDED


@pytest.mark.parametrize("replacement", ["    if (:", "    if False:\n        break"])
@pytest.mark.parametrize("test_body", [TEST_SRC, '''def test_late_import():
    from guarded import keep
    assert keep(None) == "отказ"
'''])
def test_malformed_python_is_not_a_kill_even_with_late_import(tmp_path, test_body, replacement):
    root = _probes(_mini_repo(tmp_path, test_body=test_body), replace_with=replacement)
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result
    assert {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before


def test_collection_import_error_is_not_a_kill(tmp_path):
    root = _probes(_mini_repo(tmp_path), find='    return "ок"',
                   replace_with='    return "ок"\nraise ImportError("broken import")')
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result


@pytest.mark.parametrize("phase", ["setup", "teardown"])
def test_fixture_error_is_not_an_executed_failing_test(tmp_path, phase):
    body = ('import pytest\nfrom guarded import keep\n'
            '@pytest.fixture\ndef guard():\n'
            + ('    yield\n' if phase == "teardown" else '')
            + '    assert keep(None) == "отказ"\n'
            'def test_body(guard):\n    assert True\n')
    root = _probes(_mini_repo(tmp_path, test_body=body))
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result
    assert result["probes"][0]["execution"]["errors"] == 1


def test_collection_error_with_an_actual_failure_is_not_a_kill(tmp_path):
    root = _probes(_mini_repo(tmp_path), tests=["tests"])
    (root / "pytest.ini").write_text("[pytest]\naddopts = --continue-on-collection-errors\n", encoding="utf-8")
    (root / "tests/test_collection.py").write_text(
        'from guarded import keep\nassert keep(None) == "отказ"\n', encoding="utf-8")
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result
    assert result["probes"][0]["execution"]["failed_tests"]
    assert result["probes"][0]["execution"]["errors"] == 1


@pytest.mark.parametrize("failure", [
    'raise RuntimeError("internal")',
    'raise pytest.UsageError("usage")',
    'raise KeyboardInterrupt()',
    'items.clear()',
])
def test_pytest_infrastructure_failure_is_not_a_kill(tmp_path, failure):
    root = _probes(_mini_repo(tmp_path))
    (root / "conftest.py").write_text(
        'import pytest\nfrom guarded import keep\n'
        'def pytest_collection_modifyitems(items):\n'
        '    if keep(None) != "отказ":\n'
        f'        {failure}\n', encoding="utf-8")
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result


@pytest.mark.parametrize("addopts", ["--collect-only", ""])
def test_no_executed_baseline_cannot_verify_mutation(tmp_path, addopts):
    body = TEST_SRC if addopts else 'import pytest\ndef test_skip():\n    pytest.skip("skip")\n'
    root = _probes(_mini_repo(tmp_path, test_body=body))
    (root / "pytest.ini").write_text(f"[pytest]\naddopts = {addopts}\n", encoding="utf-8")
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result


def test_skipped_mutant_is_not_a_survivor(tmp_path):
    root = _probes(_mini_repo(tmp_path, test_body='''import pytest
from guarded import keep
def test_guard():
    if keep(None) != "отказ":
        pytest.skip("mutation skipped verification")
    assert keep(None) == "отказ"
'''))
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result
    assert result["survived"] == []


@pytest.mark.parametrize("report", [None, "<not-xml", "<unrelated/>"])
def test_missing_or_malformed_execution_report_cannot_prove_kill(tmp_path, monkeypatch, report):
    from types import SimpleNamespace
    root = _probes(_mini_repo(tmp_path))
    original = mp.subprocess.run
    def run(cmd, **kwargs):
        if 'if False:' not in (Path(kwargs["cwd"]) / "guarded.py").read_text(encoding="utf-8"):
            return original(cmd, **kwargs)
        report_path = Path(cmd[cmd.index("--junitxml") + 1])
        assert not report_path.exists(), "stale baseline report reused"
        assert not report_path.is_relative_to(root), "report writes to original tree"
        if report is not None:
            report_path.write_text(report, encoding="utf-8")
        return SimpleNamespace(returncode=1, stdout="1 failed", stderr="")
    monkeypatch.setattr(mp.subprocess, "run", run)
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result


def test_import_error_inside_executed_test_call_is_a_kill(tmp_path):
    root = _probes(_mini_repo(tmp_path, test_body='''def test_import():
    from guarded import keep
    assert keep(None) == "отказ"
'''), find='    return "ок"',
        replace_with='    return "ок"\nraise ImportError("broken import")')
    result = mp.run(root)
    assert result["probes"][0]["outcome"] == "killed", result
    assert result["probes"][0]["execution"]["failed_tests"] == ["tests.test_guarded::test_import"]


@pytest.mark.parametrize("phase", ["setUp", "tearDown", "test_body"])
def test_unittest_lifecycle_cannot_be_mistaken_for_test_body(tmp_path, phase):
    body = ('import unittest\nfrom guarded import keep\nclass TestGuard(unittest.TestCase):\n'
            f'    def {phase}(self):\n        assert keep(None) == "отказ"\n')
    if phase != "test_body":
        body += '    def test_body(self):\n        assert True\n'
    root = _probes(_mini_repo(tmp_path, test_body=body))
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result
    assert "unittest" in result["probes"][0]["reason"]


def test_missing_item_kind_evidence_is_not_silently_accepted(tmp_path):
    root = _probes(_mini_repo(tmp_path))
    (root / "conftest.py").write_text(
        "import pytest\n@pytest.hookimpl(trylast=True)\n"
        "def pytest_collection_modifyitems(items):\n"
        "    for item in items:\n        item.user_properties.clear()\n", encoding="utf-8")
    result = mp.run(root)
    assert result["not_verified"] == ["guard-refuses-none"], result


@pytest.mark.parametrize("n", [1, 2, 3, 5])
def test_release_shards_cover_the_registry_exactly_once(n):
    """Части выпуска вместе дают весь реестр проб, ни одна проба не теряется и не идёт дважды."""
    probes = mp.load_probes(PKG_ROOT)
    parts = [mp.shard_ids(probes, k, n) for k in range(1, n + 1)]
    flat = [i for part in parts for i in part]
    assert sorted(flat) == sorted(p["id"] for p in probes)
    assert len(flat) == len(set(flat))


@pytest.mark.parametrize("k, n", [(0, 3), (4, 3), (1, 0)])
def test_release_shard_out_of_range_is_refused(k, n):
    with pytest.raises(ValueError):
        mp.shard_ids(mp.load_probes(PKG_ROOT), k, n)
