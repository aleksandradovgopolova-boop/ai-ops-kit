"""Explicit prepared-session disposition; original review base never becomes runtime state."""
from __future__ import annotations

import base64
import contextlib
import copy
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import stat
import sys
import tempfile
import venv

import yaml

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_migration as pending
from ai_ops_kit.lifecycle import session_migration_store as store

RUNTIME_KEYS = ("root", "branch", "version", "managed_sha256", "config_sha256")
KIND = "prepared-session-update-snapshot"
PREPARED_UPDATE_PROTOCOL = 1
PREPARED_RECORD_VERSION = 2
PREPARED_LEDGER_PROTOCOL = 1
LEDGER = "ai-ops/uninstall.json"
REPORT = ".ai/runtime/last-update-report.json"


def _install_snapshot(root):
    # Host-owned workspaces are not installation assets. Product tracking still
    # fingerprints any tracked paths there; the installer may never write there.
    return store.inventory(root, pending.INSTALL + ('.github',), exclude=store.HOST_WORKTREES)


def _check_footprint(paths):
    for name in paths:
        if (not name or not Path(name).parts or name != Path(name).as_posix()
                or Path(name).is_absolute() or '..' in Path(name).parts
                or name == '.git' or name.startswith('.git/')):
            raise ValueError('stock footprint outside the project')
        if any(name == host or name.startswith(host + '/') or host.startswith(name + '/')
               for host in store.HOST_WORKTREES):
            raise ValueError('stock footprint overlaps host-owned worktrees')


def _git_path(root, *args):
    path = Path(sessions.git(root, "rev-parse", *args))
    return (root / path).resolve() if not path.is_absolute() else path.resolve()


def git_identity(root):
    """Linked worktrees have their own index and shared configuration/claims."""
    gitdir = _git_path(root, "--git-dir")
    common = _git_path(root, "--git-common-dir")
    if not gitdir.is_dir() or not common.is_dir():
        raise ValueError("invalid Git worktree identity")
    files = {}
    for path in (root / ".git", gitdir / "HEAD", gitdir / "index", gitdir / "commondir",
                 gitdir / "config.worktree", common / "config", common / "packed-refs",
                 *((gitdir / LEDGER,) if gitdir != common else ())):
        if path.is_file():
            files[str(path)] = store.read(path)
    # Claim ownership and shared refs are never part of the install projection.
    return {"gitdir": str(gitdir), "common": str(common), "files": files,
            "claims": store.inventory(common, ("ai-ops", "refs"))}


def _ledger_slot(identity):
    if identity["gitdir"] == identity["common"]:
        return "claims", LEDGER
    return "files", str(Path(identity["gitdir"]) / LEDGER)


def _with_ledger(identity, entry):
    group, name = _ledger_slot(identity)
    return {**identity, group: {**identity[group], name: entry}}


def _ledger(identity):
    group, name = _ledger_slot(identity)
    return identity[group].get(name)


def _file_signature(entry, *, content=False):
    if entry is None or entry.get("kind") == "directory":
        return entry
    result = {"kind": "file", "mode": entry["mode"], "sha256": store.sha(store.raw(entry))}
    if content:
        result["data"] = entry["data"]
    return result


def _report_stamp(root):
    path = root / REPORT
    try:
        with store.parent(path) as (directory, name):
            def metadata():
                info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                return dict(device=info.st_dev, inode=info.st_ino, mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns)
            first = metadata()
            signature = _file_signature(store.read(path))
            if first != metadata():
                raise ValueError("update report changed during ledger verification")
            return {**signature, **first}
    except FileNotFoundError:
        if path.exists() or path.is_symlink():
            raise
        return None


