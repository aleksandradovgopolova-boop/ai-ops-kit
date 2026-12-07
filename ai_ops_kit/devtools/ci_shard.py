"""Разбиение быстрого набора CI на N групп по файлам, ровно по времени (2026-12-07).

Прежде `fast` делился на две группы буквами имён тестов (`-k "test_r or test_s …"`). К декабрю набор
вырос с 5 600 до 11 400 тестов, обе группы шли по 9+ мин, а деление буквами на большее число групп
не держится: баланс зависит от того, как авторы называют функции.

Здесь группа — набор ФАЙЛОВ. Каждый файл попадает ровно в одну группу (партиция полная и
непересекающаяся по построению: назначение — функция от списка файлов). Файлы с замеренным временем
(`quality/ci-shard-weights.json`) раскладываются жадно от тяжёлого к лёгкому в наименее загруженную группу;
файлы без замера — после них, по имени, с весом-медианой, поэтому новый файл не двигает старые.
Все группы гонят одну и ту же команду pytest и отличаются только `--ci-shard K/N`, значит видят один
и тот же список файлов и делят его одинаково.

Обновить веса после заметного сдвига: прогнать набор с `--junitxml` и
`python3 -m ai_ops_kit.devtools.ci_shard refresh отчёт.xml [...]`.
"""
from __future__ import annotations

import json
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

WEIGHTS = Path(__file__).resolve().parents[2] / "quality" / "ci-shard-weights.json"
MIN_WEIGHT = 0.1


def parse(spec: str) -> tuple[int, int]:
    """'2/4' -> (2, 4); номер группы с единицы."""
    k, _, n = spec.partition("/")
    ki, ni = int(k), int(n)
    if not (ni >= 1 and 1 <= ki <= ni):
        raise ValueError(f"--ci-shard ждёт K/N с 1 ≤ K ≤ N, получено {spec!r}")
    return ki, ni


def load_weights(path: Path = WEIGHTS) -> dict[str, float]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def assign(files, weights: dict[str, float], n: int) -> dict[str, int]:
    """Файл -> номер группы (1..n). Детерминированно: зависит только от списка файлов и весов."""
    files = sorted(set(files))
    known = sorted((f for f in files if f in weights), key=lambda f: (-weights[f], f))
    unknown = [f for f in files if f not in weights]
    default = statistics.median(weights.values()) if weights else 1.0
    load = [0.0] * n
    out: dict[str, int] = {}
    for f in known + unknown:
        i = load.index(min(load))
        out[f] = i + 1
        # Пол 0.1 c: файл с замером 0.0 иначе не сдвигает нагрузку, и все следующие уходят в ту же группу.
        load[i] += max(weights.get(f, default), MIN_WEIGHT)
    return out


def refresh(reports: list[str], path: Path = WEIGHTS) -> dict[str, float]:
    """Секунды по файлам из junit-отчётов (classname -> путь модуля)."""
    per: dict[str, float] = {}
    for rep in reports:
        for case in ET.parse(rep).getroot().iter("testcase"):
            parts = [p for p in case.get("classname", "").split(".") if not p[:1].isupper()]
            key = "/".join(parts) + ".py"
            per[key] = per.get(key, 0.0) + float(case.get("time", 0) or 0)
    weights = {f: round(t, 1) for f, t in sorted(per.items())}
    path.write_text(json.dumps(weights, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    return weights


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "refresh":
        sys.exit("использование: python3 -m ai_ops_kit.devtools.ci_shard refresh отчёт.xml [...]")
    print(f"весов: {len(refresh(sys.argv[2:]))}")
