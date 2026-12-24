#!/usr/bin/env python3
"""Оценка прогона фичи (v2.2) — «хорошо это или плохо» одной командой.

Собирает по каталогу функции честный отчёт:
  1. валидность blueprint (validate_feature_blueprint);
  2. покрытие стадий: заполнено / draft / planned / declined (с причинами) / файла нет;
  3. скелеты-пустышки: артефакт помечен done/draft, но содержимое не менялось
     после генерации (.generation.json);
  4. сверка с knowledge graph: если у feature-узла есть ребро delivered-by (релиз),
     а current_stage раньше release — реальность обогнала blueprint;
  5. retrospective и memory: закрыт ли цикл уроков.

Вердикт: PROBLEM-находки -> exit 1 (процесс не пройден честно), WARN — сигналы
для внимания, OK — прогон чист по форме. Качество СОДЕРЖАНИЯ артефактов оценивают
ревьюеры (gates), не скрипт.

Использование:  run_report.py <feature-dir> [--graph <graph.yaml>] [--json]
                           [--record [dir]]   — записать срез отчёта в историю
                                                (по умолчанию <child>/.ai/project/report-history/)
                run_report.py --selftest
История (JSONL, файл на ПРОГОН — report-history/<feature>/<run-id>.jsonl, #148)
коммитится с PR и служит сырьём для ai_ops_kit/intelligence/effect_metrics.py
(«метрики эффекта»). Требует pyyaml.
"""
from __future__ import annotations

# PEP 563: ленивые аннотации — `Path | None` (PEP 604) не вычисляется при импорте,
# поэтому модуль грузится и на Python 3.9 (дефолт macOS CommandLineTools).

import importlib.util
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from secrets import token_hex

import yaml

if __name__ == "__main__":
    sys.dont_write_bytecode = True  # сырая команда -m не пишет новый байткод managed

PKG = next((_p for _p in Path(__file__).resolve().parents if (_p / "VERSION").is_file()),
            Path(__file__).resolve().parents[1])
STAGES = ["discovery", "definition", "ux", "architecture", "delivery",
          "analytics", "documentation", "release", "monitoring", "adoption", "retrospective"]

# v3.30: загрузка ПО ПУТИ К ФАЙЛУ заменена обычным импортом. После переезда кода в пакеты
# ai_ops_kit/shared/generate_artifacts.py стал тонким алиасом, и spec_from_file_location поднимал пустую
# оболочку: подмену sys.modules внутри алиаса такая загрузка обходит, и модуль оставался без
# своих функций (AttributeError: module 'ga' has no attribute 'cmd_new'). Обычный импорт даёт
# настоящий модуль независимо от того, где физически лежит файл.
# Проверяющая логика feature-blueprint и кросс-артефактов живёт ВНИЗ, в пакете `checks` (слой
# primitives): рантайм зовёт её вниз, без восходящего ребра lifecycle -> validation (лента №5).
from ai_ops_kit.checks import feature_blueprint as vfb
from ai_ops_kit.checks import cross_artifacts as vca  # noqa: F401 — прежний экспорт
from ai_ops_kit.shared import generate_artifacts as ga  # noqa: F401 — прежний экспорт


# Совместимость: публичный отчёт и CLI остаются в прежнем модуле, проверка общая с WorkItem.
build_report = vfb.build_report
graph_findings = vfb.graph_findings


def find_child_root(feature_dir: Path):
    p = feature_dir
    for _ in range(8):
        if (p / ".ai-ops.yaml").exists():
            return p
        if p.parent == p:
            break
        p = p.parent
    return None


