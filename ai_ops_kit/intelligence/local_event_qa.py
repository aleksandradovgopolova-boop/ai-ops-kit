"""Проверка двух локальных снимков синтетического события kit.probe.

python -m ai_ops_kit.intelligence.event_arrival --local-qa DIR REVISION RUN START END
REVISION — полный git SHA, RUN — одноразовый ID (32 hex), границы UTC
YYYY-MM-DDTHH:MM:SSZ, [START, END). Оператор выделяет отдельное окно и запуск.
Из своего тестового приёмника и отдельно из представления панели экспортировать
receiver.json и dashboard.json в DIR. Общая форма обоих снимков:

{"source":"receiver","scope":"synthetic/kit.probe","revision":"…","run":"…","start":"…","end":"…",
 "rows":[{"probe":"a","cohort":"control"},{"probe":"b","cohort":"variant"},
         {"probe":"c","cohort":"variant"}]}

source — receiver или dashboard соответственно. rows — весь payload приёмника без фильтрации полей или проекция панели на
probe/cohort соответственно. Только синтетические данные. Источник и полнота
выгрузки на стороне оператора. Проверка закрытого словаря значений относится
лишь к этим трём пробам. Она не удостоверяет источник, продуктовый эффект или
отсутствие персональных данных в других событиях. Live-гейт снимки не читает.
"""
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

_EXPECTED = {"a": "control", "b": "variant", "c": "variant"}
_SCOPE = "synthetic/kit.probe"


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _rows(path, binding):
    try:
        doc = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict):
        return None
    rows = doc.pop("rows", None)
    if doc != {**binding, "source": path.stem} or not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return None
    return rows


def _pairs(rows):
    return Counter((row.get("probe"), row.get("cohort")) for row in rows
                   if isinstance(row.get("probe"), str) and isinstance(row.get("cohort"), str))


def _valid_time(value):
    try:
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        return datetime.strptime(value, fmt).strftime(fmt) == value
    except ValueError:
        return False


def assess(root, revision, run, start, end):
    """Тот же трёхзначный формат, что у events_verified_live. Без вывода payload."""
    if not (re.fullmatch("[0-9a-f]{40}", revision) and re.fullmatch("[0-9a-f]{32}", run)
            and _valid_time(start) and _valid_time(end) and start < end):
        raise ValueError("invalid synthetic scope")
    binding = dict(scope=_SCOPE, revision=revision, run=run, start=start, end=end)
    events = _rows(Path(root) / "receiver.json", binding)
    panel = _rows(Path(root) / "dashboard.json", binding)
    privacy = cohort = dashboard = None
    if events:
        pairs = _pairs(events)
        complete = len(events) == len(_EXPECTED) and pairs == Counter(_EXPECTED.items())
        privacy = (len(events) == sum(pairs.values())
                   and all(set(row) == {"probe", "cohort"} for row in events)
                   and all(p in _EXPECTED and c in _EXPECTED.values() for p, c in pairs))
        cohort = complete
        coverage = Counter(p for p, _ in pairs.elements()) == Counter(_EXPECTED.keys())
        if privacy and not coverage:
            privacy = None
        if panel is not None and sum(pairs.values()) == len(events):
            dashboard = len(panel) == len(events) and _pairs(panel) == pairs
            if dashboard and not coverage:
                dashboard = None
    checks = []
    for name, met, reason in (
        ("no_pii_in_events", privacy, "closed synthetic payload vocabulary"),
        ("cohort_identification_works", cohort, "expected probe assignments"),
        ("dashboard_receives_data", dashboard, "panel matches received probe/cohort rows"),
    ):
        checks.append(dict(name=name, met=met, reason=reason if met is not None
                           else "missing or unusable matching observations"))
    return {**binding, "checks": checks}


def main(args):
    if len(args) != 5:
        print("usage: --local-qa DIR REVISION RUN START END")
        return 2
    try:
        report = assess(*args)
    except ValueError:
        print("invalid revision, run or UTC window")
        return 2
    print(json.dumps(report, indent=2))
    return 0 if all(c["met"] is True for c in report["checks"]) else 1
