#!/usr/bin/env python3
"""Можно ли выпуску взять результат полного набора из PR вместо повторного прогона (2026-12-07).

Выпуск гонял package-quality заново на коммите main (~35 мин), даже когда в main лежало ровно то
дерево файлов, что уже прошло тот же набор в PR. Повтор на идентичном дереве не даёт нового сигнала.

Результат PR засчитывается, только если ВСЁ верно:
  1. коммит main получен из PR (GitHub связывает его с PR);
  2. дерево файлов main (`<sha>^{tree}`) совпадает с деревом головы PR — то есть проверялось то же
     содержимое, включая сами workflow;
  3. последний завершённый прогон package-quality по событию pull_request на голове PR — success;
  4. в нём каждая джоба — success (не skipped: черновой PR пропускает quality и всё равно зелёный),
     кроме наблюдательной smoke-macos, которую и релизный гейт не ждёт;
  5. в нём есть все группы `quality (…)` из матрицы package-quality.yml этого дерева.
Не выполнено хоть что-то — `reuse=false`, и выпуск гоняет полный набор как раньше.
"""
from __future__ import annotations

import json
from typing import Any
import re
import subprocess
import sys
from pathlib import Path

ADVISORY = ("smoke-macos",)
WORKFLOW = "package-quality.yml"


def matrix_groups(workflow_text: str) -> set[str]:
    """Группы quality из матрицы package-quality.yml."""
    return set(re.findall(r"^\s*-\s*group:\s*([\w.-]+)\s*$", workflow_text, re.M))


def decide(*, main_tree: str, head_tree: str | None, run: dict | None, jobs: list[dict],
           groups: set[str]) -> tuple[bool, str]:
    """Чистое решение: (засчитать ли результат PR, причина)."""
    if not head_tree:
        return False, "коммит main не связан с PR — нужен полный прогон"
    if main_tree != head_tree:
        return False, "дерево main отличается от проверенного в PR (main сдвинулся) — нужен полный прогон"
    if not run:
        return False, "нет завершённого прогона package-quality по PR на этой голове"
    if run.get("conclusion") != "success":
        return False, f"последний прогон package-quality по PR: {run.get('conclusion')}"
    bad = [f"{j['name']}={j.get('conclusion')}" for j in jobs
           if j.get("conclusion") != "success" and not j["name"].startswith(ADVISORY)]
    if bad:
        return False, "в прогоне PR не все джобы зелёные: " + ", ".join(bad)
    seen = {m.group(1) for j in jobs if (m := re.match(r"quality \(([\w.-]+),", j["name"]))}
    missing = sorted(groups - seen)
    if not groups or missing:
        return False, f"в прогоне PR нет групп quality: {missing or 'матрица пуста'}"
    return True, f"дерево main = дерево PR, прогон {run.get('id')} зелёный целиком — повтор не нужен"


def _out(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def _gh(path: str) -> Any:
    return json.loads(_out("gh", "api", path))


def main(repo: str, sha: str) -> int:
    main_tree = _out("git", "rev-parse", f"{sha}^{{tree}}")
    pulls = _gh(f"repos/{repo}/commits/{sha}/pulls")
    pr = pulls[0]["number"] if isinstance(pulls, list) and pulls else None
    head_tree = run = None
    jobs: list[dict] = []
    if pr:
        head = _gh(f"repos/{repo}/pulls/{pr}")["head"]["sha"]
        _out("git", "fetch", "-q", "--depth=1", "origin", f"refs/pull/{pr}/head")
        if _out("git", "rev-parse", "FETCH_HEAD") == head:
            head_tree = _out("git", "rev-parse", "FETCH_HEAD^{tree}")
        runs = _gh(f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?head_sha={head}&event=pull_request&per_page=20")
        done = [r for r in runs.get("workflow_runs", []) if r.get("status") == "completed"]
        run = max(done, key=lambda r: (r["run_number"], r.get("run_attempt", 1)), default=None)
        if run:
            jobs = _gh(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100").get("jobs", [])
    groups = matrix_groups(Path(".github/workflows", WORKFLOW).read_text(encoding="utf-8"))
    reuse, reason = decide(main_tree=main_tree, head_tree=head_tree, run=run, jobs=jobs, groups=groups)
    sys.stdout.write(f"reuse={'true' if reuse else 'false'}\nreason=PR #{pr}: {reason}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