def _ledger_transition(root, original, current, before, after):
    if original is None and current is None:
        return
    if original is None or current is None or original["mode"] != current["mode"] or current["mode"] != 0o600:
        raise ValueError("uninstall ledger created, removed or mode changed")
    old, new = (json.loads(store.raw(entry)) for entry in (original, current))
    metadata = lambda doc: {k: v for k, v in doc.items() if k not in ("entries", "update_stamp", "uncertain")}
    if (metadata(old) != metadata(new) or old.get("root") != str(root) or old.get("schema_version") != 1
            or old.get("state") != "ready" or type(old.get("uncertain")) is not bool
            or type(new.get("uncertain")) is not bool or (old["uncertain"] and not new["uncertain"])
            or new.get("update_stamp") != _report_stamp(root)):
        raise ValueError("uninstall ledger ownership, state or report binding changed")
    # The captured install roots AND the stock update footprint must cover every changed file.
    a, b = old["entries"], new["entries"]
    changed = {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)}
    changed |= {k for k in a.keys() | b.keys() if a.get(k) != b.get(k)}
    observed_owner_drift = False
    for name in changed:
        old_entry = a.get(name)
        if not any(name == r or name.startswith(r + "/") for r in old["roots"]):
            if a.get(name) != b.get(name):
                raise ValueError("uninstall ledger entry outside registered roots")
            continue
        if name not in before and name not in after:
            raise ValueError("changed uninstall entry outside stock file footprint")
        prior = before.get(name)
        if old_entry is None and prior == after.get(name):
            raise ValueError("uninstall ledger cannot adopt an unchanged owner file")
        if old_entry and old_entry["after"] != _file_signature(prior):
            if not new["uncertain"] or prior != after.get(name):
                raise ValueError("uninstall ledger previous ownership does not match installed file")
            observed_owner_drift = True
        expected = {"before": old_entry["before"] if old_entry else _file_signature(prior, content=True),
                    "after": _file_signature(after.get(name))}
        if b.get(name) != expected:
            raise ValueError("uninstall ledger original owner baseline or stock fingerprint changed")
    if old["uncertain"] != new["uncertain"] and not observed_owner_drift:
        raise ValueError("uninstall ledger uncertainty changed without observed owner drift")


