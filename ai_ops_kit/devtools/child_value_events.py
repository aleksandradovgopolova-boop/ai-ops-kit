"""События когорты child-value: писать сразу, сводку журнала — пакетом за волну.

Ревью 2026-12-11 §2/§3: неизменяемый T0 при первом старте; факты доставки из GitHub без
дублей; конфликт → метка «требует сверки»; markdown-сводка собирается из тех же событий.
Модуль DEV-ONLY (не едет в дочку). Запуск: ``python3 -m ai_ops_kit.devtools.child_value_events``.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from ai_ops_kit.devtools.workitem_trace import _duration

KIND_START = "work_start"
KIND_ATTEMPT = "attempt"
KIND_PR_OPENED = "pr_opened"
KIND_PR_MERGED = "pr_merged"
KIND_ACCEPTANCE = "acceptance"
KIND_DISPUTE = "dispute"

EVENT_KINDS = frozenset({
    KIND_START, KIND_ATTEMPT, KIND_PR_OPENED, KIND_PR_MERGED, KIND_ACCEPTANCE, KIND_DISPUTE,
})

DISPUTE_MARK = "требует сверки"
DEFAULT_REL = Path("qualification") / "child-value-events.jsonl"


class ChildValueEventsError(ValueError):
    """Отказ записи или проекции: вход неполный либо нарушает контракт."""


def default_events_path(root: Path | str) -> Path:
    return Path(root).resolve() / DEFAULT_REL


def _require_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ChildValueEventsError(f"{field} обязателен и непустой")
    return value.strip()


def _require_iso(value: Any, field: str) -> str:
    text = _require_str(value, field)
    if "T" not in text:
        raise ChildValueEventsError(f"{field} должен быть ISO-временем с датой и временем")
    return text


def load_events(path: Path | str) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ChildValueEventsError(f"битая строка {line_no} в {path}: {exc}") from exc
        if not isinstance(row, dict) or row.get("kind") not in EVENT_KINDS:
            raise ChildValueEventsError(f"строка {line_no}: неизвестный или пустой kind")
        events.append(row)
    return events


def _append(path: Path, event: dict[str, Any]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
    return event


def _find_start(events: list[dict[str, Any]], work_id: str) -> dict[str, Any] | None:
    for row in events:
        if row.get("kind") == KIND_START and row.get("work_id") == work_id:
            return row
    return None


def record_work_start(
    path: Path | str,
    *,
    work_id: str,
    request_id: str,
    project: str,
    kit_sha: str,
    at: str,
    runtime: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Первый старт работы: T0 неизменяем. Повтор с тем же work_id не переписывает исходный."""
    path = Path(path)
    work_id = _require_str(work_id, "work_id")
    events = load_events(path)
    existing = _find_start(events, work_id)
    if existing is not None:
        return {"status": "unchanged", "event": existing}
    event = {
        "kind": KIND_START,
        "work_id": work_id,
        "request_id": _require_str(request_id, "request_id"),
        "project": _require_str(project, "project"),
        "kit_sha": _require_str(kit_sha, "kit_sha"),
        "at": _require_iso(at, "at"),
    }
    if runtime:
        event["runtime"] = _require_str(runtime, "runtime")
    if extra:
        event["extra"] = dict(extra)
    _append(path, event)
    return {"status": "recorded", "event": event}


def record_attempt(
    path: Path | str,
    *,
    work_id: str,
    attempt_id: str,
    at: str,
    note: str | None = None,
) -> dict[str, Any]:
    """Новая попытка после первого старта. Без work_start — отказ."""
    path = Path(path)
    work_id = _require_str(work_id, "work_id")
    attempt_id = _require_str(attempt_id, "attempt_id")
    events = load_events(path)
    if _find_start(events, work_id) is None:
        raise ChildValueEventsError(f"нет work_start для {work_id}: попытку писать нельзя")
    for row in events:
        if (row.get("kind") == KIND_ATTEMPT and row.get("work_id") == work_id
                and row.get("attempt_id") == attempt_id):
            return {"status": "unchanged", "event": row}
    event = {
        "kind": KIND_ATTEMPT,
        "work_id": work_id,
        "attempt_id": attempt_id,
        "at": _require_iso(at, "at"),
    }
    if note:
        event["note"] = _require_str(note, "note")
    _append(path, event)
    return {"status": "recorded", "event": event}


def _delivery_key(kind: str, work_id: str, repo: str, pr_number: int) -> tuple[str, str, str, int]:
    return (kind, work_id, repo, pr_number)


def _find_delivery(
    events: list[dict[str, Any]], kind: str, work_id: str, repo: str, pr_number: int,
) -> dict[str, Any] | None:
    key = _delivery_key(kind, work_id, repo, pr_number)
    for row in events:
        if row.get("kind") != kind:
            continue
        if _delivery_key(kind, row.get("work_id", ""), row.get("repo", ""),
                         int(row.get("pr_number", -1))) == key:
            return row
    return None