def record_report(r, feature_dir: Path, hist_dir: Path | None):
    """Записать компактный срез отчёта в историю — файл на прогон (JSONL).

    ШАРДИРОВАНИЕ ПО ПРОГОНУ (#148). Раньше все срезы фичи дописывались в общий
    `report-history/<feature>.jsonl` через `open("a")`. Этот файл коммитится с PR,
    поэтому два параллельных PR, дописавших строки, давали git-merge-конфликт
    (ровно known-conflict #148). Теперь каждый прогон пишется ОТДЕЛЬНЫМ файлом
    `report-history/<feature>/<run-id>.jsonl` (как уже сделано для claim-носителя):
    параллельные прогоны пишут в РАЗНЫЕ файлы -> их коммиты не конфликтуют.
    Читатели (`effect_metrics.load_history`) агрегируют все шарды каталога фичи и
    по-прежнему понимают старый плоский `<feature>.jsonl`, если он есть в дочке.
    """
    if hist_dir is None:
        base = find_child_root(feature_dir) or feature_dir.parent.parent
        hist_dir = base / ".ai" / "project" / "report-history"
    fid = Path(r["feature_dir"]).name
    shard_dir = hist_dir / fid
    shard_dir.mkdir(parents=True, exist_ok=True)
    # run-id: сортируемая метка времени + случайный суффикс, чтобы два прогона в одну
    # секунду (в т.ч. на разных машинах) писали в разные файлы и не затирали друг друга.
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{token_hex(4)}"
    entry = {
        "schema_version": 1,
        # run_id ЕДЕТ В САМ СРЕЗ: `ts` имеет секундную точность, поэтому два разных прогона в
        # одну секунду с одинаковым состоянием давали бы байт-идентичные строки — и дедуп
        # читателя (снимающий склейку merge=union плоского файла) ошибочно счёл бы их одним
        # прогоном. С run_id разные прогоны различимы, а настоящий дубль строки (копия одного
        # среза) по-прежнему совпадает целиком и снимается.
        "run_id": run_id,
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "feature": fid,
        "verdict": r["verdict"],
        "current_stage": r["current_stage"],
        "coverage": r["coverage"],
        "problems": sum(1 for lvl, _ in r["findings"] if lvl == "PROBLEM"),
        "warns": sum(1 for lvl, _ in r["findings"] if lvl == "WARN"),
    }
    out = shard_dir / f"{run_id}.jsonl"
    out.write_text(json.dumps(entry, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"срез записан: {out}")
    return out


def print_report(r):
    print(f"=== Оценка прогона: {Path(r['feature_dir']).name} "
          f"(current_stage={r['current_stage']}) ===")
    c = r["coverage"]
    print(f"покрытие артефактов: {c['filled']} заполнено, {c['declined']} declined (осознанно), "
          f"{c['skeletons']} скелетов, {c['missing_or_planned']} не начато — из {c['total']}")
    reached = STAGES[:STAGES.index(r["current_stage"]) + 1] if r["current_stage"] in STAGES else []
    for st in STAGES:
        row = r["stages"].get(st, {})
        if not any(row.values()):
            continue
        mark = "*" if st in reached else " "
        print(f"  {mark} {st:14} заполнено={row['filled']} declined={row['declined']} "
              f"planned={row['planned']} проблемных={row['draft_or_done_untouched'] + row['missing']}")
    if r["findings"]:
        print("находки:")
        for lvl, f in r["findings"]:
            print(f"  [{lvl}] {f}")
    print(f"ВЕРДИКТ: {r['verdict']}"
          + ("" if r["verdict"] == "OK" else " — детали выше; качество содержания оценивают ревьюеры (gates)"))


def main(argv):
    if not argv:
        print(__doc__)
        return 1
    feature_dir = Path(argv[0]).resolve()
    graph = Path(argv[argv.index("--graph") + 1]).resolve() if "--graph" in argv else None
    r = build_report(feature_dir, graph)
    if "--record" in argv:
        i = argv.index("--record")
        nxt = argv[i + 1] if i + 1 < len(argv) and not argv[i + 1].startswith("--") else None
        record_report(r, feature_dir, Path(nxt).resolve() if nxt else None)
    if "--json" in argv:
        print(json.dumps({**r, "findings": [list(f) for f in r["findings"]]},
                         ensure_ascii=False, indent=2))
    else:
        print_report(r)
    return 1 if r["verdict"] == "PROBLEM" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
