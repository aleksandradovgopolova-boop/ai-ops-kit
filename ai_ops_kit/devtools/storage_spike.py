#!/usr/bin/env python3
"""storage_spike.py (#1415) — замер пределов текущего хранилища состояния (JSONL/YAML/Git).

Spike, а не механизм: код кита НЕ меняется, здесь только вызываются его настоящие функции записи и
чтения на синтетических, но реалистичных по форме данных во ВРЕМЕННОМ каталоге. Итоги и триггеры
перехода на SQLite — `docs/evidence/1415-storage-spike/README.md`.

Что меряется (каждый раздел — свои числа, оценок здесь нет):
  concurrency  — дозапись из нескольких процессов с общим стартом (барьер):
                 `lifecycle_store.journal_append` (замок + цепочка), `usage_ledger.append` (замок),
                 `orchestrator.append_interaction_log` (БЕЗ замка) на записях разного размера,
                 и опорная точка — SQLite (stdlib) в режиме WAL;
  journal      — цена одной `journal_append` и `journal_read` от длины журнала N;
  history      — `decision_boundary.run_history` (обход всех работ) от числа работ;
  ledger       — `usage_ledger.load_product` + `aggregate` от N записей и тот же запрос в SQLite;
  git          — рост `.git` и время коммита, когда растущий ledger коммитится в историю
                 (штатно ledger продукта исключён установщиком; сценарий — при снятом правиле).

CLI:
  python3 -m ai_ops_kit.devtools.storage_spike [--profile quick|full] [--max-seconds S]
                                               [--sections a,b] [--output report.json]
Код возврата: 0 — замер выполнен (нарушения целостности — это ДАННЫЕ отчёта, не сбой);
2 — не исполнено (нет git, недопустимые аргументы).
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import platform
import queue
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ai_ops_kit.governance import decision_boundary
from ai_ops_kit.providers import orchestrator
from ai_ops_kit.shared import lifecycle_store, usage_ledger

JsonDict = dict[str, Any]

PROFILES: dict[str, JsonDict] = {
    "quick": {"procs": [2], "per_proc": 20, "log_sizes": [200, 9000], "log_per_proc": 50,
              "journal_sizes": [200, 1000], "append_samples": 3, "features": [20],
              "events_per_feature": 12, "ledger_sizes": [1000], "git_ledger_sizes": [1000],
              "git_commits": 3},
    "full": {"procs": [2, 4, 8], "per_proc": 100, "log_sizes": [200, 4000, 9000, 70000],
             "log_per_proc": 500, "journal_sizes": [1000, 5000, 10000, 20000, 50000],
             "append_samples": 10, "features": [100, 1000, 5000], "events_per_feature": 32,
             "ledger_sizes": [10000, 100000, 300000], "git_ledger_sizes": [10000, 100000],
             "git_commits": 20},
}
SECTIONS = ("concurrency", "journal", "history", "ledger", "git")
EVENT_KINDS = ("run_start", "package_end", "run_cost", "run_end")
_DETAIL = "стадия review: замечаний нет, артефакты опубликованы, проверки пройдены; " * 2


class BudgetExceeded(RuntimeError):
    """Отведённое время вышло: оставшиеся замеры раздела не делаются и так и названы."""


class Budget:
    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds

    def check(self) -> None:
        if time.monotonic() > self.deadline:
            raise BudgetExceeded("время прогона вышло")


# ─── данные ──────────────────────────────────────────────────────────────────────────────────────

def make_event(i: int, wid: str = "WI-1", task_type: str = "ENGINEERING") -> JsonDict:
    """Событие журнала работы реалистичной формы: четыре события на попытку, общий attempt_id."""
    attempt = f"att-{i // 4:06d}"
    return {"kind": EVENT_KINDS[i % 4], "run_id": f"run-{i // 4:06d}", "workitem_id": wid,
            "attempt_id": attempt, "package_id": f"pkg-{i % 3}", "task_type": task_type,
            "status": "ok", "ready_for_pr": True, "at": f"2026-12-09T10:{i % 60:02d}:00+00:00",
            "detail": _DETAIL}


def make_usage(i: int, wid: str = "WI-1") -> JsonDict:
    raw = {"run_id": f"run-{i // 8:06d}", "workitem_id": wid, "package_id": f"pkg-{i % 3}",
           "role": ("writer", "reviewer")[i % 2], "provider": "anthropic", "model": "model-x",
           "runtime": "claude-code", "input_tokens": 12000 + i % 997, "output_tokens": 900 + i % 101,
           "usage_status": "measured", "cost": 0.0123, "cost_status": "estimated", "latency": 41.5,
           "trigger": "initial", "task_type": "ENGINEERING", "workflow": "standard"}
    return dict(usage_ledger.normalize(raw))


def chain_lines(events: list[JsonDict]) -> tuple[list[str], JsonDict]:
    """Строки журнала с той же цепочкой, что пишет `journal_append` -> (строки, head-marker)."""
    prev, lines, rec = None, [], {}
    for seq, ev in enumerate(events):
        rec = {**ev, "seq": seq, "prev_checksum": prev}
        rec["checksum"] = lifecycle_store._event_checksum(
            json.dumps(rec, sort_keys=True, ensure_ascii=False))
        prev = rec["checksum"]
        lines.append(json.dumps(rec, ensure_ascii=False))
    return lines, {"kind": "journal-head", "seq": rec.get("seq", -1), "checksum": prev}


def build_journal(path: Path, events: list[JsonDict]) -> int:
    """Записать готовый журнал + head-marker. -> размер в байтах."""
    lines, head = chain_lines(events)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(s + "\n" for s in lines), encoding="utf-8")
    Path(str(path) + ".head").write_text(json.dumps(head), encoding="utf-8")
    return path.stat().st_size


# ─── проверка целостности ────────────────────────────────────────────────────────────────────────

def check_lines(path: Path, expected: int, pad: int | None = None) -> JsonDict:
    """Целостность построчного файла: каждая строка — целый JSON-объект ожидаемой формы.

    torn — строка не разбирается (разорвана или склеена с чужой); malformed — разобралась, но не та
    форма (обрезанный `pad`); lost — ожидаемых записей не хватает среди целых.
    """
    raw = path.read_bytes() if path.exists() else b""
    lines = [s for s in raw.split(b"\n") if s.strip()]
    whole, torn, malformed = 0, 0, 0
    for line in lines:
        try:
            rec = json.loads(line)
        except ValueError:
            torn += 1
            continue
        if not isinstance(rec, dict) or (pad is not None and len(rec.get("pad", "")) != pad):
            malformed += 1
            continue
        whole += 1
    return {"expected": expected, "lines": len(lines), "whole": whole, "torn": torn,
            "malformed": malformed, "lost": max(expected - whole, 0), "bytes": len(raw),
            "intact": whole == expected and torn == 0 and malformed == 0 and len(lines) == expected}


def check_journal(path: Path, expected: int) -> JsonDict:
    """Целостность журнала: строки + уникальные seq 0..N-1 + цепочка и head-marker кита."""
    out = check_lines(path, expected)
    read = lifecycle_store.journal_read(path)
    seqs = [e.get("seq") for e in read["events"]]
    out.update(chain_ok=bool(read["ok"]), events=len(seqs),
               seq_contiguous=sorted(seqs) == list(range(expected)))
    out["intact"] = out["intact"] and out["chain_ok"] and out["seq_contiguous"]
    return out


# ─── конкурентная дозапись ───────────────────────────────────────────────────────────────────────

def _w_journal(path: str, wid: int, k: int, barrier: Any, out: Any) -> None:
    barrier.wait()
    failed = sum(1 for i in range(k)
                 if not lifecycle_store.journal_append(Path(path), make_event(i, f"WI-{wid}"))["ok"])
    out.put(failed)


def _w_ledger(root: str, wid: int, k: int, barrier: Any, out: Any) -> None:
    barrier.wait()
    for i in range(k):
        usage_ledger.append(root, f"WI-{wid}", [make_usage(i, f"WI-{wid}")], run_id=f"run-{wid}-{i}")
    out.put(0)


def _w_log(root: str, wid: int, k: int, barrier: Any, out: Any, size: int) -> None:
    barrier.wait()
    for i in range(k):
        orchestrator.append_interaction_log(Path(root), {"actor": f"w{wid}", "n": i, "pad": "x" * size})
    out.put(0)


def _w_sqlite(db: str, wid: int, k: int, barrier: Any, out: Any) -> None:
    con = sqlite3.connect(db, timeout=60)
    barrier.wait()
    for i in range(k):
        with con:  # одна запись = одна транзакция, как одна дозапись в журнал
            con.execute("INSERT INTO events(workitem_id, body) VALUES (?, ?)",
                        (f"WI-{wid}", json.dumps(make_event(i, f"WI-{wid}"), ensure_ascii=False)))
    con.close()
    out.put(0)


def run_parallel(target: Any, procs: int, args: tuple, *, start_timeout: float = 30.0,
                 work_timeout: float = 600.0) -> JsonDict:
    """Запустить процессы с общим стартом; сбой или отсутствие worker не превращается в замер."""
    ctx = mp.get_context("spawn")
    barrier, out = ctx.Barrier(procs + 1, timeout=start_timeout), ctx.Queue()
    workers = [ctx.Process(target=target, args=(args[0], wid, args[1], barrier, out, *args[2:]))
               for wid in range(procs)]
    started = []
    try:
        for w in workers:
            w.start()
            started.append(w)
        try:
            barrier.wait()  # все процессы импортированы и ждут — старт общий
        except threading.BrokenBarrierError as exc:
            raise RuntimeError(f"storage spike: worker startup barrier failed; exit_codes="
                               f"{[w.exitcode for w in started]}") from exc
        t0 = time.perf_counter()
        deadline = t0 + work_timeout
        try:
            failures = sum(out.get(timeout=max(0, deadline - time.perf_counter())) for _ in workers)
        except queue.Empty as exc:
            raise RuntimeError(f"storage spike: worker result timed out; exit_codes="
                               f"{[w.exitcode for w in started]}") from exc
        for w in workers:
            w.join(timeout=max(0, deadline - time.perf_counter()))
        if any(w.is_alive() for w in workers):
            raise RuntimeError("storage spike: worker exit timed out")
        return {"seconds": round(time.perf_counter() - t0, 4), "worker_failures": failures,
                "exit_codes": sorted({w.exitcode for w in workers})}
    finally:
        # Даже при сломанном барьере/worker не оставляем живых дочерних процессов.
        for w in started:
            if w.is_alive():
                w.terminate()
        for w in started:
            w.join(timeout=2)
            if w.is_alive():
                w.kill()
                w.join(timeout=2)
        out.close()


def _rate(n: int, seconds: float) -> float:
    return round(n / seconds, 1) if seconds > 0 else 0.0


def section_concurrency(tmp: Path, prof: JsonDict, budget: Budget) -> JsonDict:
    res: JsonDict = {"journal_append": [], "usage_ledger": [], "interaction_log": [], "sqlite_wal": []}
    k = prof["per_proc"]
    for p in prof["procs"]:
        budget.check()
        jp = tmp / f"cj{p}" / "lifecycle-journal.jsonl"
        run = run_parallel(_w_journal, p, (str(jp), k))
        res["journal_append"].append({"procs": p, "per_proc": k, **run,
                                      "appends_per_s": _rate(p * k, run["seconds"]),
                                      **check_journal(jp, p * k)})
        root = tmp / f"cl{p}"
        run = run_parallel(_w_ledger, p, (str(root), k))
        res["usage_ledger"].append({"procs": p, "per_proc": k, **run,
                                    "appends_per_s": _rate(p * k, run["seconds"]),
                                    **check_lines(usage_ledger._product_path(root), p * k)})
        db = tmp / f"cs{p}.db"
        _sqlite_schema(db)
        run = run_parallel(_w_sqlite, p, (str(db), k))
        res["sqlite_wal"].append({"procs": p, "per_proc": k, **run,
                                  "appends_per_s": _rate(p * k, run["seconds"]),
                                  "rows": _sqlite_count(db), "intact": _sqlite_count(db) == p * k})
    p, k = max(prof["procs"]), prof["log_per_proc"]
    for size in prof["log_sizes"]:
        budget.check()
        root = tmp / f"il{size}"
        run = run_parallel(_w_log, p, (str(root), k, size))
        log = root / ".ai" / "runtime" / "interaction-log.jsonl"
        res["interaction_log"].append({"procs": p, "per_proc": k, "pad_bytes": size, **run,
                                       **check_lines(log, p * k, pad=size)})
    return res


def _sqlite_schema(db: Path) -> None:
    con = sqlite3.connect(db)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, workitem_id TEXT, body TEXT)")
    con.commit()
    con.close()


def _sqlite_count(db: Path) -> int:
    con = sqlite3.connect(db)
    try:
        return int(con.execute("SELECT count(*) FROM events").fetchone()[0])
    finally:
        con.close()


# ─── журнал работы: цена от длины ────────────────────────────────────────────────────────────────

def _median_ms(samples: list[float]) -> float:
    return round(statistics.median(samples) * 1000, 2)


def section_journal(tmp: Path, prof: JsonDict, budget: Budget) -> list[JsonDict]:
    rows = []
    for n in prof["journal_sizes"]:
        budget.check()
        jp = tmp / f"j{n}" / "lifecycle-journal.jsonl"
        size = build_journal(jp, [make_event(i) for i in range(n)])
        t0 = time.perf_counter()
        read = lifecycle_store.journal_read(jp)
        read_s = time.perf_counter() - t0
        appends = []
        for i in range(prof["append_samples"]):
            t0 = time.perf_counter()
            ok = lifecycle_store.journal_append(jp, make_event(n + i))["ok"]
            appends.append(time.perf_counter() - t0)
            if not ok:
                raise RuntimeError(f"journal_append отказал на N={n}")
        rows.append({"events": n, "bytes": size, "avg_line_bytes": round(size / n, 1),
                     "read_ok": read["ok"], "read_ms": round(read_s * 1000, 2),
                     "append_median_ms": _median_ms(appends), "append_samples": len(appends),
                     "intact_after": check_journal(jp, n + len(appends))["intact"]})
    return rows


# ─── поиск по истории через все работы ───────────────────────────────────────────────────────────

def section_history(tmp: Path, prof: JsonDict, budget: Budget) -> list[JsonDict]:
    rows, e = [], prof["events_per_feature"]
    for f in prof["features"]:
        budget.check()
        root = tmp / f"h{f}"
        total = 0
        for w in range(f):
            tt = ("ENGINEERING", "BUGFIX")[w % 2]
            total += build_journal(root / "features" / f"WI-{w}" / "lifecycle-journal.jsonl",
                                   [make_event(i, f"WI-{w}", tt) for i in range(e)])
        t0 = time.perf_counter()
        hist = decision_boundary.run_history(root, "ENGINEERING")
        seconds = time.perf_counter() - t0
        rows.append({"features": f, "events_per_feature": e, "events_total": f * e,
                     "bytes_total": total, "run_history_ms": round(seconds * 1000, 1),
                     "runs_found": len(hist), "runs_expected": (f + 1) // 2 * (e // 4)})
    return rows


# ─── учёт расхода: чтение целиком против запроса в SQLite ────────────────────────────────────────

def _ledger_sqlite(db: Path, recs: list[JsonDict]) -> JsonDict:
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE usage(workitem_id TEXT, task_type TEXT, cost REAL, body TEXT)")
    con.execute("CREATE INDEX usage_wi ON usage(workitem_id)")
    t0 = time.perf_counter()
    with con:
        con.executemany("INSERT INTO usage VALUES (?,?,?,?)",
                        [(r["workitem_id"], r["task_type"], r["cost"], json.dumps(r)) for r in recs])
    insert_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    one = con.execute("SELECT count(*), sum(cost) FROM usage WHERE workitem_id=?", ("WI-7",)).fetchone()
    one_s = time.perf_counter() - t0
    t0 = time.perf_counter()
    con.execute("SELECT task_type, count(*), sum(cost) FROM usage GROUP BY task_type").fetchall()
    all_s = time.perf_counter() - t0
    con.close()
    return {"bulk_insert_ms": round(insert_s * 1000, 1), "one_workitem_ms": round(one_s * 1000, 2),
            "one_workitem_rows": one[0], "group_by_all_ms": round(all_s * 1000, 1)}


def section_ledger(tmp: Path, prof: JsonDict, budget: Budget) -> list[JsonDict]:
    rows = []
    for n in prof["ledger_sizes"]:
        budget.check()
        root = tmp / f"l{n}"
        recs = [make_usage(i, f"WI-{i % 500}") for i in range(n)]
        path = usage_ledger._product_path(root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
        t0 = time.perf_counter()
        loaded = usage_ledger.load_product(root)
        load_s = time.perf_counter() - t0
        t0 = time.perf_counter()
        agg = usage_ledger.aggregate(loaded)
        agg_s = time.perf_counter() - t0
        rows.append({"records": n, "bytes": path.stat().st_size, "load_ms": round(load_s * 1000, 1),
                     "aggregate_ms": round(agg_s * 1000, 1), "calls": agg["calls"],
                     "sqlite": _ledger_sqlite(tmp / f"l{n}.db", recs)})
    return rows


# ─── история в git ───────────────────────────────────────────────────────────────────────────────

# Потолок одной git-операции замера: `git gc` на 100 000 записей занимал до ~50 с; зависший git не
# должен вешать прогон (контракт tests/contracts/test_no_unbounded_git.py).
GIT_TIMEOUT_S = 600


def _git(repo: Path, *args: str) -> float:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "spike", "GIT_AUTHOR_EMAIL": "spike@example.invalid",
           "GIT_COMMITTER_NAME": "spike", "GIT_COMMITTER_EMAIL": "spike@example.invalid"}
    t0 = time.perf_counter()
    subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True,
                   timeout=GIT_TIMEOUT_S)
    return time.perf_counter() - t0


def _dir_bytes(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _append_run(repo: Path, i: int) -> None:
    """Один прогон: 10 записей расхода в ledger продукта и задачи + 8 событий в журнал работы."""
    recs = [make_usage(i * 10 + j, "WI-1") for j in range(10)]
    for p in (usage_ledger._product_path(repo), usage_ledger._task_path(repo, "WI-1")):
        with p.open("a", encoding="utf-8") as fh:
            fh.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
    for j in range(8):
        lifecycle_store.journal_append(repo / "features" / "WI-1" / "lifecycle-journal.jsonl",
                                       make_event(i * 8 + j))


def section_git(tmp: Path, prof: JsonDict, budget: Budget) -> list[JsonDict]:
    rows = []
    for n in prof["git_ledger_sizes"]:
        budget.check()
        repo = tmp / f"g{n}"
        ledger = usage_ledger._product_path(repo)
        ledger.parent.mkdir(parents=True)
        ledger.write_text("".join(json.dumps(make_usage(i, f"WI-{i % 500}"), ensure_ascii=False) + "\n"
                                  for i in range(n)), encoding="utf-8")
        (repo / "features" / "WI-1").mkdir(parents=True)
        usage_ledger._task_path(repo, "WI-1").write_text("", encoding="utf-8")
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _dir_bytes(repo / ".git")
        commit_s = []
        for i in range(prof["git_commits"]):
            budget.check()
            _append_run(repo, i)
            commit_s.append(_git(repo, "add", "-A") + _git(repo, "commit", "-q", "-m", f"run {i}"))
        grown = _dir_bytes(repo / ".git")
        gc_s = _git(repo, "gc", "-q")
        c = len(commit_s)
        rows.append({"ledger_records": n, "ledger_bytes": ledger.stat().st_size, "commits": c,
                     "git_bytes_base": base, "git_bytes_after_commits": grown,
                     "growth_per_commit_bytes": (grown - base) // c if c else None,
                     "commit_median_ms": _median_ms(commit_s) if c else None,
                     "git_bytes_after_gc": _dir_bytes(repo / ".git"), "gc_ms": round(gc_s * 1000, 1)})
    return rows


# ─── сборка отчёта ───────────────────────────────────────────────────────────────────────────────

RUNNERS = {"concurrency": section_concurrency, "journal": section_journal,
           "history": section_history, "ledger": section_ledger, "git": section_git}


def environment() -> JsonDict:
    git = subprocess.run(["git", "--version"], capture_output=True, text=True, check=False, timeout=15)
    return {"python": platform.python_version(), "platform": platform.platform(),
            "machine": platform.machine(), "cpu_count": os.cpu_count(), "git": git.stdout.strip(),
            "fsync_note": ("на macOS os.fsync не делает F_FULLFSYNC: цена fsync здесь ниже, чем на "
                           "Linux с ext4 и data=ordered") if sys.platform == "darwin" else None}


def run(profile: str, sections: tuple[str, ...], max_seconds: float) -> JsonDict:
    """Прогнать выбранные разделы во временном каталоге. -> отчёт (каталог удаляется)."""
    prof, budget = PROFILES[profile], Budget(max_seconds)
    report: JsonDict = {"kind": "storage-spike", "issue": 1415, "profile": profile,
                        "environment": environment(), "sections": {}, "not_measured": []}
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="ai-ops-storage-spike-") as tmp:
        for name in sections:
            try:
                report["sections"][name] = RUNNERS[name](Path(tmp) / name, prof, budget)
            except BudgetExceeded:
                report["not_measured"].append({"section": name, "reason": "время прогона вышло"})
    report["elapsed_s"] = round(time.perf_counter() - t0, 1)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile", choices=sorted(PROFILES), default="quick")
    ap.add_argument("--sections", default=",".join(SECTIONS))
    ap.add_argument("--max-seconds", type=float, default=300.0)
    ap.add_argument("--output", type=Path)
    args = ap.parse_args(argv)
    sections = tuple(s for s in args.sections.split(",") if s)
    unknown = [s for s in sections if s not in RUNNERS]
    if unknown or not sections:
        print(f"НЕ ИСПОЛНЕНО: неизвестные разделы {unknown} (есть: {', '.join(SECTIONS)})", file=sys.stderr)
        return 2
    if "git" in sections and shutil.which("git") is None:
        print("НЕ ИСПОЛНЕНО: раздел git требует git в PATH", file=sys.stderr)
        return 2
    report = run(args.profile, sections, args.max_seconds)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