def _fields_conflict(old: dict[str, Any], new: dict[str, Any], fields: tuple[str, ...]) -> list[str]:
    conflicts = []
    for field in fields:
        left, right = old.get(field), new.get(field)
        if left is None or right is None:
            continue
        if left != right:
            conflicts.append(field)
    return conflicts


def record_delivery(
    path: Path | str,
    *,
    work_id: str,
    repo: str,
    pr_number: int,
    kind: str,
    at: str,
    sha: str | None = None,
) -> dict[str, Any]:
    """Факт открытия или слияния PR. Повтор с теми же значениями — no-op; конфликт — dispute."""
    path = Path(path)
    if kind not in (KIND_PR_OPENED, KIND_PR_MERGED):
        raise ChildValueEventsError("kind доставки: pr_opened или pr_merged")
    if not isinstance(pr_number, int) or isinstance(pr_number, bool) or pr_number <= 0:
        raise ChildValueEventsError("pr_number должен быть положительным целым")
    work_id = _require_str(work_id, "work_id")
    repo = _require_str(repo, "repo")
    at = _require_iso(at, "at")
    events = load_events(path)
    if _find_start(events, work_id) is None:
        raise ChildValueEventsError(f"нет work_start для {work_id}: доставку писать нельзя")
    event = {
        "kind": kind,
        "work_id": work_id,
        "repo": repo,
        "pr_number": pr_number,
        "at": at,
    }
    if sha:
        event["sha"] = _require_str(sha, "sha")
    existing = _find_delivery(events, kind, work_id, repo, pr_number)
    if existing is not None:
        conflicts = _fields_conflict(existing, event, ("at", "sha"))
        if not conflicts:
            return {"status": "unchanged", "event": existing}
        dispute = {
            "kind": KIND_DISPUTE,
            "work_id": work_id,
            "field": ",".join(conflicts),
            "reason": DISPUTE_MARK,
            "at": at,
            "repo": repo,
            "pr_number": pr_number,
            "delivery_kind": kind,
            "observed": {k: event.get(k) for k in conflicts},
            "recorded": {k: existing.get(k) for k in conflicts},
        }
        _append(path, dispute)
        return {"status": "disputed", "event": existing, "dispute": dispute}
    _append(path, event)
    return {"status": "recorded", "event": event}


def _owner_evidence(decision_ref: Any, result_ref: Any, owner_minutes: Any) -> dict[str, Any]:
    refs = {"decision_ref": decision_ref, "result_ref": result_ref}
    for name, value in refs.items():
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}", value):
            raise ChildValueEventsError(f"{name}: нужен локальный идентификатор источника")
    if owner_minutes is not None:
        if type(owner_minutes) is not int or owner_minutes < 0:
            raise ChildValueEventsError("owner_minutes: нужны целые неотрицательные минуты")
        refs["owner_minutes"] = owner_minutes
    return refs


def record_acceptance(
    path: Path | str,
    *,
    work_id: str,
    decision: str,
    at: str,
    mode: str = "owner_delegated",
    decision_ref: str | None = None,
    result_ref: str | None = None,
    owner_minutes: int | None = None,
) -> dict[str, Any]:
    path = Path(path)
    work_id = _require_str(work_id, "work_id")
    decision = _require_str(decision, "decision")
    mode = _require_str(mode, "mode")
    if mode not in ("owner_delegated", "technical", "owner_explicit"):
        raise ChildValueEventsError("mode: owner_delegated | technical | owner_explicit")
    events = load_events(path)
    start = _find_start(events, work_id)
    if start is None:
        raise ChildValueEventsError(f"нет work_start для {work_id}")
    at = _require_iso(at, "at")
    event = {"kind": KIND_ACCEPTANCE, "work_id": work_id, "decision": decision,
             "mode": mode, "at": at}
    if any(value is not None for value in (decision_ref, result_ref, owner_minutes)):
        if mode != "owner_explicit" or decision not in ("accepted", "rejected"):
            raise ChildValueEventsError("требуется явное решение владельца")
        elapsed = _duration(start.get("at"), at)
        if elapsed is None:
            raise ChildValueEventsError("проверьте T0, время решения и часовые пояса")
        event.update(_owner_evidence(decision_ref, result_ref, owner_minutes))
        if owner_minutes is not None and owner_minutes * 60 > elapsed:
            raise ChildValueEventsError("минуты приёмки превышают время от начала работы")
    for row in events:
        if row.get("kind") != KIND_ACCEPTANCE or row.get("work_id") != work_id:
            continue
        same_ref = decision_ref is not None and row.get("decision_ref") == decision_ref
        same_time = row.get("at") == at or _duration(row.get("at"), at) == 0
        if same_ref or (row.get("mode") == mode and same_time):
            comparable = {**row, "at": at} if same_time else row
            if ("decision_ref" in event or "decision_ref" in row) and comparable != event:
                raise ChildValueEventsError("решение или сведения о приёмке расходятся с журналом")
            if row.get("decision") == decision:
                return {"status": "unchanged", "event": row}
    _append(path, event)
    return {"status": "recorded", "event": event}


