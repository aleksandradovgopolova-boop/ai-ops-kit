#!/usr/bin/env python3
"""Можно ли выпуску взять результат полного набора из PR вместо повторного прогона (2026-12-07).

Выпуск гонял package-quality заново на коммите main (~35 мин), даже когда в main лежало ровно то
дерево файлов, что уже прошло тот же набор в PR. Повтор на идентичном дереве не даёт нового сигнала.

Результат PR засчитывается, только если ВСЁ верно:
  1. коммит main получен из PR (GitHub связывает его с PR);
  2. дерево файлов main совпадает с головой PR И фактическим checkout всех обязательных jobs;
  3. последний прогон package-quality по событию pull_request на голове PR завершён — success;
  4. в нём каждая джоба — success (не skipped: черновой PR пропускает quality и всё равно зелёный),
     кроме наблюдательной smoke-macos, которую и релизный гейт не ждёт;
  5. все обязательные jobs из quality/premerge-checks.json присутствуют ровно один раз;
     данные относятся к одному точному run/attempt/head; native checkout logs однозначны.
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
           groups: set[str], required_jobs: set[str], tested_tree: str | None) -> tuple[bool, str]:
    """Чистое решение: (засчитать ли результат PR, причина)."""
    if not head_tree:
        return False, "коммит main не связан с PR — нужен полный прогон"
    if main_tree != head_tree:
        return False, "дерево main отличается от проверенного в PR (main сдвинулся) — нужен полный прогон"
    if not run:
        return False, "нет завершённого прогона package-quality по PR на этой голове"
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        return False, f"последний прогон package-quality по PR: {run.get('conclusion')}"
    problem = _job_problem(jobs, required_jobs, run)
    if problem:
        return False, problem
    seen = {m.group(1) for j in jobs if (m := re.match(r"quality \(([\w.-]+),", j["name"]))}
    missing = sorted(groups - seen)
    if not groups or missing:
        return False, f"в прогоне PR нет групп quality: {missing or 'матрица пуста'}"
    if not tested_tree or tested_tree != main_tree:
        return False, "фактически проверенное дерево не подтверждено или отличается — нужен полный прогон"
    return True, f"дерево main = фактически проверенное дерево PR, прогон {run.get('id')} зелёный целиком — повтор не нужен"


def _job_problem(jobs: list[dict], required: set[str], run: dict) -> str:
    names = [j.get("name") for j in jobs]
    if not required or any(not isinstance(n, str) for n in names) or len(set(names)) != len(names):
        return "пустой список обязательных jobs или неоднозначные jobs — нужен полный прогон"
    missing = sorted(required - set(names))
    if missing:
        return "в прогоне PR нет обязательных jobs: " + ", ".join(missing)
    ids = [j.get("id") for j in jobs]
    if any(type(i) is not int or i <= 0 for i in ids) or len(set(ids)) != len(ids):
        return "неоднозначные идентификаторы jobs — нужен полный прогон"
    for job in jobs:
        if job["name"] in ADVISORY:
            continue
        if (job["name"] not in required or job.get("run_id") != run["id"]
                or job.get("run_attempt") != run["run_attempt"] or job.get("head_sha") != run["head_sha"]):
            return "неподтверждённая привязка jobs к прогону — нужен полный прогон"
        if job.get("status") != "completed" or job.get("conclusion") != "success":
            return f"в прогоне PR не все джобы зелёные: {job['name']}={job.get('conclusion')}"
    return ""


def _out(*cmd: str) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8", timeout=30).stdout.strip()


def _gh(path: str) -> Any:
    return json.loads(_out("gh", "api", path))


def checkout_commit(log: str) -> str | None:
    """Один native git log checkout; нет/несколько наблюдений не дают привязку."""
    stamp = r"\d{4}-\d\d-\d\dT[\d:.]+Z "
    matches = re.findall(r"^" + stamp + r"\[command\][^\n]*[/\\]git(?:\.exe)? log -1 --format=%H\r?\n"
                         + stamp + r"([0-9a-f]{40})\r?$", log, re.M)
    return matches[0] if len(matches) == 1 else None


def _tested_tree(repo: str, jobs: list[dict], required: set[str]) -> str | None:
    # Новый gh защищает терминал от ANSI в logs. Тело только capture_output→parser,
    # никогда не выводится в терминал; флаг не меняет API permissions. Старый gh без флага тоже работает.
    flags = ("--allow-escape-sequences",) if "--allow-escape-sequences" in _out("gh", "api", "--help") else ()
    commits = set()
    for job in jobs:
        if job["name"] not in required:
            continue
        commit = checkout_commit(_out("gh", "api", *flags, f"repos/{repo}/actions/jobs/{job['id']}/logs"))
        if not commit:
            return None
        commits.add(commit)
    if len(commits) != 1:
        return None
    sha = commits.pop()
    obj = _gh(f"repos/{repo}/git/commits/{sha}")
    tree = obj["tree"]["sha"]
    return tree if obj["sha"] == sha and re.fullmatch(r"[0-9a-f]{40}", tree) else None


def _required_jobs(workflow: str) -> set[str]:
    names = json.loads(Path("quality/premerge-checks.json").read_text(encoding="utf-8"))[WORKFLOW]
    if (not isinstance(names, list) or not names or any(not isinstance(n, str) for n in names)
            or len(set(names)) != len(names)):
        raise ValueError("invalid required jobs")
    # Один canonical список; новый workflow job без policy не разрешает reuse.
    job_ids = set(re.findall(r"^  ([\w-]+):\s*$", workflow.partition("\njobs:")[2], re.M)) - {"quality", *ADVISORY}
    if not job_ids or any(not any(n == j or n.startswith(j + " (") for n in names) for j in job_ids):
        raise ValueError("workflow jobs differ from policy")
    return set(names)


def main(repo: str, sha: str) -> int:
    pr = None
    try:
        main_tree = _out("git", "rev-parse", f"{sha}^{{tree}}")
        workflow = Path(".github/workflows", WORKFLOW).read_text(encoding="utf-8")
        required = _required_jobs(workflow)
        pulls = _gh(f"repos/{repo}/commits/{sha}/pulls")
        merged = [p for p in pulls if p.get("merge_commit_sha") == sha and p.get("merged_at")]
        head_tree = run = tested_tree = None
        jobs: list[dict] = []
        if len(merged) == 1:
            pr = merged[0]["number"]
            pull = _gh(f"repos/{repo}/pulls/{pr}")
            if pull.get("merged") is not True or pull.get("merge_commit_sha") != sha:
                raise ValueError("PR identity changed")
            head = pull["head"]["sha"]
            _out("git", "fetch", "-q", "--depth=1", "origin", f"refs/pull/{pr}/head")
            if _out("git", "rev-parse", "FETCH_HEAD") == head:
                head_tree = _out("git", "rev-parse", "FETCH_HEAD^{tree}")
            runs = _gh(f"repos/{repo}/actions/workflows/{WORKFLOW}/runs?head_sha={head}&event=pull_request&per_page=20")
            run = max(runs.get("workflow_runs", []), key=lambda r: (r["id"], r["run_attempt"]), default=None)
            if run:
                if (run["head_sha"] != head or run["event"] != "pull_request"
                        or run["path"] != f".github/workflows/{WORKFLOW}"):
                    raise ValueError("run identity mismatch")
                batch = _gh(f"repos/{repo}/actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100")
                jobs = batch["jobs"]
                if batch["total_count"] != len(jobs):
                    raise ValueError("incomplete jobs")
                if (head_tree == main_tree and run.get("status") == "completed"
                        and run.get("conclusion") == "success" and not _job_problem(jobs, required, run)):
                    tested_tree = _tested_tree(repo, jobs, required)
        reuse, reason = decide(main_tree=main_tree, head_tree=head_tree, run=run, jobs=jobs,
                               groups=matrix_groups(workflow), required_jobs=required, tested_tree=tested_tree)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, AttributeError):
        # Ошибка чтения evidence — явный fallback к существующему full-gate, не skip и не PASS.
        reuse, reason = False, "привязка полного PR evidence недоступна или неоднозначна — нужен полный прогон"
    sys.stdout.write(f"reuse={'true' if reuse else 'false'}\nreason=PR #{pr}: {reason}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
