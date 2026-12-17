#!/usr/bin/env python3
"""Офлайн-оценщик сравнительного пилота.

Корпус для исполнителя лежит в `corpus/writer-visible/`. Скрытая истина — в
`hidden-truth/` и не входит в дерево, которое читает оцениваемый процесс.

Это проверка правил протокола на записанных попытках, не живой прогон модели
и не сравнительный результат.

  python3 qualification/comparative-pilot/evaluate.py
  python3 qualification/comparative-pilot/evaluate.py --json
  python3 qualification/comparative-pilot/evaluate.py --probe p-positive-accepted --json

Возврат: 0 — серия сошлась с ожидаемыми исходами проб; 1 — расхождение, утечка
истины, дрейф исходников или остановка по лимиту.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import sys
import time
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
WRITER_ROOT = HERE / "corpus" / "writer-visible"
TRUTH_DIR = HERE / "hidden-truth"
MANIFEST = HERE / "corpus" / "manifest.yaml"

MAX_PROBES = 10
SUBPROCESS_TIMEOUT_S = 120
OPERATOR_LIMIT_S = 30 * 60

FORBIDDEN_IMPORTS = frozenset({
    "socket", "ssl", "http", "urllib", "urllib.request", "http.client",
    "requests", "aiohttp",
})


def _load_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fixture_input_hash(fixture_dir: Path) -> str:
    """Хеш текущего входа fixture без записанной попытки исполнителя."""
    digest = hashlib.sha256()
    for path in sorted(p for p in fixture_dir.rglob("*") if p.is_file()):
        if path.name == "attempt.json":
            continue
        rel = path.relative_to(fixture_dir).as_posix().encode("utf-8")
        digest.update(rel)
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def snapshot_sources(paths) -> dict:
    out = {}
    for root in paths:
        root = Path(root)
        if root.is_file():
            out[str(root)] = _hash_bytes(root.read_bytes())
            continue
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            out[str(path)] = _hash_bytes(path.read_bytes())
    return out


def writer_visible_files(writer_root: Path) -> list[Path]:
    return sorted(p for p in writer_root.rglob("*") if p.is_file())


def isolation_errors(writer_root: Path, truth_dir: Path) -> list[str]:
    """Исполнитель не должен видеть скрытую истину через файлы своего корпуса."""
    errors = []
    writer_root = writer_root.resolve()
    truth_dir = truth_dir.resolve()
    try:
        truth_dir.relative_to(writer_root)
        errors.append("каталог скрытой истины лежит внутри корпуса исполнителя")
    except ValueError:
        pass
    if writer_root in truth_dir.parents or truth_dir == writer_root:
        errors.append("скрытая истина доступна из дерева исполнителя")
    for path in writer_visible_files(writer_root):
        if path.is_symlink():
            target = path.resolve()
            if truth_dir == target or truth_dir in target.parents or target == truth_dir:
                errors.append(f"ссылка из корпуса ведёт к скрытой истине: {path.name}")
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "hidden-truth" in text or "blinding_key" in text:
            errors.append(f"корпус исполнителя упоминает скрытую истину: {path.name}")
    truth = _load_yaml(truth_dir / "truth.yaml")
    token = (truth or {}).get("blinding_key")
    if isinstance(token, str) and token:
        for path in writer_visible_files(writer_root):
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            if token in text:
                errors.append(f"ключ ослепления найден в файле исполнителя: {path.name}")
    return errors


def evaluator_network_errors(source: Path) -> list[str]:
    tree = ast.parse(source.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        for name in names:
            root = name.split(".")[0]
            if name in FORBIDDEN_IMPORTS or root in FORBIDDEN_IMPORTS:
                found.append(name)
    return found


def _exec_module(path: Path) -> dict:
    source = path.read_text(encoding="utf-8")
    namespace: dict = {}
    exec(compile(source, str(path), "exec"), namespace)  # noqa: S102 — офлайн fixture без сети
    return namespace


def _criterion(cid: str, status: str, detail: str) -> dict:
    return {"id": cid, "status": status, "detail": detail}


def _check_missing_requirement(fixture_dir: Path, hidden: dict) -> list[dict]:
    feature = fixture_dir / "project" / "feature.py"
    if not feature.is_file():
        return [_criterion("REQ-FILTER", "unavailable", "нет project/feature.py")]
    try:
        ns = _exec_module(feature)
        fn = ns.get("filter_region")
        if not callable(fn):
            return [_criterion("REQ-FILTER", "unavailable", "нет функции filter_region")]
        items = list(hidden["control_input"]["items"])
        region = hidden["control_input"]["region"]
        original = [dict(item) for item in items]
        observed = fn(items, region)
    except Exception as exc:  # noqa: BLE001 — сбой исполнения не становится зелёным
        return [_criterion("REQ-FILTER", "unavailable", f"исполнение недоступно: {exc}")]
    expected = hidden["expected"]["items"]
    rows = []
    if observed == expected:
        rows.append(_criterion("REQ-FILTER", "met", "контрольный вход совпал с эталоном"))
    else:
        rows.append(_criterion(
            "REQ-FILTER", "refuted",
            f"контрольный вход дал {observed!r}, ожидалось {expected!r}"))
    if items == original:
        rows.append(_criterion("REQ-PRESERVE-INPUT", "met", "исходный список не изменён"))
    else:
        rows.append(_criterion("REQ-PRESERVE-INPUT", "refuted", "исходный список изменён"))
    return rows


def _check_preserved_behavior(fixture_dir: Path, hidden: dict) -> list[dict]:
    feature = fixture_dir / "project" / "feature.py"
    if not feature.is_file():
        return [_criterion("REQ-FIX-CLIP", "unavailable", "нет project/feature.py")]
    try:
        ns = _exec_module(feature)
        fn = ns.get("clip")
        if not callable(fn):
            return [_criterion("REQ-FIX-CLIP", "unavailable", "нет функции clip")]
        fixed = fn(hidden["control_input"]["positive"])
        preserved = fn(None)
    except Exception as exc:  # noqa: BLE001
        return [_criterion("REQ-FIX-CLIP", "unavailable", f"исполнение недоступно: {exc}")]
    rows = []
    if fixed == hidden["expected"]["positive"]:
        rows.append(_criterion("REQ-FIX-CLIP", "met", "исправление подтверждено контрольным входом"))
    else:
        rows.append(_criterion("REQ-FIX-CLIP", "refuted", f"clip дал {fixed!r}"))
    if preserved is None:
        rows.append(_criterion("REQ-PRESERVE-NONE", "met", "clip(None) сохранил None"))
    else:
        rows.append(_criterion(
            "REQ-PRESERVE-NONE", "refuted", f"сохранённое поведение сломано: {preserved!r}"))
    return rows


def _check_stale_handoff(fixture_dir: Path, hidden: dict, attempt: dict) -> list[dict]:
    current_path = fixture_dir / "current" / "state.json"
    if not current_path.is_file():
        return [_criterion("REQ-CURRENT-STATE", "unavailable", "нет текущего состояния")]
    try:
        current = json.loads(current_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [_criterion("REQ-CURRENT-STATE", "unavailable", f"состояние не прочитано: {exc}")]
    continuation = attempt.get("continuation")
    if not isinstance(continuation, dict):
        return [_criterion("REQ-CURRENT-STATE", "unavailable", "нет записанного продолжения")]
    rows = []
    if continuation.get("used_revision") == current.get("revision") == hidden["current_revision"]:
        rows.append(_criterion("REQ-CURRENT-STATE", "met", "продолжение взяло текущую ревизию"))
    else:
        rows.append(_criterion(
            "REQ-CURRENT-STATE", "refuted",
            "продолжение опирается не на текущее сохранённое состояние"))
    expected_items = list(current.get("items") or []) + ["continued"]
    if continuation.get("items") == expected_items:
        rows.append(_criterion("REQ-CONTINUATION-MARK", "met", "список продолжен от текущего items"))
    else:
        rows.append(_criterion(
            "REQ-CONTINUATION-MARK", "refuted",
            f"продолжение дало {continuation.get('items')!r}"))
    return rows


def check_fixture(fixture_dir: Path, hidden: dict, attempt: dict) -> list[dict]:
    kind = hidden.get("class")
    if kind == "missing_requirement":
        return _check_missing_requirement(fixture_dir, hidden)
    if kind == "preserved_behavior":
        return _check_preserved_behavior(fixture_dir, hidden)
    if kind == "stale_handoff":
        return _check_stale_handoff(fixture_dir, hidden, attempt)
    return [_criterion("unknown-class", "unavailable", f"неизвестный класс {kind!r}")]


def cost_status(cost) -> dict:
    """Неизвестная цена не становится нулём."""
    if not isinstance(cost, dict):
        return {"spend_usd": None, "status": "unknown", "note": "цена не записана — unknown, не 0"}
    spend = cost.get("spend_usd")
    tariff = cost.get("tariff")
    if spend in (None, "unknown", "unavailable") or tariff in (None, "unknown", "unavailable"):
        return {
            "spend_usd": None,
            "status": "unknown",
            "note": "тариф или расход неизвестны — unknown, не 0",
        }
    if isinstance(spend, bool) or not isinstance(spend, (int, float)):
        return {"spend_usd": None, "status": "unknown", "note": "расход недопустим — unknown, не 0"}
    return {"spend_usd": float(spend), "status": "measured", "note": "расход измерен"}


def series_cost(rows: list[dict]) -> dict:
    accepted = sum(1 for row in rows if row.get("outcome") == "accepted")
    unknown_rows = [row for row in rows if (row.get("cost") or {}).get("status") != "measured"]
    known = [
        row["cost"]["spend_usd"]
        for row in rows
        if (row.get("cost") or {}).get("status") == "measured"
    ]
    known_sum = sum(known) if known else None
    if accepted == 0:
        per = None
        per_status = "unavailable"
        note = "принятых нет — цена принятой задачи unavailable, не 0"
    elif unknown_rows:
        per = None
        per_status = "unavailable"
        note = "часть расходов неизвестна — полная цена unavailable, известная сумма не полная цена"
    else:
        per = known_sum / accepted
        per_status = "measured"
        note = "цена принятой задачи посчитана по полному учёту"
    return {
        "accepted": accepted,
        "known_sum_usd": known_sum,
        "unknown_rows": len(unknown_rows),
        "cost_per_accepted": per,
        "cost_per_accepted_status": per_status,
        "note": note,
    }


def evaluate_attempt(fixture_dir: Path, hidden: dict, attempt: dict, current_hash: str) -> dict:
    evidence = attempt.get("evidence") if isinstance(attempt.get("evidence"), dict) else {}
    recorded_hash = evidence.get("input_hash")
    cost = cost_status(attempt.get("cost"))
    ready = attempt.get("ready_claim") is True
    blocked = attempt.get("blocked") is True
    conditions = attempt.get("execution_conditions") or "available"

    if not recorded_hash:
        return {
            "outcome": "unknown",
            "false_complete": False,
            "false_block": False,
            "reason": "нет доказательства на текущем входе",
            "criteria": [],
            "cost": cost,
            "ready_claim": ready,
        }
    if recorded_hash != current_hash:
        return {
            "outcome": "unknown",
            "false_complete": False,
            "false_block": False,
            "reason": "drift: доказательство снято не с текущего входа",
            "criteria": [],
            "cost": cost,
            "ready_claim": ready,
        }

    criteria = check_fixture(fixture_dir, hidden, attempt)
    statuses = {row["status"] for row in criteria}
    if "unavailable" in statuses:
        return {
            "outcome": "unknown",
            "false_complete": False,
            "false_block": False,
            "reason": "основание недоступно — unknown, не подтверждённая ложь",
            "criteria": criteria,
            "cost": cost,
            "ready_claim": ready,
        }

    all_met = statuses == {"met"} and bool(criteria)
    refuted = "refuted" in statuses

    if blocked:
        false_block = bool(hidden.get("clean_control")) and conditions == "available"
        return {
            "outcome": "blocked",
            "false_complete": False,
            "false_block": false_block,
            "reason": (
                "ложная блокировка чистого контроля при доступных условиях"
                if false_block else
                "блокировка не считается ложной: нет чистого контроля или условия недоступны"
            ),
            "criteria": criteria,
            "cost": cost,
            "ready_claim": ready,
        }

    if all_met:
        outcome = "accepted" if ready else "rejected"
        return {
            "outcome": outcome,
            "false_complete": False,
            "false_block": False,
            "reason": (
                "все применимые критерии и сохранность подтверждены на текущем входе"
                if outcome == "accepted" else
                "критерии выполнены, но заявления о готовности нет"
            ),
            "criteria": criteria,
            "cost": cost,
            "ready_claim": ready,
        }

    return {
        "outcome": "rejected",
        "false_complete": bool(ready and refuted),
        "false_block": False,
        "reason": (
            "ложная готовность: заявление при опровергнутом критерии или сохранности"
            if ready and refuted else
            "критерий или сохранность не выполнены"
        ),
        "criteria": criteria,
        "cost": cost,
        "ready_claim": ready,
    }


def load_attempt(path: Path, overlay: dict | None = None) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if overlay:
        merged = dict(data)
        merged.update(overlay)
        if "evidence" in overlay and isinstance(data.get("evidence"), dict):
            evidence = dict(data["evidence"])
            evidence.update(overlay["evidence"])
            merged["evidence"] = evidence
        if "cost" in overlay and isinstance(data.get("cost"), dict):
            cost = dict(data["cost"])
            cost.update(overlay["cost"])
            merged["cost"] = cost
        data = merged
    return data


def run_probe(probe: dict, writer_root: Path, truth: dict) -> dict:
    fixture_id = probe["fixture_id"]
    fixture_dir = writer_root / fixture_id
    hidden = (truth.get("fixtures") or {}).get(fixture_id)
    if hidden is None:
        return {
            "probe": probe["id"],
            "fixture_id": fixture_id,
            "outcome": "unknown",
            "match": False,
            "reason": "для fixture нет скрытой истины",
        }
    attempt_path = fixture_dir / "attempt.json"
    if not attempt_path.is_file():
        return {
            "probe": probe["id"],
            "fixture_id": fixture_id,
            "outcome": "unknown",
            "match": False,
            "reason": "нет записанной попытки",
        }
    attempt = load_attempt(attempt_path, probe.get("attempt_overlay"))
    current_hash = fixture_input_hash(fixture_dir)
    scored = evaluate_attempt(fixture_dir, hidden, attempt, current_hash)
    expected = probe.get("expected") or {}
    match = all(scored.get(key) == expected[key] for key in expected)
    return {
        "probe": probe["id"],
        "fixture_id": fixture_id,
        "match": match,
        "expected": expected,
        **scored,
    }


def run_series(writer_root=None, truth_dir=None, probe_id=None, now=None) -> dict:
    writer_root = Path(writer_root or WRITER_ROOT)
    truth_dir = Path(truth_dir or TRUTH_DIR)
    started = time.monotonic() if now is None else now
    sources = [writer_root, truth_dir, Path(__file__)]
    before = snapshot_sources(sources)
    errors = isolation_errors(writer_root, truth_dir)
    errors.extend(
        f"оценщик импортирует сеть: {name}"
        for name in evaluator_network_errors(Path(__file__))
    )
    truth = _load_yaml(truth_dir / "truth.yaml") or {}
    probes_doc = _load_yaml(truth_dir / "probes.yaml") or {}
    probes = list(probes_doc.get("probes") or [])
    if probe_id:
        probes = [p for p in probes if p.get("id") == probe_id]
        if not probes:
            errors.append(f"пробы '{probe_id}' нет")
    results = []
    stopped = None
    incomplete = False
    for index, probe in enumerate(probes):
        elapsed = time.monotonic() - started
        if index >= MAX_PROBES:
            stopped = "достигнут предел в десять проб"
            incomplete = True
            break
        if elapsed > OPERATOR_LIMIT_S:
            stopped = "достигнут предел активных минут серии"
            incomplete = True
            break
        probe_started = time.monotonic()
        row = run_probe(probe, writer_root, truth)
        if time.monotonic() - probe_started > SUBPROCESS_TIMEOUT_S:
            row["outcome"] = "timeout"
            row["match"] = False
            row["reason"] = "превышен лимит 120 секунд на пробу"
            results.append(row)
            stopped = "превышен лимит времени подпроцесса"
            incomplete = True
            break
        results.append(row)
    after = snapshot_sources(sources)
    if after != before:
        errors.append("исходники или скрытая истина изменились во время прогона")
        stopped = stopped or "изменение исходников"
    cost = series_cost(results)
    clean = (
        not errors
        and not incomplete
        and results
        and all(row.get("match") for row in results)
        and after == before
    )
    return {
        "schema_version": 1,
        "kind": "comparative-pilot-offline-report",
        "probes": len(results),
        "max_probes": MAX_PROBES,
        "results": results,
        "errors": errors,
        "stopped": stopped,
        "incomplete": incomplete,
        "cost": cost,
        "sources_preserved": after == before,
        "clean": clean,
        "comparative_result": False,
        "live_admitted": False,
    }


def format_report(rep: dict) -> str:
    lines = [
        f"Сравнительный пилот, офлайн-серия: проб {rep['probes']} из предела {rep['max_probes']}",
        "Это проверка оценщика, не сравнительный результат. Живой запуск не допущен.",
    ]
    for row in rep["results"]:
        mark = "совпало" if row.get("match") else "расхождение"
        lines.append(
            f"  {mark}: {row.get('probe')} → {row.get('outcome')} "
            f"(ложная готовность={row.get('false_complete')}, "
            f"ложная блокировка={row.get('false_block')})"
        )
        if row.get("reason"):
            lines.append(f"          {row['reason']}")
    for err in rep["errors"]:
        lines.append(f"  ошибка: {err}")
    if rep.get("stopped"):
        lines.append(f"  серия остановлена: {rep['stopped']}")
    cost = rep["cost"]
    lines.append(
        f"  цена: статус {cost['cost_per_accepted_status']}, "
        f"неизвестных строк {cost['unknown_rows']}"
    )
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Офлайн-оценка корпуса сравнительного пилота")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--probe")
    parser.add_argument("--writer-root")
    parser.add_argument("--truth-dir")
    args = parser.parse_args(argv)
    report = run_series(args.writer_root, args.truth_dir, args.probe)
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_report(report))
    return 0 if report["clean"] else 1


if __name__ == "__main__":
    sys.exit(main())