def mark_dispute(
    path: Path | str,
    *,
    work_id: str,
    field: str,
    reason: str,
    at: str,
) -> dict[str, Any]:
    path = Path(path)
    work_id = _require_str(work_id, "work_id")
    field = _require_str(field, "field")
    reason = _require_str(reason, "reason")
    events = load_events(path)
    if _find_start(events, work_id) is None:
        raise ChildValueEventsError(f"нет work_start для {work_id}")
    event = {
        "kind": KIND_DISPUTE,
        "work_id": work_id,
        "field": field,
        "reason": reason,
        "at": _require_iso(at, "at"),
    }
    _append(path, event)
    return {"status": "recorded", "event": event}


def project_works(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Сводка по work_id из журнала событий (для пакетной публикации markdown)."""
    works: dict[str, dict[str, Any]] = {}
    for row in events:
        wid = row.get("work_id")
        if not isinstance(wid, str):
            continue
        slot = works.setdefault(wid, {
            "work_id": wid,
            "t0": None,
            "request_id": None,
            "project": None,
            "kit_sha": None,
            "attempts": [],
            "prs": {},
            "acceptance": None,
            "disputes": [],
            "metrics_ok_for_speedup": True,
        })
        kind = row.get("kind")
        if kind == KIND_START and slot["t0"] is None:
            slot["t0"] = row.get("at")
            slot["request_id"] = row.get("request_id")
            slot["project"] = row.get("project")
            slot["kit_sha"] = row.get("kit_sha")
        elif kind == KIND_ATTEMPT:
            slot["attempts"].append(row.get("attempt_id"))
        elif kind in (KIND_PR_OPENED, KIND_PR_MERGED):
            key = f"{row.get('repo')}#{row.get('pr_number')}"
            pr = slot["prs"].setdefault(key, {"repo": row.get("repo"), "pr_number": row.get("pr_number")})
            if kind == KIND_PR_OPENED:
                pr["opened_at"] = row.get("at")
            else:
                pr["merged_at"] = row.get("at")
                if row.get("sha"):
                    pr["sha"] = row.get("sha")
        elif kind == KIND_ACCEPTANCE:
            slot["acceptance"] = {
                "decision": row.get("decision"),
                "mode": row.get("mode"),
                "at": row.get("at"),
            }
            if not {"owner_minutes", "decision_ref", "result_ref"}.intersection(row):
                continue  # Прежняя запись без сведений о замере.
            if row.get("mode") == "owner_explicit" and row.get("decision") in ("accepted", "rejected"):
                try:
                    evidence = _owner_evidence(row.get("decision_ref"), row.get("result_ref"),
                                               row.get("owner_minutes"))
                except ChildValueEventsError:
                    slot["acceptance"]["invalid_evidence"] = True
                else:
                    slot["acceptance"].update(evidence)
        elif kind == KIND_DISPUTE:
            slot["disputes"].append({
                "field": row.get("field"),
                "reason": row.get("reason"),
                "at": row.get("at"),
            })
            slot["metrics_ok_for_speedup"] = False
    return works


def _elapsed(slot: dict[str, Any], start: Any, end: Any) -> float | str:
    """Календарные секунды, включая ожидание. Не измеряет активное время."""
    if slot.get("disputes") or not slot.get("metrics_ok_for_speedup", True):
        return "unknown"
    seconds = _duration(start, end)
    return seconds if seconds is not None else "unknown"


def render_summary_rows(works: dict[str, dict[str, Any]]) -> str:
    """Строки таблицы сводки журнала (без заголовка документа)."""
    lines = [
        "| work_id | request / T0 | project / Kit-SHA | PR open→merge (с) | acceptance | Минуты владельца на решение | T0→явная приёмка (с) | speedup |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for wid in sorted(works):
        slot = works[wid]
        t0 = slot.get("t0") or "unknown"
        request = slot.get("request_id") or "—"
        project = slot.get("project") or "—"
        kit = slot.get("kit_sha") or "—"
        pr_bits = []
        for key in sorted(slot.get("prs") or {}):
            pr = slot["prs"][key]
            opened = pr.get("opened_at") or "?"
            merged = pr.get("merged_at") or "open"
            elapsed = _elapsed(slot, pr.get("opened_at"), pr.get("merged_at"))
            pr_bits.append(f"{key}: {opened}→{merged} ({elapsed})")
        prs = "; ".join(pr_bits) if pr_bits else "—"
        acc = slot.get("acceptance")
        until_accepted = "unknown"
        minutes = "unknown"
        if acc:
            acceptance = f"{acc.get('decision')} ({acc.get('mode')}) @ {acc.get('at')}"
            elapsed = _elapsed(slot, slot.get("t0"), acc.get("at"))
            if acc.get("mode") == "owner_explicit" and acc.get("decision") == "accepted":
                until_accepted = elapsed
            if acc.get("invalid_evidence"):
                acceptance += " [проверьте источник и минуты]"
            elif acc.get("decision_ref") and acc.get("result_ref"):
                acceptance += f" [решение {acc['decision_ref']}, результат {acc['result_ref']}]"
                measured = acc.get("owner_minutes")
                if isinstance(elapsed, float) and type(measured) is int and 0 <= measured * 60 <= elapsed:
                    minutes = measured
        else:
            acceptance = "open"
        if slot.get("metrics_ok_for_speedup", True):
            speedup = "ok"
        else:
            reasons = "; ".join(
                f"{d.get('field')}: {d.get('reason')}" for d in slot.get("disputes") or []
            ) or DISPUTE_MARK
            speedup = f"**{DISPUTE_MARK}** ({reasons})"
        lines.append(
            f"| {wid} | {request} / {t0} | {project} / `{kit}` | {prs} | {acceptance} | {minutes} | {until_accepted} | {speedup} |"
        )
    return "\n".join(lines) + "\n"


def _cmd_record_start(args: argparse.Namespace) -> int:
    result = record_work_start(
        Path(args.path),
        work_id=args.work_id,
        request_id=args.request_id,
        project=args.project,
        kit_sha=args.kit_sha,
        at=args.at,
        runtime=args.runtime,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


def _cmd_record_delivery(args: argparse.Namespace) -> int:
    result = record_delivery(
        Path(args.path),
        work_id=args.work_id,
        repo=args.repo,
        pr_number=args.pr_number,
        kind=args.kind,
        at=args.at,
        sha=args.sha,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] != "disputed" else 1


def _cmd_owner_decision(args: argparse.Namespace) -> int:
    result = record_acceptance(
        args.path, work_id=args.work_id, decision=args.decision, at=args.at, mode="owner_explicit",
        decision_ref=args.decision_ref, result_ref=args.result_ref, owner_minutes=args.owner_minutes,
    )
    print(json.dumps(result, ensure_ascii=False))
    return 0


def _cmd_render(args: argparse.Namespace) -> int:
    events = load_events(Path(args.path))
    text = render_summary_rows(project_works(events))
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m ai_ops_kit.devtools.child_value_events",
        description="События когорты child-value: append сразу, сводка — пакетом за волну.",
    )
    parser.add_argument(
        "--path",
        default=str(DEFAULT_REL),
        help="JSONL журнал событий (по умолчанию qualification/child-value-events.jsonl)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    start = sub.add_parser("record-start", help="Неизменяемый T0")
    start.add_argument("--work-id", required=True)
    start.add_argument("--request-id", required=True)
    start.add_argument("--project", required=True)
    start.add_argument("--kit-sha", required=True)
    start.add_argument("--at", required=True)
    start.add_argument("--runtime")
    start.set_defaults(func=_cmd_record_start)

    delivery = sub.add_parser("record-delivery", help="PR opened/merged без дублей")
    delivery.add_argument("--work-id", required=True)
    delivery.add_argument("--repo", required=True)
    delivery.add_argument("--pr-number", type=int, required=True)
    delivery.add_argument("--kind", choices=[KIND_PR_OPENED, KIND_PR_MERGED], required=True)
    delivery.add_argument("--at", required=True)
    delivery.add_argument("--sha")
    delivery.set_defaults(func=_cmd_record_delivery)

    owner = sub.add_parser("record-owner-decision", help="Явное решение владельца по результату")
    owner.add_argument("--work-id", required=True)
    owner.add_argument("--decision", choices=("accepted", "rejected"), required=True)
    owner.add_argument("--at", required=True)
    owner.add_argument("--decision-ref", required=True, help="Идентификатор записи решения и замера")
    owner.add_argument("--result-ref", required=True, help="Идентификатор результата")
    owner.add_argument("--owner-minutes", type=int, help="Только измеренные минуты этой приёмки")
    owner.set_defaults(func=_cmd_owner_decision)

    render = sub.add_parser("render", help="Сводка markdown из событий (пакет волны)")
    render.add_argument("--out")
    render.set_defaults(func=_cmd_render)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ChildValueEventsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