def _rebound_ledger(root, original, report_before, *, updated):
    doc = json.loads(store.raw(original))
    stamp = _report_stamp(root)
    if _file_signature(report_before) != ({k: stamp[k] for k in ("kind", "mode", "sha256")} if stamp else None):
        raise ValueError("original update report is not restored")
    uncertain = json.loads(store.raw(updated))["uncertain"] or doc["uncertain"]
    if doc["update_stamp"] == stamp and doc["uncertain"] == uncertain:
        return original
    doc.update(update_stamp=stamp, uncertain=uncertain)
    raw = (json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode()
    return {"data": base64.b64encode(raw).decode(), "mode": original["mode"]}


def _task(root, runtime, session):
    directory = sessions.session_dir(root, runtime, session)
    active = store.document(directory / "active.json")
    request = active.get("request_id")
    if not isinstance(request, str) or len(request) != 32 or any(c not in "0123456789abcdef" for c in request):
        raise ValueError("invalid prepared request identity")
    path = directory / (request + ".json")
    task = store.document(path)
    if (task.get("schema_version") != 1 or task.get("request_id") != request
            or task.get("runtime") != runtime or task.get("session_id") != session
            or task.get("status") not in ("running", "blocked")):
        raise ValueError("not an active prepared request")
    execution = task.get("execution") or {}
    if (execution.get("mode") != "current-session" or execution.get("prepared") is not True
            or execution.get("verification_ready") or execution.get("completion_binding")):
        raise ValueError("prepared current-session disposition only; never accepted execution")
    verification = task.get("verification")
    if verification and verification.get("phase") not in ("finished", "failed"):
        raise ValueError("verification outcome unknown or worker active; disposition refused")
    if store.raw(store.read(directory / (request + ".execution-claim"))) != b"":
        raise ValueError("invalid execution claim")
    return path, task


def capture(root, runtime, session, output):
    root = sessions.project_root(root)
    output = pending._external(root, output)
    with store.barrier(root, exclusive=True), pending._old_locks(root), sessions.reading():
        path, task = _task(root, runtime, session)
        context = pending._context(root)
        expected = runtime_binding(root, task)
        if any(context["binding"].get(k) != expected.get(k) for k in RUNTIME_KEYS):
            raise ValueError("original runtime binding already stale")
        for relative, checksum in task["execution"]["files"].items():
            if store.sha(store.raw(store.read(sessions.within(root, relative)))) != checksum:
                raise ValueError("prepared artifact changed")
        artifacts = sessions.artifact_inputs(root, "session-" + task["request_id"])
        snapshot = {"kind": KIND, "schema_version": 1, "runtime": runtime, "session": session,
                    "path": path.relative_to(root).as_posix(), "task": store.read(path),
                    "context": context, "git": git_identity(root), "artifacts": artifacts,
                    "files": pending.protected_files(root), "install": _install_snapshot(root)}
        if (context != pending._context(root) or snapshot["git"] != git_identity(root)
                or snapshot["files"] != pending.protected_files(root)):
            raise ValueError("state changed during capture")
        return {"sha256": store.create(output, snapshot), "request_id": task["request_id"]}


def runtime_binding(root, task):
    """Journal authorizes runtime context only, never a new product review base."""
    transaction = task.get("prepared_update")
    if not transaction:
        return task["binding"]
    directory = pending._transaction(Path(root), transaction)
    journal = store.document(directory / "journal.json", atomic=True)
    if journal.get("phase") != "committed" or journal.get("kind") != "prepared-session-update":
        raise ValueError("prepared update is not committed")
    plan = pending._checked(directory / "plan.json", journal["plan_sha256"])
    original = json.loads(store.raw(plan["task"]["after"]))
    immutable = ("schema_version", "request_id", "session_id", "runtime", "turn_id", "prompt", "binding")
    if (plan["id"] != transaction or plan["root"] != str(Path(root))
            or any(task.get(k) != original.get(k) for k in immutable)
            or task.get("execution", {}).get("mode") != "current-session"):
        raise ValueError("prepared update identity or original review base mismatch")
    _plan_snapshot(directory, plan)
    return plan["context"]["binding"]


def _snapshot(root, path, checksum):
    saved = pending._checked(path, checksum)
    if saved.get("kind") != KIND or saved.get("schema_version") != 1:
        raise ValueError("unsupported prepared snapshot")
    if saved["context"]["binding"]["root"] != str(root):
        raise ValueError("snapshot belongs to another project")
    return saved


def _plan_snapshot(directory, plan):
    version = plan.get("schema_version", 1)
    if version == 1 and "snapshot_ref" not in plan:
        return plan["snapshot"]
    if (version != PREPARED_RECORD_VERSION or plan.get("snapshot_ref") != "snapshot.json"
            or "snapshot" in plan or plan["id"] != directory.name
            or plan["id"] != store.sha(store.encoded([plan["snapshot_sha256"], plan["source_revision"]]))):
        raise ValueError("invalid prepared snapshot reference")
    return _snapshot(Path(plan["root"]), directory / "snapshot.json", plan["snapshot_sha256"])


def _prepare_install(directory, intent, snapshot_path):
    # Check the two bounds before creating a transaction. Preserve the exact captured bytes.
    intent_bytes = store.encoded(intent)
    if len(intent_bytes) > store.LIMIT:
        raise ValueError("migration evidence exceeds 128 MiB")
    captured = store.raw(store.read(snapshot_path, atomic=True))
    if store.sha(captured) != intent["snapshot_sha256"]:
        raise ValueError("prepared snapshot changed before installation")
    journal = {"kind": intent["kind"], "id": intent["id"], "phase": "preparing"}
    store.create(directory / "journal.json", journal)
    store.create_bytes(directory / "snapshot.json", captured)
    journal["intent_sha256"] = store.create_bytes(directory / "intent.json", intent_bytes)
    del captured, intent_bytes
    _plan_snapshot(directory, pending._checked(directory / "intent.json", journal["intent_sha256"]))
    journal["phase"] = "installing"
    store.update(directory / "journal.json", journal)
    return journal


def _unchanged(root, saved, *, expected_git=None):
    if (saved["context"] != pending._context(root) or (expected_git or saved["git"]) != git_identity(root)
            or saved["files"] != pending.protected_files(root)
            or saved["install"] != _install_snapshot(root)):
        raise ValueError("project, prepared state or installation changed after capture")
    path, task = _task(root, saved["runtime"], saved["session"])
    if store.read(path) != saved["task"]:
        raise ValueError("prepared task changed after capture")
    return path, task


def _source(source, revision):
    source = Path(source).resolve()
    if (sessions.git(source, "rev-parse", "--show-toplevel") != str(source)
            or sessions.git(source, "rev-parse", "HEAD") != revision
            or sessions.git(source, "status", "--porcelain", "--untracked-files=all")):
        raise ValueError("stock source must be a clean checkout of the exact reviewed revision")
    if (not (source / "installer/ai_ops.py").is_file()
            or (source / "installer/ai_ops.py").is_symlink()
            or any(line.startswith("120000 ") for line in sessions.git(source, "ls-files", "--stage").splitlines())):
        raise ValueError("stock installer entry point absent")
    return source


def _environment(source, executable=None):
    env = dict({k: v for k, v in os.environ.items() if not k.startswith("PYTHON")},
               PYTHONPATH=str(source), PYTHONDONTWRITEBYTECODE="1",
               PYTHONNOUSERSITE="1", PYTHONUTF8="1", GIT_OPTIONAL_LOCKS="0")
    # Stock supports global prompt delivery when set; this operation is project-only.
    env.pop("CODEX_HOME", None)
    if executable:
        env.update(AI_OPS_PYTHON=str(executable), VIRTUAL_ENV=str(Path(executable).parent.parent),
                   PYTHONPYCACHEPREFIX=str(Path(executable).parent.parent / "private-bytecode"))
    return env


@contextlib.contextmanager
def _python():
    """Private interpreter/dependency copy, without parent editable/.pth/site packages."""
    with tempfile.TemporaryDirectory(prefix="ai-ops-prepared-python-") as temporary:
        directory = Path(temporary).resolve()
        venv.EnvBuilder(with_pip=False, system_site_packages=False).create(directory)
        site = directory / "lib" / ("python" + str(sys.version_info.major) + "." + str(sys.version_info.minor)) / "site-packages"
        dependency = Path(yaml.__file__).resolve().parent
        shutil.copytree(dependency, site / "yaml", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        yield directory / "bin/python"


PROBE = """
import importlib.util, json, hashlib, shlex, sys, tempfile, shutil
from pathlib import Path
entry = Path(sys.argv[1]) / 'installer/ai_ops.py'
spec = importlib.util.spec_from_file_location('prepared_stock_installer', entry)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
core = module._core()
from ai_ops_kit.lifecycle import session_prepared_update
if session_prepared_update.PREPARED_UPDATE_PROTOCOL != 1 or getattr(session_prepared_update, 'PREPARED_RECORD_VERSION', None) != 2:
 raise ValueError('source does not support the prepared continuation protocol')
from ai_ops_kit.engine import run_plan
for name, loaded in tuple(sys.modules.items()):
 if name == 'ai_ops_kit' or name.startswith('ai_ops_kit.'):
  origin = Path(loaded.__file__).resolve()
  if not origin.is_relative_to(Path(sys.argv[1]).resolve() / 'ai_ops_kit'):
   raise ValueError('source import origin mismatch: ' + name)
task = json.loads(Path(sys.argv[2]).read_text(encoding='utf-8'))
plan = run_plan.build_plan(dict(task['execution']['signals'], task_text=task['prompt']),
                          workitem_id='session-' + task['request_id'])
driver = module._plan_merge_setup()
hook_changes = []
with tempfile.TemporaryDirectory(prefix='ai-ops-hook-preview-') as preview:
 target = Path(preview).resolve()
 names = ('.ai-ops.yaml', 'AGENTS.md', 'CLAUDE.md', '.codex/hooks.json', '.claude/settings.json')
 before = {}
 for name in names:
  path = Path.cwd() / name
  before[name] = path.read_bytes() if path.is_file() else None
  if before[name] is not None:
   (target / name).parent.mkdir(parents=True, exist_ok=True)
   shutil.copy2(path, target / name)
 admission = core.ensure_team_session(target)
 if any(action.get('action') == 'blocked' for action in admission['actions']):
  raise ValueError('source cannot retain the trusted session definitions')
 # Prepared update preserves optional lint definitions; lifecycle compatibility is still mandatory.
 module._lint_hook_setup().ensure_lint_hook(target, preserve=True)
 module._lint_hook_setup().ensure_lint_hook(target, runtime='codex', preserve=True)
 for name in ('.codex/hooks.json', '.claude/settings.json'):
  path = target / name
  after = path.read_bytes() if path.is_file() else None
  if after != before[name]:
   hook_changes.append(name)
paths = core._footprint_paths() + [Path.cwd() / '.ai/runtime/last-update-report.json',
                                 Path.cwd() / '.ai/runtime/backups']
print(json.dumps({'paths': [str(p.relative_to(Path.cwd())) for p in paths],
 'version': core.pkg_version(),
 'hook_changes': hook_changes,
 'ledger_roots': module._uninstall_ops()._roots(core) if getattr(session_prepared_update, 'PREPARED_LEDGER_PROTOCOL', None) == 1 else None,
 'plan': {k: plan[k] for k in ('workitem_id', 'base_workflow', 'gates', 'task_hash')},
 'merge_driver': {'merge.' + driver.DRIVER_NAME + '.name': 'AI Ops: структурное слияние planning/plan.yaml',
                  'merge.' + driver.DRIVER_NAME + '.driver': 'python3 ' + shlex.quote(driver.DELIVERED) + ' %O %A %B'},
 'managed': {rel: hashlib.sha256(core.managed_content(rel, p.read_bytes())).hexdigest()
             for p, rel in core.managed_set()}}))
"""


def _check_driver(root, directory, settings):
    # Git serializes a setting on write even if its parsed value is identical.
    original = store.raw(store.read(_git_path(root, "--git-common-dir") / "config"))
    preview = directory / "config.preview"
    preview.write_bytes(original)
    for key, value in settings.items():
        check = subprocess.run(["git", "-C", str(root), "config", "--local", "--null", "--get-all", key],
                               capture_output=True, timeout=10)
        if check.returncode or check.stdout != os.fsencode(value) + b"\0":
            raise ValueError("shared merge-driver differs; separate owner disposition required before update")
        write = subprocess.run(["git", "config", "--file", str(preview), key, value],
                               capture_output=True, timeout=10)
        if write.returncode:
            raise ValueError("could not rehearse the shared Git config write")
    if preview.read_bytes() != original:
        raise ValueError("stock merge-driver registration would rewrite shared Git config")


def _probe(root, source, directory, timeout, task, executable):
    payload = directory / "task.json"
    store.create(payload, task)
    result = sessions.run_process([str(executable), "-P", "-c", PROBE, str(source), str(payload)], root,
                                  directory, timeout=timeout, env=_environment(source, executable))
    if result.returncode:
        raise ValueError("stock footprint probe failed")
    # run_process returns bounded tails; the complete private stdout contains the manifest.
    description = store.document(directory / "process.stdout.log")
    if description["hook_changes"]:
        raise ValueError("new hook definitions/settings require separate approval before update")
    _check_footprint(description['paths'])
    _check_driver(root, directory, description["merge_driver"])
    before_version = runtime_binding(root, task)["version"]
    versions = (before_version, description["version"])
    if (not all(isinstance(v, str) and re.fullmatch(r"\d+\.\d+\.\d+", v) for v in versions)
            or before_version.split(".")[0] != description["version"].split(".")[0]):
        raise ValueError("same-major stock update only")
    actual = yaml.safe_load(store.raw(store.read(root / "features" / ("session-" + task["request_id"]) / "run-plan.yaml")))
    if any(actual.get(k) != v for k, v in description["plan"].items()):
        raise ValueError("new source changes the prepared RunPlan contract; update refused")
    return description


def _preserved(root, saved, description, *, expected_git=None):
    context = pending._context(root)
    if ((expected_git or saved["git"]) != git_identity(root) or saved["files"] != pending.protected_files(root)
            or any(context["binding"][k] != saved["context"]["binding"][k] for k in ("root", "head", "branch"))):
        raise ValueError("Git, session, claim or task artifacts changed during stock update")
    configs = [copy.deepcopy(c["config"]) for c in (saved["context"], context)]
    for cfg in configs:
        cfg["parent"].pop("installed_version")
    if configs[0] != configs[1]:
        raise ValueError("owner configuration changed during stock update")
    if context["binding"]["version"] != description["version"]:
        raise ValueError("installed version differs from pinned stock")
    for name in (".codex/hooks.json", ".codex/config.toml", ".claude/settings.json"):
        actual = store.read(root / name) if (root / name).exists() else None
        if actual != saved["install"].get(name):
            raise ValueError("hook/trust/settings change needs a separate approved operation")
    allowed = tuple(description["paths"])
    outside = lambda files: {k: v for k, v in files.items()
                            if not any(k == p or k.startswith(p + "/") for p in allowed)}
    if outside(saved["context"]["product"]) != outside(context["product"]):
        raise ValueError("owner files outside stock footprint changed")
    manifest = store.document(root / ".ai/managed/.checksums.json")
    if manifest.get("files") != description["managed"]:
        raise ValueError("installed managed files do not match the exact stock source")
    report = store.document(root / ".ai/runtime/last-update-report.json")
    if (report.get("status") != "ok" or not report.get("smoke_tests")
            or any(t.get("status") != "pass" for t in report["smoke_tests"])):
        raise ValueError("stock update did not confirm smoke checks")
    return context


def _updated_task(task, transaction):
    new = copy.deepcopy(task)
    if new.get("verification"):
        new.setdefault("verification_history", []).append(new.pop("verification"))
    new["prepared_update"] = transaction
    new["next_step"] = "Продолжи ту же подготовленную задачу; прежние проверки и reviews требуют нового подтверждения."
    return new


def _rollback_footprint(description, before, after):
    """Не дублировать неизменные backup-архивы; полный intent остаётся источником."""
    backup = '.ai/runtime/backups'
    inside = lambda name: name == backup or name.startswith(backup + '/')
    if any(backup.startswith(path + '/') for path in description['paths']):
        # Более широкий prefix снова захватит пропущенные файлы при rollback.
        # Не менять его смысл и не ослаблять исходную проверку.
        return description, before, after
    changed = {name for name in set(before) | set(after)
               if inside(name) and before.get(name) != after.get(name)}
    narrowed = copy.deepcopy(description)
    narrowed['paths'] = [p for p in description['paths'] if not inside(p)] + sorted(changed)
    keep = lambda name: not inside(name) or name in changed
    return narrowed, {k:v for k,v in before.items() if keep(k)}, {k:v for k,v in after.items() if keep(k)}


def apply(root, snapshot_path, snapshot_sha, source, revision, *, timeout=180):
    """One stock installer execution inside the exclusive disposition barrier."""
    root = sessions.project_root(root)
    timeout = sessions._process_timeout(timeout)
    source = _source(source, revision)
    if source.is_relative_to(root) or root.is_relative_to(source):
        raise ValueError("stock source and target must be disjoint checkouts")
    saved = _snapshot(root, snapshot_path, snapshot_sha)
    transaction = store.sha(store.encoded([snapshot_sha, revision]))
    directory = pending._transaction(root, transaction)
    with store.barrier(root, exclusive=True), pending._old_locks(root), _python() as executable:
        path, task = _unchanged(root, saved)
        if directory.exists():
            raise ValueError("prepared update already started; inspect the durable outcome, never repeat")
        with tempfile.TemporaryDirectory(prefix="ai-ops-prepared-probe-") as temporary:
            description = _probe(root, source, Path(temporary).resolve(), timeout, task, executable)
        _source(source, revision)
        _unchanged(root, saved)
        old_ledger = _ledger(saved["git"])
        before_dirs, after_dirs = {}, {}
        install = store.inventory(root, description["paths"], directories=before_dirs if old_ledger else None)
        if old_ledger:
            record = json.loads(store.raw(old_ledger))
            if (old_ledger["mode"] != 0o600 or record.get("roots") != description.get("ledger_roots")
                    or not record.get("roots") or record.get("root") != str(root)
                    or record.get("state") != "ready" or record.get("schema_version") != 1
                    or type(record.get("uncertain")) is not bool or not isinstance(record.get("entries"), dict)
                    or record.get("update_stamp") != _report_stamp(root)):
                raise ValueError("original uninstall ledger cannot be verified against the pinned stock source")
        intent = {"kind": "prepared-session-update", "id": transaction, "root": str(root),
                  "source_revision": revision, "snapshot_sha256": snapshot_sha,
                  "schema_version": PREPARED_RECORD_VERSION, "snapshot_ref": "snapshot.json",
                  "description": description, "install_before": install}
        journal = _prepare_install(directory, intent, snapshot_path)
        try:
            result = sessions.run_process([str(executable), "-P", str(source / "installer/ai_ops.py"),
                "update", "--in-place", "--preserve-lint-hooks"], root, directory, timeout=timeout, env=_environment(source, executable))
            if result.returncode:
                raise ValueError("stock installer failed; inspect before any rollback or retry")
            _source(source, revision)
            after = store.inventory(root, description["paths"], directories=after_dirs if old_ledger else None)
            created_dirs = {k: after_dirs[k] for k in after_dirs.keys() - before_dirs.keys()
                            if any(k == r or k.startswith(r + "/") for r in description["ledger_roots"])}
            directory_rows = {k: {"kind": "directory", "mode": v["mode"]} for k, v in created_dirs.items()}
            new_ledger = _entry(Path(saved["git"]["gitdir"]) / LEDGER)
            _ledger_transition(root, old_ledger, new_ledger, install, after | directory_rows)
            expected_git = _with_ledger(saved["git"], new_ledger) if old_ledger else saved["git"]
            context = _preserved(root, saved, description, expected_git=expected_git)
            task_after = {"data": base64.b64encode(store.encoded(_updated_task(task, transaction))).decode(),
                          "mode": saved["task"]["mode"]}
            rollback_description, rollback_before, rollback_after = _rollback_footprint(description, install, after)
            plan = {**intent, "description": rollback_description, "install_before": rollback_before,
                    "context": context, "install_after": rollback_after,
                    "task": {"path": str(path.relative_to(root)), "before": saved["task"], "after": task_after}}
            if old_ledger:
                plan["uninstall_ledger_after"] = new_ledger
                plan["created_ledger_dirs"] = created_dirs
            plan_sha = store.create(directory / "plan.json", plan)
            journal.update(phase="applying", plan_sha256=plan_sha)
            store.update(directory / "journal.json", journal)
            _preserved(root, saved, description, expected_git=expected_git)
            _plan_snapshot(directory, plan)
            if new_ledger and json.loads(store.raw(new_ledger))["update_stamp"] != _report_stamp(root):
                raise ValueError("uninstall ledger report binding changed before task CAS")
            store.replace(path, task_after, saved["task"], staging=directory / "staging")
            journal["phase"] = "committed"
            store.update(directory / "journal.json", journal)
            return {"id": transaction, "phase": "committed", "plan_sha256": plan_sha,
                    "source_revision": revision, "accepted": False, "models": 0}
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired, KeyboardInterrupt):
            # Durable installing/applying blocks all normal continuations. Unknown writes
            # are not automatically replayed or declared rolled back.
            raise


def _entry(path):
    try:
        return store.read(path)
    except FileNotFoundError:
        return None


def _stage_name(path):
    return "restore-" + store.sha(os.fsencode(path))


def _discard_restore_stage(path, staging):
    """Recover only the transaction's private staging name under the exclusive barrier."""
    slot = staging / _stage_name(path)
    try:
        with store.parent(slot) as (stage, name):
            info = os.stat(name, dir_fd=stage, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink not in (1, 2):
                raise ValueError("unexpected rollback staging entry")
            if info.st_nlink == 2:
                with store.parent(path) as (dest, target):
                    twin = os.stat(target, dir_fd=dest, follow_symlinks=False)
                    if not os.path.samestat(info, twin):
                        raise ValueError("unrelated hard link in rollback staging")
                    os.fsync(dest)
            os.unlink(name, dir_fd=stage)
            os.fsync(stage)
    except FileNotFoundError:
        if slot.exists() or slot.is_symlink():
            raise ValueError("rollback staging link identity changed") from None


def _recreate(path, before, staging):
    # Durable bytes first. link() publishes create-only even if an owner raced the CAS.
    with store.parent(path, create=True) as (dest, target), store.parent(
            staging / _stage_name(path), create=True) as (stage, name):
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=stage)
        with os.fdopen(fd, "wb") as handle:
            handle.write(store.raw(before))
            handle.flush()
            os.fchmod(handle.fileno(), before["mode"])
            os.fsync(handle.fileno())
        os.link(name, target, src_dir_fd=stage, dst_dir_fd=dest, follow_symlinks=False)
        os.fsync(dest)
        os.unlink(name, dir_fd=stage)
        os.fsync(stage)


def _restore_file(path, before, after, staging):
    if _entry(path) != after:
        raise ValueError("rollback CAS conflict; concurrent bytes preserved")
    if before is not None and after is not None:
        store.replace(path, before, after, staging=staging)
    elif before is None:
        with store.parent(path) as (parent, name):
            if _entry(path) != after:
                raise ValueError("rollback deletion conflict")
            os.unlink(name, dir_fd=parent)
            os.fsync(parent)
    else:
        _recreate(path, before, staging)


def _rollback_state(root, plan, snapshot, expected_git):
    current = pending.protected_files(root)
    task = plan["task"]
    if current.get(task["path"]) not in (task["before"], task["after"]):
        raise ValueError("task/input/verification changed; rollback refused")
    current[task["path"]] = task["before"]
    if current != snapshot["files"] or git_identity(root) != expected_git:
        raise ValueError("claim, artifacts, Git or unrelated session changed; rollback refused")
    installed = store.inventory(root, plan["description"]["paths"])
    before, after = plan["install_before"], plan["install_after"]
    for name in set(before) | set(after) | set(installed):
        if installed.get(name) not in (before.get(name), after.get(name)):
            raise ValueError("installation has concurrent edits; rollback refused")
    # Outside bytes remain protected even while checksums/config are half restored.
    prefixes = tuple(plan["description"]["paths"])
    outside = lambda product: {k: v for k, v in product.items()
                              if not any(k == p or k.startswith(p + "/") for p in prefixes)}
    if outside(pending._product(root)) != outside(snapshot["context"]["product"]):
        raise ValueError("outside product bytes changed; rollback refused")
    return installed


def rollback(root, transaction, plan_sha):
    """Only exact known stock replacements can be undone; unknown installer exit stays blocked."""
    root = sessions.project_root(root)
    directory = pending._transaction(root, transaction)
    with store.barrier(root, exclusive=True, recovery=True), pending._old_locks(root):
        plan = pending._checked(directory / "plan.json", plan_sha)
        journal = store.document(directory / "journal.json", atomic=True)
        if (plan.get("id") != transaction or plan.get("root") != str(root)
                or journal.get("kind") != "prepared-session-update" or journal.get("plan_sha256") != plan_sha):
            raise ValueError("prepared rollback identity mismatch")
        snapshot = _plan_snapshot(directory, plan)
        if journal.get("phase") == "rolling_back":
            for name in plan["install_before"].keys() - plan["install_after"].keys():
                _discard_restore_stage(root / name, directory / "staging")
        identity = snapshot["git"]
        ledger_after = plan.get("uninstall_ledger_after")
        if ledger_after:
            ledger_path = Path(identity["gitdir"]) / LEDGER
            ledger_now = _entry(ledger_path)
            if ledger_now != ledger_after or journal["phase"] == "rolled_back":
                if (journal["phase"] not in ("rolling_back", "rolled_back")
                        or ledger_now != _rebound_ledger(root, _ledger(identity), plan["install_before"].get(REPORT), updated=ledger_after)):
                    raise ValueError("uninstall ledger rollback CAS conflict")
            identity = _with_ledger(identity, ledger_now)
        installed = _rollback_state(root, plan, snapshot, identity)
        created_dirs = plan.get("created_ledger_dirs", {})
        store.rollback_created_directories(root, created_dirs, plan["install_after"], journal["phase"])
        result = {"id": transaction, "phase": "rolled_back", "accepted": False, "models": 0}
        if journal["phase"] == "rolled_back":
            if installed != plan["install_before"]:
                raise ValueError("installation changed after rollback")
            _unchanged(root, snapshot, expected_git=identity)
            return result
        journal["phase"] = "rolling_back"
        store.update(directory / "journal.json", journal)
        task = plan["task"]
        if _entry(root / task["path"]) == task["after"]:
            store.replace(root / task["path"], task["before"], task["after"], staging=directory / "staging")
        for name in sorted(set(plan["install_before"]) | set(plan["install_after"])):
            before, current = plan["install_before"].get(name), installed.get(name)
            if current != before:
                _restore_file(root / name, before, current, directory / "staging")
        store.rollback_created_directories(root, created_dirs, plan["install_after"], "rolling_back", remove=True)
        if store.inventory(root, plan["description"]["paths"]) != plan["install_before"]:
            raise ValueError("prepared rollback incomplete")
        if ledger_after:
            rebound = _rebound_ledger(root, _ledger(snapshot["git"]), plan["install_before"].get(REPORT), updated=ledger_after)
            if ledger_now != rebound:
                store.replace(ledger_path, rebound, ledger_now)
            identity = _with_ledger(snapshot["git"], rebound)
        _unchanged(root, snapshot, expected_git=identity)
        if ledger_after and json.loads(store.raw(rebound))["update_stamp"] != _report_stamp(root):
            raise ValueError("restored uninstall ledger is no longer bound to the update report")
        journal["phase"] = "rolled_back"
        store.update(directory / "journal.json", journal)
        return result
