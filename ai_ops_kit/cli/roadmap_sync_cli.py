#!/usr/bin/env python3
"""CLI-адаптер команды `roadmap sync-issues`: сеть (`gh`) и оркестрация вокруг чистого ядра.

Вынесено из `ai_ops_cli_intents.py`, чтобы держать интенты под ратчетом размера модуля. Ядро сверки
(чистая функция на инъектируемом порте) — в `ai_ops_kit.planning.roadmap_issue_sync`; здесь только
сторона с побочными эффектами: адаптер `GhIssueClient` к `gh` и печать плана/итога.
"""
from __future__ import annotations

import json


class GhIssueClient:
    """Адаптер порта трекера к `gh` в каталоге дочки. Сеть и побочные эффекты — здесь, не в ядре."""

    def __init__(self, root, *, label, description):
        self._label = label
        self._description = description
        self._root = str(root)
        self._label_ensured = False

    def _run(self, args, *, input=None, check=True):
        import subprocess
        return subprocess.run(["gh", *args], cwd=self._root, input=input,
                              capture_output=True, encoding="utf-8", check=check)

    def list(self):
        from ai_ops_kit.planning import roadmap_issue_sync as _s
        issues = []
        page = 1
        while True:
            r = self._run(["api", "--method", "GET", "repos/{owner}/{repo}/issues",
                           "-f", "state=all", "-f", f"labels={self._label}", "-f", "sort=created",
                           "-f", "direction=asc", "-F", "per_page=100", "-F", f"page={page}"])
            rows = json.loads(r.stdout)
            if not isinstance(rows, list):
                raise ValueError("GitHub вернул неполный список задач")
            issues.extend(_s.Issue(number=int(x["number"]), title=x["title"],
                                   body=x["body"] or "", state=x["state"].lower())
                          for x in rows if "pull_request" not in x)
            if len(rows) < 100:
                return issues
            page += 1

    def _ensure_label(self):
        if self._label_ensured:
            return
        self._run(["label", "create", self._label, "--color", "1d76db",
                   "--description", self._description], check=False)
        self._label_ensured = True

    def create(self, title, body, labels):
        self._ensure_label()
        args = ["issue", "create", "--title", title, "--body-file", "-"]
        for lb in labels:
            args += ["--label", lb]
        r = self._run(args, input=body)
        if not (r.stdout or "").strip():
            raise ValueError("GitHub не вернул номер созданной задачи")
        url = r.stdout.strip().splitlines()[-1]
        return int(url.rstrip("/").split("/")[-1])

    def edit(self, number, body):
        self._run(["issue", "edit", str(number), "--body-file", "-"], input=body)

    def reopen(self, number):
        self._run(["issue", "reopen", str(number)])

    def close(self, number):
        self._run(["issue", "close", str(number)])


def run_roadmap_sync(child_root, a):
    """`roadmap sync-issues`: свести GitHub Issues с роадмапом (эпик на направление + подзадачи).

    Дефолт — СУХОЙ прогон (показать план); `--apply` выполняет. Нет доступа к GitHub — честное
    третье состояние (код 2, «не проверено»), а НЕ пустой план с кодом 0."""
    import subprocess
    from ai_ops_kit.planning import roadmap_manager
    from ai_ops_kit.planning import roadmap_issue_sync as sync_mod
    from ai_ops_kit.planning import delivery_plan as _plan
    js = a.json
    apply = bool(getattr(a, "apply", False))
    try:
        rep = roadmap_manager.check(child_root)
    except _plan.PlanCorrupt as e:
        print(f"ОШИБКА: {e}")
        return 1
    if rep.get("errors"):
        for e in rep["errors"]:
            print(f"  ✗ {e}")
        return 1
    plan_yaml = _plan.load(child_root)
    items = _plan.items(plan_yaml) if plan_yaml else []
    client = GhIssueClient(child_root, label=sync_mod.LABEL, description="Трекер направления роадмапа (sync-issues)")
    try:
        result = sync_mod.sync(rep, items, client, apply=apply)
    except FileNotFoundError:
        print("  · не проверено: не найден `gh` — установите GitHub CLI и `gh auth login`")
        return 2
    except subprocess.CalledProcessError as e:
        reason = (e.stderr or e.stdout or str(e)).strip().splitlines()[-1:] or [str(e)]
        print(f"  · не проверено: GitHub недоступен — {reason[0]}")
        return 2
    return render_sync_plan(result, apply, js,
                            in_sync_message="Issue-трекер уже сведён с роадмапом — заводить и закрывать нечего.",
                            closed_reason="направление/работа больше не открыты",
                            command="roadmap sync-issues")


def render_sync_plan(result, apply, js, *, in_sync_message, closed_reason, command, suffix=""):
    """Единый JSON и формат плана, предметные сообщения остаются у команд."""
    if js:
        print(json.dumps({
            "apply": apply, "in_sync": result.in_sync,
            "create": [{"key": x.key, "title": x.title, "number": x.number} for x in result.creates],
            "update": [{"key": x.key, "number": x.number} for x in result.updates],
            "close": [{"key": x.key, "number": x.number} for x in result.closes],
        }, ensure_ascii=False, indent=2))
        return 0
    if result.in_sync:
        print(in_sync_message)
        return 0
    verb = "Выполнено" if apply else "План (сухой прогон)"
    print(f"{verb}: завести {len(result.creates)}, обновить {len(result.updates)}, "
          f"закрыть {len(result.closes)}.{suffix}")
    for x in result.creates:
        tag = f"#{x.number}" if x.number else "(new)"
        print(f"  + завести {tag}: {x.title}")
    for x in result.updates:
        print(f"  ~ обновить #{x.number}: {x.title}")
    for x in result.closes:
        print(f"  − закрыть #{x.number}: {x.title} ({closed_reason})")
    if not apply:
        print(f"\nЭто предпросмотр. Применить: `{command} --apply`.")
    return 0
