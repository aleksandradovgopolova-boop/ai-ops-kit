"""Read model собственного выпуска. Не выполняет merge, release или доставку дочке."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import subprocess

import yaml

from ai_ops_kit.devtools import release_assembly, release_selection
from ai_ops_kit.planning import plan_model, plan_validate
from ai_ops_kit.validation import validate_release_claims

_SHA = re.compile(r"^[0-9a-f]{40}$")
PUBLIC_PROJECTION_SCOPE = "public-v1"
_CI_INPUTS = ("quality/premerge-checks.json", ".github/workflows/package-quality.yml",
              ".github/workflows/docs.yml", ".github/workflows/pr-smoke.yml",
              "pyproject.toml", ".python-version", "pytest.ini", "scripts/check-full.sh",
              *[".github/ci-groups/" + n + ".sh" for n in
                ("fast-1", "fast-2", "fast-3", "fast-4", "selftests-a", "selftests-m",
                 "selftests-u", "selftests-p", "contracts", "pipeline-e2e")])
_INPUTS = ("VERSION", "planning/plan.yaml", "quality/premerge-checks.json",
           "registry/release-claims.yaml", ".github/workflows/release.yml",
           ".github/workflows/package-quality.yml", "history/plan-history.yaml",
           "registry/communication-policy.yaml", ".github/workflows/status-dashboard.yml",
           "ai_ops_kit/devtools/release_plan.py", "ai_ops_kit/devtools/release_plan_sources.py",
           "ai_ops_kit/devtools/release_plan_state.py", "ai_ops_kit/devtools/release_plan_etags.py",
           "ai_ops_kit/devtools/release_assembly.py", "ai_ops_kit/devtools/release_selection.py",
           "ai_ops_kit/integrations/github.py", "ai_ops_kit/planning/plan_model.py",
           "ai_ops_kit/planning/plan_validate.py", "ai_ops_kit/validation/validate_release_claims.py", *_CI_INPUTS)

# Диагностика не является evidence и никогда не содержит текст внешнего источника.
_SNAPSHOT_CODES = frozenset({
    "snapshot_invalid", "github_read_permission_denied", "github_read_failed",
    "source_io_unavailable", "source_invalid", "collection_total_invalid_or_changed",
    "collection_page_invalid", "collection_identity_duplicate", "collection_incomplete",
    "collection_budget_exceeded", "git_evidence_unavailable", "ancestor_identity_invalid",
    "historical_ancestry_unavailable", "dependency_pr_invalid", "closing_issues_unavailable",
    "api_object_missing", "published_release_unknown", "release_tag_invalid",
    "release_tag_depth_exceeded", "release_commit_invalid", "workflow_identity_invalid",
    "open_pr_identity_invalid", "open_pr_sha_invalid", "open_pr_budget_exceeded",
    "open_pr_inventory_ambiguous", "open_pr_identity_changed", "open_pr_ci_changed",
    "repository_unknown", "repository_mismatch", "checkout_not_default_branch",
    "closing_issues_changed", "issues_changed", "ci_changed", "release_ci_changed",
    "default_branch_changed", "published_release_changed", "release_inputs_changed",
})
_DIAGNOSTIC_WORKFLOWS = frozenset({"docs.yml", "pr-smoke.yml", "package-quality.yml", "release.yml"})
_DIAGNOSTIC_FIELDS = frozenset({"pr_details", "head_pull_links", "workflow_runs", "commit_pull_links",
                               "identity", "head_sha", "base_sha", "jobs", "closing_issues",
                               "issues", "ci_signature", "release_ci_signature", "main_sha",
                               "published_release", "input_digests"})


def snapshot_diagnostic(value):
    """Закрытая проекция: даже подложенный snapshot не переносит произвольные строки."""
    if not isinstance(value, dict) or type(value.get("code")) is not str or value["code"] not in _SNAPSHOT_CODES:
        return None
    safe = {"code": value["code"]}
    sha = value.get("commit_sha")
    if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha):
        safe["commit_sha"] = sha
    for key in ("pr", "run_id", "attempt"):
        number = value.get(key)
        if type(number) is int and 0 < number < 2**63:
            safe[key] = number
    for key, allowed in (("workflow", _DIAGNOSTIC_WORKFLOWS), ("field", _DIAGNOSTIC_FIELDS)):
        if type(value.get(key)) is str and value[key] in allowed:
            safe[key] = value[key]
    return safe


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def input_digests(root):
    root = Path(root).resolve()
    result = {}
    names = [*_INPUTS, *[p.relative_to(root).as_posix() for p in sorted((root / "newsfragments").glob("*.md"))]]
    for name in names:
        path = root / name
        if not path.resolve().is_relative_to(root) or not path.is_file():
            raise ValueError("release input missing or outside repository")
        result[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _intent(plan):
    if plan_model.RELEASE_INTENT_KEY in plan:
        errors = plan_validate._release_intent_errors(plan_model.release_intent(plan))
        if errors:
            raise ValueError("invalid release_intent")
        return plan_model.release_intent(plan)
    milestone = plan_model.current_milestone(plan) or {}
    return {"id": "kit-release", "milestone": milestone.get("name") or "Проверенный выпуск",
            "candidate_limit": 0}


def _version(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ValueError("invalid exact version")
    return tuple(map(int, value.split(".")))


def _history(snapshot):
    source, published = snapshot["source"], snapshot["published"]
    head, base = source["sha"], published["sha"]
    if not _SHA.fullmatch(head) or not _SHA.fullmatch(base):
        raise ValueError("invalid source SHA")
    rows = snapshot["commits"]
    by_sha = {r["sha"]: r for r in rows}
    if len(by_sha) != len(rows) or any(not _SHA.fullmatch(sha) for sha in by_sha):
        raise ValueError("ambiguous commit inventory")
    seen, cursor = set(), head
    while cursor != base:
        if cursor in seen or cursor not in by_sha:
            raise ValueError("release first-parent ancestry incomplete or cyclic")
        seen.add(cursor)
        parents = by_sha[cursor]["parents"]
        if not isinstance(parents, list) or not parents or any(not _SHA.fullmatch(p) for p in parents):
            raise ValueError("invalid commit parents")
        cursor = parents[0]
    if set(by_sha) != seen:
        raise ValueError("release inventory contains foreign commits")
    return by_sha


def validate_policy(policy):
    if not isinstance(policy, dict) or not policy:
        raise ValueError("empty CI policy")
    for workflow, names in policy.items():
        if (not isinstance(workflow, str) or not re.fullmatch(r"[\w-]+\.yml", workflow)
                or not isinstance(names, list) or not names
                or any(not isinstance(n, str) or not n for n in names)
                or len(set(names)) != len(names)):
            raise ValueError("invalid CI policy")


def _saved_checks_match(saved, names, prior):
    if prior.get("public_scope") == PUBLIC_PROJECTION_SCOPE:
        return "checks" not in saved and saved.get("checks_digest") == digest(names)
    return "checks_digest" not in saved and saved.get("checks") == names


def _archived_binding(pr, run, workflow, names, prior):
    """prior поступает только из проверенного previous(), не из snapshot/локального JSON."""
    rows = [r for r in [*prior.get("implementations", []), *prior.get("dependency_implementations", [])]
            if r.get("pr") == pr["number"]]
    if not rows:
        rows = [r for r in prior.get("ci_archive", []) if r.get("pr") == pr["number"]]
        if (pr.get("merged") is not True or pr.get("state") != "closed"
                or pr.get("merge_parent") != pr["base_sha"] or len(rows) != 1):
            return False
        row = rows[0]
        saved = row.get("ci_evidence", {}).get(workflow, {})
        return (row.get("head") == pr["head_sha"] and row.get("base") == pr["base_sha"]
                and type(saved.get("run")) is int and type(saved.get("attempt")) is int
                and saved["run"] == run["id"] and saved["attempt"] == run["run_attempt"]
                and _saved_checks_match(saved, names, prior)
                and saved.get("jobs_digest") == digest(run.get("jobs", [])))
    if len(rows) != 1:
        return False
    row = rows[0]
    if (row.get("head") != pr["head_sha"] or row.get("base") != pr["base_sha"]
            or row.get("merge_sha") != pr["merge_sha"] or row.get("ci_observed") is not True
            or row.get("merged_change_observed") is not True):
        return False
    saved = row.get("ci_evidence", {}).get(workflow, {})
    return (type(saved.get("run")) is int and type(saved.get("attempt")) is int
            and saved["run"] == run["id"] and saved["attempt"] == run["run_attempt"]
            and _saved_checks_match(saved, names, prior)
            and ("jobs_digest" not in saved or saved["jobs_digest"] == digest(run.get("jobs", []))))


_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def _post_merge_binding(pr, run):
    """Связь run→PR после слияния, когда GitHub уже очистил `pull_requests` у run.

    Без архива: run того же репозитория (не форка), той же ветки и того же head-коммита,
    запущен до слияния; head-коммит принадлежит ровно этому PR; слияние легло на ту же базу,
    что видел PR. Любое расхождение — не связь, а не «почти связь».
    """
    head_repo, created, merged_at = pr.get("head_repo"), run.get("created_at"), pr.get("merged_at")
    return (pr.get("merged") is True and pr.get("state") == "closed"
            and pr.get("same_repo_head") is True and pr.get("merge_parent") == pr.get("base_sha")
            and pr.get("head_prs") == [pr["number"]]
            and isinstance(head_repo, str) and isinstance(run.get("head_repository"), str)
            and run["head_repository"].casefold() == head_repo.casefold()
            and isinstance(pr.get("head_ref"), str) and run.get("head_branch") == pr["head_ref"]
            and all(isinstance(t, str) and _STAMP.fullmatch(t) for t in (created, merged_at))
            and created <= merged_at)


def _ci_observed(pr, records, policy, prior=None):
    """Наблюдение exact PR CI, не independent review и не stock premerge admission."""
    evidence = {}
    for workflow, names in policy.items():
        candidates = [r for r in records if r.get("path") == ".github/workflows/" + workflow]
        if not candidates:
            return False, evidence
        if any(type(r.get("id")) is not int or type(r.get("run_attempt")) is not int
               or r["id"] < 1 or r["run_attempt"] < 1 for r in candidates):
            raise ValueError("invalid workflow identity")
        run = max(candidates, key=lambda r: (r["id"], r["run_attempt"]))
        bound = any(p.get("number") == pr["number"] and
                    p.get("head", {}).get("sha") == pr["head_sha"] and
                    p.get("base", {}).get("sha") == pr["base_sha"]
                    for p in run.get("pull_requests", []))
        if not bound and run.get("pull_requests") == []:
            bound = _post_merge_binding(pr, run)
        if not bound and run.get("pull_requests") == [] and prior is not None:
            bound = _archived_binding(pr, run, workflow, names, prior)
        if (run.get("head_sha") != pr["head_sha"] or run.get("event") != "pull_request"
                or not bound or run.get("status") != "completed"
                or run.get("conclusion") != "success"
                or run.get("queried_attempt") != run["run_attempt"]):
            return False, evidence
        jobs = run.get("jobs", [])
        if type(run.get("total_jobs")) is not int or len(jobs) != run["total_jobs"]:
            return False, evidence
        for name in names:
            matches = [j for j in jobs if j.get("name") == name]
            if (len(matches) != 1 or matches[0].get("status") != "completed"
                    or matches[0].get("conclusion") != "success"):
                return False, evidence
        evidence[workflow] = {"run": run["id"], "attempt": run["run_attempt"], "checks": names,
                              "jobs_digest": digest(jobs)}
    return True, evidence


def _policy_at_commit(root, sha):
    """Список обязательных проверок на коммите или None, если объект не читается."""
    if root is None or not isinstance(sha, str) or not _SHA.fullmatch(sha):
        return None
    try:
        out = subprocess.run(["git", "show", f"{sha}:quality/premerge-checks.json"], cwd=str(root),
                             capture_output=True, text=True, encoding="utf-8", timeout=30, check=False)
        if out.returncode != 0:
            return None
        policy = json.loads(out.stdout)
        validate_policy(policy)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return policy


def _policy_at(root, sha, current):
    """Список обязательных проверок на одном SHA; иначе текущий строгий список."""
    found = _policy_at_commit(root, sha)
    return current if found is None else found


def _policy_for_pr(root, pr, current):
    """Политика того прогона CI, который проверял PR: сначала head, затем merge в main.

    Наблюдатель сверял PR со СЕГОДНЯШНИМ списком (выпуск 4.18.3), затем только merge_sha (#1684).
    Сигнатуры в capture строятся по head_sha; список проверок обязан совпадать с тем деревом.
    merge_sha нужен как запасной путь для squash и когда head недоступен в локальном clone."""
    if root is None or not isinstance(pr, dict):
        return current
    for sha in (pr.get("head_sha"), pr.get("merge_sha")):
        found = _policy_at_commit(root, sha)
        if found is not None:
            return found
    return current


def _implementation_rows(snapshot, commits, policy, prior=None, root=None):
    pulls = snapshot["pulls"]
    numbers = [p["number"] for p in pulls]
    if len(set(numbers)) != len(numbers):
        raise ValueError("ambiguous pull requests")
    rows = []
    for pr in pulls:
        if (any(not isinstance(pr.get(k), str) or not _SHA.fullmatch(pr[k])
                for k in ("head_sha", "base_sha", "merge_sha"))
                or any(type(n) is not int or n < 1 for n in pr.get("closing_issues", []))):
            raise ValueError("invalid implementation identity")
    for pr in sorted(pulls, key=lambda p: p["number"]):
        parents = commits.get(pr.get("merge_sha"), {}).get("parents", pr.get("merge_parents", []))
        pr = {**pr, "merge_parent": parents[0] if parents else None}
        if type(pr["number"]) is not int or pr["number"] <= 0:
            raise ValueError("invalid PR number")
        merged = (pr.get("merged") is True and pr.get("state") == "closed"
                  and pr.get("base_ref") == snapshot["source"]["branch"]
                  and pr.get("merge_sha") in commits
                  and type(pr.get("changed_files")) is int and pr["changed_files"] > 0)
        ci_ok, ci = _ci_observed(pr, snapshot.get("ci", {}).get(str(pr["number"]), []),
                                 _policy_for_pr(root, pr, policy), prior)
        rows.append({"pr": pr["number"], "merge_sha": pr.get("merge_sha"),
                     "head": pr.get("head_sha"), "base": pr.get("base_sha"),
                     "merged_change_observed": merged, "ci_observed": ci_ok,
                     "ci_evidence": ci, "closing_issues": sorted(pr.get("closing_issues", [])),
                     "url": f"https://github.com/{snapshot['repository']}/pull/{pr['number']}",
                     "independent_review": "unknown"})
    return rows


def _issue_rows(snapshot, implementations):
    issues = snapshot["issues"]
    if len({i["number"] for i in issues}) != len(issues):
        raise ValueError("ambiguous issues")
    result = []
    for issue in issues:
        if type(issue.get("number")) is not int or issue["number"] < 1 or issue.get("state") not in ("open", "closed"):
            raise ValueError("invalid issue")
    for issue in sorted(issues, key=lambda i: i["number"]):
        links = [p for p in implementations if issue["number"] in p["closing_issues"]]
        change = any(p["merged_change_observed"] for p in links)
        verified = any(p["merged_change_observed"] and p["ci_observed"] for p in links)
        result.append({"issue": issue["number"], "state": issue["state"],
                       "linked_prs": [p["pr"] for p in links],
                       "implementation_observed": change, "ci_chain_observed": verified,
                       "acceptance": "unknown",
                       "url": f"https://github.com/{snapshot['repository']}/issues/{issue['number']}"})
    return result


def _work_inventory(root, plan):
    history_path = Path(root) / plan_model.HISTORY_REL
    history = yaml.safe_load(history_path.read_text(encoding="utf-8")) if history_path.is_file() else {}
    closed = history.get("work", []) if isinstance(history, dict) else []
    active = plan_model.items(plan)
    all_rows = [*active, *closed]
    work = {w["id"]: w for w in all_rows}
    if len(work) != len(all_rows):
        raise ValueError("ambiguous dependency inventory")
    # Старый расчёт зависимостей допускает отсутствие списка. Пояснение при этом
    # не может утверждать, что проверило связи со всеми работами.
    complete = (isinstance(history, dict) and isinstance(history.get("work"), list)
                and isinstance(plan.get("work"), list) and len(active) == len(plan["work"])
                and all(isinstance(wid, str) and wid for wid in work))
    return work, complete


def dependency_records(root, plan, version):
    """Один транзитивный граф для collector и read model, включая прошлые циклы."""
    work, _ = _work_inventory(root, plan)
    return _dependency_records(work, version)


def _dependency_records(work, version):
    entry = work.get("next-kit-release-" + version.replace(".", "-"), {})
    states, records = {}, {}
    pending = [(d, False) for d in entry.get("depends_on", [])]
    while pending:
        dep, exiting = pending.pop()
        if exiting:
            states[dep] = "done"
            continue
        if states.get(dep) == "visiting":
            raise ValueError("cyclic release dependencies")
        if states.get(dep) == "done":
            continue
        states[dep] = "visiting"
        row = work.get(dep, {"id": dep, "status": "unknown"})
        records[dep] = row
        pending.append((dep, True))
        pending.extend((d, False) for d in row.get("depends_on", []))
    return records


def _dependencies(work, version, issue_rows, implementations):
    gaps = []
    for dep, row in _dependency_records(work, version).items():
        observed = any(i["issue"] == row.get("issue") and i["ci_chain_observed"] for i in issue_rows)
        observed |= any(p["pr"] == row.get("pr") and p["merged_change_observed"]
                        and p["ci_observed"] for p in implementations)
        if row.get("status") != "done" or not observed:
            gaps.append(dep)
    return sorted(gaps)


def semantic_fingerprint(report):
    """Meaningful transition: timestamps/publisher/run IDs и отдельные job completions не шумят."""
    return digest({"target": report.get("target_version"),
                   "commits": [r["sha"] for r in report.get("included_commits", [])],
                   "composition": report.get("composition_available"),
                   "plan": report.get("plan_ready"),
                   "evidence": report.get("implementation_evidence_complete"),
                   "blockers": report.get("blockers"),
                   "deferred": report.get("deferred_issues"), "channel": report.get("channel"),
                   "ready": report.get("release_ready"), "cycle_state": report.get("cycle_state")})


def finalize(report):
    report["blockers"] = sorted(set(report["blockers"]))
    report["input_fingerprint"] = digest({k: v for k, v in report.items()
                                          if k not in ("input_fingerprint", "semantic_fingerprint")})
    report["semantic_fingerprint"] = semantic_fingerprint(report)
    return report


def build(root, snapshot, *, prior=None):
    """Детерминированный read model; весь snapshot собирается read-only adapter отдельно."""
    root = Path(root)
    report = {"schema_version": 1, "kind": "kit-release-plan", "repository": snapshot.get("repository"),
              "source": None, "published": None,
              "cycle_state": "unknown", "composition_available": False, "implementation_evidence_complete": False,
              "release_ready": False, "publication_authorized": None, "blockers": [], "plan_ready": False,
              "delivery": {"observed": "unknown", "automatic_update_or_rollback": False}}
    try:
        inputs = input_digests(root)
        # Отсутствие новой policy-привязки в старом формате также означает unknown.
        if prior is not None and (prior.get("repository") != snapshot.get("repository")
                or any(prior.get("input_digests", {}).get(k) != inputs[k] for k in _CI_INPUTS)):
            prior = None
        if (snapshot.get("complete") is not True or snapshot.get("unchanged") is not True
                or snapshot.get("input_digests") != inputs):
            raise ValueError("incomplete or changed source")
        report["ci_archive"] = snapshot.get("ci_archive", [])
        plan = yaml.safe_load((root / "planning/plan.yaml").read_text(encoding="utf-8"))
        intent = _intent(plan)
        policy = json.loads((root / "quality/premerge-checks.json").read_text(encoding="utf-8"))
        validate_policy(policy)
        if not isinstance(snapshot.get("repository"), str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", snapshot["repository"]):
            raise ValueError("invalid repository")
        commits = _history(snapshot)
        current = (root / "VERSION").read_text(encoding="utf-8").strip()
        previous = snapshot["published"]["version"]
        if current != snapshot["source"]["version"] or _version(current) < _version(previous):
            raise ValueError("checkout version is stale")
        assembly = release_assembly.assemble(root, milestone=intent["milestone"])
        target = current if _version(current) > _version(previous) else assembly.get("target_version")
        report.update(input_digests=inputs, source={k: snapshot["source"][k] for k in ("sha", "branch", "version")},
                      published={k: snapshot["published"][k] for k in ("sha", "version", "tag", "id")})
        if not commits and not release_assembly.pending_fragments(root):
            report.update(cycle_state="idle", target_version=None, cycle_id=intent["id"] + ":idle:" + current,
                          composition_available=True, implementation_evidence_complete=True, plan_ready=True,
                          included_commits=[], implementations=[], dependency_implementations=[],
                          issues=_issue_rows(snapshot, []), fragments={}, deferred_issues=[],
                          dependency_gaps=[], unlinked_commits=[], validation=snapshot.get("validation"))
            return finalize(report)
        if not target:
            report["blockers"].append("unreleased_changes_without_fragments")
        if target and _version(target)[0] != _version(previous)[0]:
            report["blockers"].append("major_requires_owner_decision")
        implementations = _implementation_rows(snapshot, commits, policy, prior, root)
        historical = snapshot.get("dependency_pulls", [])
        if any(p.get("published_ancestor") != snapshot["published"]["sha"] for p in historical):
            raise ValueError("historical dependency ancestry unknown")
        historical_rows = _implementation_rows({**snapshot, "pulls": historical},
                                               {p["merge_sha"]: p for p in historical}, policy, prior, root)
        issues = _issue_rows(snapshot, [*implementations, *historical_rows])
        linked = {p["merge_sha"] for p in implementations if p["merged_change_observed"]}
        unlinked = sorted(set(commits) - linked)
        if unlinked:
            report["blockers"].append("unverified_merge_provenance")
        work, inventory_complete = _work_inventory(root, plan) if target else ({}, False)
        missing_deps = _dependencies(work, target, issues, [*implementations, *historical_rows]) if target else []
        if missing_deps:
            report["blockers"].append("dependency_evidence_missing")
        complete = all(p["ci_observed"] for p in implementations if p["merged_change_observed"])
        if commits and not complete:
            report["blockers"].append("implementation_ci_incomplete")
        deferred = intent.get("deferred", {})
        deferred_issues = sorted(deferred.get("issues", [])) if deferred.get("cycle_version") == target else []
        selection = (release_selection.explain(plan, intent, work, implementations, deferred_issues)
                     if target and commits and inventory_complete else None)
        report.update(cycle_state="planned", target_version=target, cycle_id=intent["id"] + ":" + str(target),
                      input_digests=inputs, source={k: snapshot["source"][k] for k in ("sha", "branch", "version")},
                      published={k: snapshot["published"][k] for k in ("sha", "version", "tag", "id")},
                      fragments=assembly.get("by_category", {}), validation=snapshot.get("validation"),
                      included_commits=[commits[sha] for sha in sorted(commits)],
                      implementations=implementations, dependency_implementations=historical_rows,
                      issues=issues, unlinked_commits=unlinked, deferred_issues=deferred_issues,
                      dependency_gaps=missing_deps, composition_available=bool(target and commits),
                      implementation_evidence_complete=bool(commits and complete and not unlinked))
        if target and current != target:
            report["blockers"].append("release_bump_pending")
        final_ok = final_release_observed(root, snapshot, policy, target)
        claims = yaml.safe_load((root / "registry/release-claims.yaml").read_text(encoding="utf-8"))
        channel_errors = validate_release_claims.channel_errors({**claims, "version": target})
        report["channel"] = {"declared": claims.get("channel"), "policy_valid_for_target": not channel_errors,
                             "earned": bool(final_ok and not channel_errors)}
        if channel_errors:
            report["blockers"].append("channel_evidence_missing")
        report["final_release_checks_observed"] = final_ok
        report["plan_ready"] = bool(report["composition_available"] and not unlinked and not missing_deps)
        report["release_ready"] = bool(report["plan_ready"] and final_ok and target == current
                                       and not report["blockers"])
        if not final_ok:
            report["blockers"].append("final_release_evidence_required")
        if selection is not None:
            report["selection"] = selection
    except (ValueError, KeyError, TypeError, AttributeError, OSError, yaml.YAMLError):
        report["blockers"].append("source_unknown_or_invalid")
        if snapshot.get("reason") in ("github_read_permission_denied", "release_snapshot_unavailable_incomplete_or_changed"):
            report["unavailable_reason"] = snapshot["reason"]
        if snapshot.get("failure_stage") in ("repository", "release_baseline", "open_pr_ci", "issue_inventory", "pull_links_and_ci", "dependencies", "final_source_consistency"):
            report["unavailable_stage"] = snapshot["failure_stage"]
        diagnostic = snapshot_diagnostic(snapshot.get("diagnostic"))
        if diagnostic:
            report["unavailable_diagnostic"] = diagnostic
    return finalize(report)


_ADVISORY_MACOS_IF = ("(github.event_name != 'pull_request' || github.event.pull_request.draft == false)"
                      " && !inputs.skip_advisory_macos")


def _release_job_results(root, policy):
    """Только известные условия stock workflow на push/dispatch; неизвестность блокирует."""
    workflow = yaml.safe_load((Path(root) / ".github/workflows/package-quality.yml").read_text(encoding="utf-8"))
    expected = {"check": "success", "release": "success"}
    for name in policy["package-quality.yml"]:
        job = workflow["jobs"].get(name.split(" (", 1)[0])
        if not isinstance(job, dict):
            raise ValueError("release job declaration missing")
        condition = job.get("if")
        if "if" not in job or condition == "github.event_name != 'pull_request' || github.event.pull_request.draft == false":
            result = "success"
        elif condition == "github.event_name == 'pull_request'":
            result = "skipped"
        elif condition == _ADVISORY_MACOS_IF:
            result = "skipped"           # release.yml передаёт skip_advisory_macos: true
        else:
            raise ValueError("release job condition unsupported")
        expected["full-gate / " + name] = result
    return expected


FULL_GATE = "full-gate"
PR_GATE_STEP = "Проверено ли это дерево полным набором в PR"
REUSED_RELEASE_CLAUSE = "(needs.check.outputs.reused == 'true' && needs.full-gate.result == 'skipped')"


def _full_gate_reused(workflow, jobs) -> bool:
    """Прогон выпуска засчитал полный набор из PR (2026-12-07). Доказательство — сам прогон:
    все записи full-gate пропущены, шаг сверки с PR в `check` прошёл, а `release` запущена. При
    пропущенном full-gate её условие истинно только по ветке reused (её наличие сверяется с
    release.yml) — иначе пропуск означал бы «выпуск не нужен» и `release` не стартовала бы."""
    if REUSED_RELEASE_CLAUSE not in str(workflow.get("jobs", {}).get("release", {}).get("if", "")):
        return False
    gate = [j for j in jobs if j.get("name") == FULL_GATE or str(j.get("name", "")).startswith(FULL_GATE + " / ")]
    if not gate or any(j.get("conclusion") != "skipped" for j in gate):
        return False
    check = [j for j in jobs if j.get("name") == "check"]
    if len(check) != 1 or check[0].get("conclusion") != "success":
        return False
    steps = [s for s in check[0].get("steps") or [] if s.get("name") == PR_GATE_STEP]
    return len(steps) == 1 and steps[0].get("status") == "completed" and steps[0].get("conclusion") == "success"


def final_release_observed(root, snapshot, policy, target):
    """Наблюдает actual stock release SHA/attempt/jobs/шаги; не даёт прав публикации."""
    if snapshot["source"]["version"] != target or release_assembly.pending_fragments(Path(root)):
        return False
    runs = snapshot.get("release_ci", [])
    if not runs:
        return False
    if any(type(r.get("id")) is not int or type(r.get("run_attempt")) is not int for r in runs):
        raise ValueError("invalid release CI")
    run = max(runs, key=lambda r: (r["id"], r["run_attempt"]))
    if (run.get("head_sha") != snapshot["source"]["sha"]
            or run.get("path") != ".github/workflows/release.yml"
            or run.get("head_branch") != snapshot["source"]["branch"]
            or run.get("event") not in ("push", "workflow_dispatch")
            or run.get("run_attempt") != run.get("queried_attempt")
            or not ((run.get("status") == "completed" and run.get("conclusion") == "success")
                    or (run.get("status") == "in_progress" and run.get("conclusion") is None))):
        return False
    jobs = run.get("jobs", [])
    if type(run.get("total_jobs")) is not int or run["total_jobs"] != len(jobs):
        return False
    workflow = yaml.safe_load((Path(root) / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    expected_jobs = _release_job_results(root, policy)
    if _full_gate_reused(workflow, jobs):
        # 2026-12-07: full-gate не повторялся — то же дерево прошло полный набор в PR (release_pr_gate).
        expected_jobs = {n: c for n, c in expected_jobs.items() if not n.startswith(FULL_GATE + " / ")}
    for shard in workflow["jobs"].get("mutation-gate", {}).get("strategy", {}).get("matrix", {}).get("shard", []):
        expected_jobs[f"mutation-gate ({shard})"] = "success"
    for name, conclusion in expected_jobs.items():
        found = [j for j in jobs if j.get("name") == name]
        if len(found) != 1:
            return False
        job = found[0]
        success = job.get("status") == "completed" and job.get("conclusion") == conclusion
        publishing = name == "release" and job.get("status") == "in_progress" and job.get("conclusion") is None
        if not (success or publishing):
            return False
    expected = [s.get("name") for s in workflow["jobs"]["release"]["steps"]
                if "python3 -m pytest" in s.get("run", "")]
    if len(expected) < 2 or any(not n for n in expected):
        return False
    steps = next(j["steps"] for j in jobs if j["name"] == "release")
    return all(len([s for s in steps if s.get("name") == name and s.get("status") == "completed"
                    and s.get("conclusion") == "success"]) == 1 for name in expected)
