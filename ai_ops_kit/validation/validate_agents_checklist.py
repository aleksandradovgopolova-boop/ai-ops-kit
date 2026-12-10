#!/usr/bin/env python3
"""Инвариант: проверки запускаются ТОЛЬКО через pytest (v3.30).

Прежняя роль этого валидатора — ловить дрейф между списком команд в чеклисте и командами в CI.
Списка больше нет: 201 команда переехала в pytest, чеклист сводится к `./scripts/check-full.sh`.
Валидатор перенаправлен на инвариант, который этот переезд защищает: CI не имеет права запускать
проверки в обход pytest, иначе дубль и рассинхрон вернутся — за одну сессию их ловили трижды.

Разрешено: pytest в любом виде, скрипты групп (они сами вызывают pytest), установка зависимостей,
служебные шаги. Запрещено: прямой запуск валидатора или инструмента как проверки.

  validate_agents_checklist.py [--json]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

PKG = next((_p for _p in Path(__file__).resolve().parents if (_p / "VERSION").is_file()),
            Path(__file__).resolve().parents[1])
WORKFLOWS = PKG / ".github" / "workflows"

# Шаги, которые не являются проверками и потому не обязаны идти через pytest.
ALLOWED = (
    re.compile(r"^python3?\s+-m\s+pytest\b"),
    re.compile(r"^bash\s+\.github/ci-groups/"),
    # Установка зависимости — не проверка, и это уже было объявлено. Но образец знал только
    # голое `pip install`, а канонический способ — `python -m pip install`: он ставит пакет
    # ИМЕННО в тот интерпретатор, которым потом запускают, и потому рекомендован. Первая же
    # джоба, написанная канонически, объявлялась нарушением инварианта. Правило говорило одно,
    # образец проверял другое.
    re.compile(r"^(?:python3?\s+-m\s+)?pip\s+install\b"),
    re.compile(r"^\./scripts/check-(fast|full)\.sh"),
    # Security scan — детерминированный сканер, не pytest-тест. CI-джоба запускает его напрямую
    # против диффа PR. Обёртка в pytest бессмысленна: сканер сам fail-closed и тестируется
    # отдельными юнит-тестами (test_kit_security_scan_job).
    re.compile(r"^python3?\s+ai_ops_kit/security/security_scan\.py\b"),
    # Параллельная безопасность — тот же класс, что security_scan: детерминированная проверка
    # ДИФФА PR (смешал ли PR код с координационным файлом), а не pytest-тест. Зовётся напрямую
    # с `--base`; логика покрыта юнит-тестами (test_parallel_safety), проводка — отдельным
    # тестом джобы (test_kit_parallel_safety_job).
    re.compile(r"^python3?\s+ai_ops_kit/validation/validate_parallel_safety\.py\b"),
    # Размер PR — тот же класс: детерминированная проверка ДИФФА PR (не пробил ли PR потолок
    # размера из quality/pr-budget.yaml), а не pytest-тест. Зовётся напрямую с `--base` (advisory,
    # без --strict — обкатка non-blocking). Логика покрыта юнит-тестами (test_pr_size), проводка —
    # отдельным тестом джобы (test_kit_pr_size_job).
    re.compile(r"^python3?\s+ai_ops_kit/validation/validate_pr_size\.py\b"),
    # Доставляемый footprint итога слияния — тот же класс: детерминированная проверка ИТОГА слияния
    # PR с origin/main (объём пересечения дерева-итога с managed_set против потолка volume_bytes), а
    # не pytest-тест. Зовётся напрямую с `--base origin/main` (advisory, без --strict — non-blocking).
    # Логика покрыта юнит-тестами (test_merge_preview, test_delivery_footprint_warning), проводка —
    # тестом в test_merge_preview. Оркестратор живёт в installer/ (он один видит и merge-preview, и
    # managed_set), поэтому путь — installer/, а не ai_ops_kit/.
    re.compile(r"^python3?\s+installer/delivered_merge_footprint\.py\b"),
    # Ночной дельта-обзор — операционная джоба, а не проверка: он ПРОИЗВОДИТ бриф владельцу
    # (читает историю git, пишет бриф в файловую систему и в сводку прогона) по расписанию, и
    # обернуть его в pytest нельзя — у него нет вердикта pass/fail, есть доставка. Логика обзора
    # покрыта юнит-тестами (test_nightly_review), проводка расписания — тестом генератора
    # workflow там же. Путь допускает префикс дочки `.ai/managed/` (в дочке скрипт едет из поставки).
    re.compile(r"^python3?\s+(?:\.ai/managed/)?ai_ops_kit/intelligence/nightly_review\.py\b"),
    # Ночная сверка issue-трекера с роадмапом — операционная джоба, а не проверка: она ПРОИЗВОДИТ
    # побочный эффект (заводит/обновляет/закрывает GitHub Issues по расписанию), у неё нет вердикта
    # pass/fail, обернуть в pytest нельзя. Логика сверки покрыта юнит-тестами (test_roadmap_issue_sync),
    # ядро — чистая функция на инъектируемом порте.
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.cli\.ai_ops_cli\s+roadmap\s+sync-issues\b"),
    # Ночной показ задач-кандидатов — операционная джоба, а не проверка: она ПОКАЗЫВАЕТ владельцу
    # непокрытые направления роадмапа и открытые находки в сводке прогона по расписанию, у неё нет
    # вердикта pass/fail и она НИЧЕГО не пишет (только чтение; принимает кандидатов владелец через
    # `candidates accept`). Обернуть в pytest нельзя — есть показ, нет вердикта. Логика проекций
    # покрыта юнит-тестами (test_candidate_intake), ядро — чистые функции слоя intelligence.
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.cli\.ai_ops_cli\s+candidates\b"),
    # Сборка пульта состояния — операционная джоба, а не проверка: она ПРОИЗВОДИТ
    # dashboard/data.json (свежие показатели для публикуемого пульта) из источников истины и
    # открытых задач, у неё нет вердикта pass/fail, обернуть в pytest нельзя. Зовётся по
    # расписанию/на push/вручную из workflow `status-dashboard` перед публикацией на GitHub Pages.
    re.compile(r"^python3?\s+dashboard/build_data\.py\b"),
    # Гейт скорости и памяти (#1409, схема принята владельцем 18.11.2026): вердикт выносит ЗАМЕР
    # настоящих прогонов базы и кандидата на одной машине, а не проверка кода — в pytest его не
    # обернуть (тест не должен зависеть от скорости runner). Логика сравнения покрыта
    # tests/unit/test_perf_gate.py. Разрешены ровно обёртка lease и сам `perf_gate pair`.
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.devtools\.host_resource_cli\s+--owner\s+\"ci-perf-"),
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.devtools\.perf_gate\s+pair\b"),
    # Привязка покрытия к исходникам (#1387): не проверка, а запись provenance замера покрытия для
    # CRAP — снимок хешей до тестов и сверка после. Вердикта о коде нет; логика —
    # tests/unit/test_coverage_binding.py.
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.devtools\.coverage_binding\s+(snapshot|bind)\b"),
    # Показ CRAP-находок в сводке ночного покрытия (#1387): рекомендательный отчёт по готовому
    # замеру, вердикт не блокирует прогон. Логика — tests/unit/test_crap_score.py.
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.devtools\.crap_score\s+--coverage\b"),
    # Решение выпуска «брать ли полный набор из PR» (2026-12-07): не проверка кода, а сверка дерева
    # main с деревом PR и чтение итогов уже прошедшего прогона через API. Сам набор гоняет pytest;
    # логика решения — tests/unit/test_release_pr_gate.py.
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.devtools\.release_pr_gate\s"),
    # Формат новых коммитов в PR (release gate): детерминированный вызов `cz check` по не-merge
    # коммитам в диапазоне base..HEAD. Логика — tests/unit/test_commit_format_check.py и
    # tests/unit/test_release_gates.py; pytest-only инвариант — test_kit_pr_size_job /
    # test_validator_runtime_contract (validate_agents_checklist).
    re.compile(r"^python3?\s+-m\s+ai_ops_kit\.devtools\.commit_format_check\b"),
)

# Workflow целиком операционный: ручной замер, который ПРОИЗВОДИТ сырые данные (артефакты прогона),
# а не выносит вердикт о коде. Освобождение действует, только пока запуск возможен ИСКЛЮЧИТЕЛЬНО
# вручную (workflow_dispatch): с любым автоматическим триггером он стал бы проверкой мимо pytest,
# и его команды снова считаются нарушением.
MANUAL_OPERATIONAL_WORKFLOWS = frozenset({"performance-baseline.yml"})


def _manual_only(doc) -> bool:
    """Запускается ли workflow только вручную. YAML читает ключ `on` как булево True."""
    triggers = doc.get("on", doc.get(True))
    if isinstance(triggers, str):
        return triggers == "workflow_dispatch"
    if isinstance(triggers, (list, dict)):
        return list(triggers) == ["workflow_dispatch"]
    return False


def offending_commands(root: Path = PKG):
    """Команды в workflow, которые запускают проверку мимо pytest."""
    bad = []
    for wf in sorted((root / ".github" / "workflows").glob("*.yml")):
        try:
            doc = yaml.safe_load(wf.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as e:
            bad.append((wf.name, f"нечитаемый YAML: {e}"))
            continue
        if wf.name in MANUAL_OPERATIONAL_WORKFLOWS and _manual_only(doc):
            continue
        for job in (doc.get("jobs") or {}).values():
            for step in (job.get("steps") or []):
                run = step.get("run")
                if not isinstance(run, str):
                    continue
                for raw in run.splitlines():
                    line = raw.strip()
                    if not line.startswith(("python3 ", "python ")):
                        continue
                    if any(p.match(line) for p in ALLOWED):
                        continue
                    bad.append((wf.name, line))
    return bad


def main(argv):
    bad = offending_commands()
    if "--json" in argv:
        print(json.dumps({"kind": "pytest-only-invariant",
                          "offending": [{"workflow": w, "command": c} for w, c in bad]},
                         ensure_ascii=False, indent=2))
        return 1 if bad else 0
    if bad:
        print(f"PYTEST-ONLY-DRIFT: {len(bad)} проверок запускаются мимо pytest:")
        for w, c in bad:
            print(f"  {w}: {c}")
        print("  перенеси проверку в tests/ — она попадёт в свою группу CI сама")
        return 1
    print("PYTEST-ONLY-OK: CI запускает проверки только через pytest.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
