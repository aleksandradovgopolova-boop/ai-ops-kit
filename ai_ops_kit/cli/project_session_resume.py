"""Внутренняя read-only проверка resume с конечным ожиданием, без provider/модели."""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
import subprocess
import sys
import tempfile

import yaml

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.lifecycle import session_prepared_update
from ai_ops_kit.shared import review_verdict

TIMEOUT = 30
SNAPSHOT_LIMIT = 4 * 1024 * 1024


@sessions.read_phase
def pending_context(root, runtime, session, task):
    # Сбой между созданием claim и записью running оставляет прежний pending.
    claim = sessions.session_dir(root, runtime, session) / (task["request_id"] + ".execution-claim")
    try:
        info = claim.lstat()
    except FileNotFoundError:
        info = None
    if info is not None:
        return "Попытка исполнения уже закреплена. Проверь её исход, не повторяй запуск. "
    if task.get("intake"):
        return (task.get("next_step") or "") + " "
    preparation = task.get("preparation") or {}
    provider = task.get("provider_preparation") or {}
    context = ""
    if preparation:
        context += f"Спецификация: {preparation['spec']}. "
    if provider.get("ready") is False and not (preparation and preparation.get("ready") is False):
        context += "Готовность native provider ещё не подтверждена; signals сохранены. "
        context += (task.get("blocker") or "") + " "
    elif preparation:
        mode = " --autonomous" if preparation.get("mode") == "autonomous" else ""
        context += f"Сигналы сохранены: project_session run{mode} можно продолжить без --signals. "
    if task.get("next_step"):
        context += task["next_step"] + " "
    return context


def record_prepared(root, task):
    """Восстановить факт подготовки из строго сверенных controller-артефактов, не ready."""
    from ai_ops_kit.engine import run_plan
    fid = "session-" + task["request_id"]
    signals = task["execution"].get("signals") or (task.get("preparation") or {}).get("signals")
    if not signals:
        raise ValueError("сигналы передачи не сохранены; автоматический повтор запрещён")
    plan = yaml.safe_load(sessions.within(root, f"features/{fid}/run-plan.yaml").read_text(encoding="utf-8"))
    item = yaml.safe_load(sessions.within(root, f"features/{fid}/workitem.yaml").read_text(encoding="utf-8"))
    report = json.loads(sessions.within(root, f"features/{fid}/run-report.json").read_text(encoding="utf-8"))
    expected = run_plan.build_plan(dict(signals, task_text=task["prompt"]), workitem_id=fid)
    if (any(plan.get(k) != expected.get(k) for k in ("workitem_id", "base_workflow", "gates", "task_hash"))
            or item.get("id") != fid or item.get("task") != task["prompt"]
            or item.get("workflow") != plan["base_workflow"]
            or report.get("kind") != "run-report" or report.get("execution") != "planned"
            or report.get("status") != "planned" or report.get("workitem_id") != fid
            or report.get("runtime") != task["runtime"] or report.get("gates") != plan["gates"]
            or ("input_signals" in report and json.dumps(report["input_signals"], sort_keys=True) != json.dumps(dict(signals, task_text=task["prompt"]), sort_keys=True))
            or report.get("lifecycle_errors")):
        raise ValueError("артефакты controller не подтверждают подготовку текущей постановки")
    task["execution"].update(signals=signals, prepared=True, files={
        f"features/{fid}/{name}": sessions.digest(sessions.within(root, f"features/{fid}/{name}").read_bytes())
        for name in ("workitem.yaml", "run-plan.yaml", "run-report.json")})


def _linked(info):
    """Symlink или Windows reparse point (junction, mount point): переход запрещён."""
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def research_file_sizes_windows(root, proposal, allowed):
    """Windows не даёт O_DIRECTORY/dir_fd: каждый компонент внутри проекта проверяем через lstat."""
    directory = Path(root)
    for part in Path(proposal).parent.parts:
        directory = directory / part
        info = os.lstat(directory)
        if _linked(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"каталог задачи {directory} не является обычным каталогом")
    sizes = {}
    for relative in allowed:
        try:
            info = os.lstat(directory / Path(relative).name)
        except FileNotFoundError:
            continue
        if stat.S_ISREG(info.st_mode) and not _linked(info):
            sizes[relative] = info.st_size
    return sizes


def _model_producer(action):
    """Декларация native publisher-а — не подтверждение внешней системной квитанции."""
    from ai_ops_kit.shared import ai_route
    runtime = action["scope"].get("writer_session", "").partition(":")[0]
    declared, diagnostic = {}, {}
    try:
        runtimes = ai_route.load("runtimes.yaml")
        entry = runtimes["runtimes"].get(runtime, {})
        declared = entry.get("capabilities", {}).get("observed_model_review_producer", {})
    except (OSError, UnicodeError, KeyError, TypeError, AttributeError, RecursionError, yaml.YAMLError) as exc:
        diagnostic = {"diagnostic_error": type(exc).__name__}
    unsupported = isinstance(declared, dict) and declared.get("status") == "unsupported" and declared.get("value") is False
    return {"status": "unsupported" if unsupported else "unknown", "transport": "existing-host-receipt-only",
            "registry": "registry/runtimes.yaml", "runtime": runtime,
            "capability": "observed_model_review_producer", "native_dispatch": False, **diagnostic}


def _progress_checkpoint(action):
    resume = action.get("resume") or {}
    runtime, _, session = action["scope"].get("writer_session", "").partition(":")
    argv = resume.get("argv")
    expected = [sys.executable, "-m", "ai_ops_kit.cli.project_session", "finalize", "--runtime", runtime, "--session", session]
    if argv != expected or not isinstance(resume.get("pythonpath"), str) or not resume["pythonpath"]:
        return {}
    return {"progress_checkpoint": {"argv": [*argv[:3], "checkpoint", *argv[4:], "--stage", "progress"],
            "pythonpath": resume["pythonpath"], "accepted": False, "ready": False}}


def development_continuation():
    """Ожидание внешнего review не запрещает работу и не подтверждает приёмку."""
    return {"status": "continue", "accepted": False, "ready": False,
            "acceptance_status": "pending", "authorization": "existing",
            "next_action": "continue_product_work", "retry_without_new_evidence": False,
            "instructions": ("Продолжай разрешённую разработку штатными инструментами текущей среды: "
                "правки, применимые тесты и подготовку PR. Недоступная интеграция Кита не является "
                "условием этой работы; не ставь проект на паузу и не требуй от владельца чинить Кит. "
                "Сохрани незавершённую проверку отдельно; не повторяй finalize или review без новых "
                "свидетельств. Действующие права, занятые области, approvals и проверки продукта "
                "сохраняются. Не объявляй обязательную проверку пройденной или результат принятым.")}


def specialist_route(root, action, rejected=None):
    """Показать текущие внешние входы после проверки сохранённой передачи."""
    jobs, blockers = [], []
    producer = _model_producer(action) if action["model_jobs"] else None
    for job in action["model_jobs"]:
        scope = dict(action["scope"], review_root=str(root.resolve()), request_sha256=job["request_sha256"])
        try:
            review_verdict.load_model_receipt(scope)
            receipt = "available"
        except FileNotFoundError:
            receipt = "missing"
        except (OSError, ValueError):
            receipt = "unusable"
        verdict_present = sessions.within(root, job["verdict"]).is_file()
        status = "inspect_evidence" if receipt == "available" and verdict_present else "awaiting_external_evidence"
        prior = (rejected or {}).get(job["gate"]) or {}
        if status == "inspect_evidence":
            human = next(j for j in action["human_jobs"] if j["gate"] == job["gate"])
            current = pending_identity(root, sessions.within(root, human["verdict"]), None, scope, True)
            if current is not None and (not current.get("model") or current.get("model") == prior.get("model")):
                status = "awaiting_corrected_evidence"
        jobs.append(dict(job, owner="trusted-host-operator", status=status,
                         receipt_status=receipt, verdict_present=verdict_present, producer=producer))
        if receipt == "missing":
            blockers.append({"gate": job["gate"], "code": "native_model_receipt_producer_" + producer["status"],
                "owner": "kit-host-integration", "status": "integration_required",
                "blocks_development": False, "blocks_acceptance": True,
                "message": "Нужен квалифицированный внешний producer хоста либо независимое человеческое review. "
                           "Кит только читает существующую квитанцию; новый model-call её не создаёт.",
                "next_actions": ["qualify_host_receipt_producer", "provide_qualified_human_review"]})
    next_action = ("dispatch_review_jobs" if action["jobs"] else "inspect_specialist_evidence"
                   if any(j["status"] == "inspect_evidence" for j in jobs) else "continue_product_work")
    return dict(action, model_jobs=jobs, next_action=next_action, integration_blockers=blockers,
                **({"development": development_continuation()} if jobs else {}),
                **(_progress_checkpoint(action) if blockers else {}))


def _candidate(root, path, checksum, specialist):
    """False — нужных байтов нет; None — безопасный ограниченный снимок невозможен."""
    if checksum is None:
        return False
    try:
        if path.resolve() != path or not path.is_relative_to(root):
            return None
        if not stat.S_ISREG(path.lstat().st_mode):
            return False
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            if info.st_size > 262144:
                return False if specialist else None
            raw = stream.read(262145)
            if len(raw) != info.st_size or os.fstat(stream.fileno()).st_ctime_ns != info.st_ctime_ns:
                return None
    except FileNotFoundError:
        return False
    if sessions.digest(raw) != checksum:
        return False
    primary = [checksum, info.st_dev, info.st_ino, info.st_ctime_ns]
    if not specialist:
        return primary
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return primary
    proofs = value.get("attack_evidence") if isinstance(value, dict) else None
    if not isinstance(proofs, list):
        return primary
    if len(proofs) > 64:
        return None
    stamps = []
    for item in proofs:
        relative = item.get("path") if isinstance(item, dict) else None
        if not isinstance(relative, str):
            continue
        file = root / relative
        if Path(relative).is_absolute() or file.resolve() != file or not file.is_relative_to(root):
            return None
        try:
            info = file.lstat()
            stamps.append([info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_ctime_ns, info.st_mtime_ns])
        except FileNotFoundError:
            stamps.append(None)
    return [primary, stamps]


def pending_identity(root, verdict, digest, model_scope, inherited):
    """Снимок только для повторного ожидания. Ни один его исход не принимает gate."""
    try:
        human = _candidate(root, verdict, digest, model_scope is not None)
        if human is None:
            return None
        key = {"supplied": human} if human else {}
        if model_scope is None or (digest is not None and not inherited):
            return key
        try:
            host, host_hash = review_verdict.load_model_receipt(model_scope)
        except (OSError, ValueError):
            return key
        machine = _candidate(root, verdict.with_name("ai_red_team.model.reviewer.json"), host["verdict_sha256"], True)
        if machine is None:
            return None
        if machine:
            key["model"] = [host_hash, machine]
        return key
    except (OSError, ValueError, RuntimeError):
        return None


def waiting_unchanged(root, action, report, digests, inherited):
    previous = report.get("pending_review_inputs", {})
    for job in action["jobs"] + action["human_jobs"]:
        gid = job["gate"]
        scope = dict(action["scope"], review_root=str(root.resolve()), request_sha256=job["request_sha256"])
        key = pending_identity(root, sessions.within(root, job["verdict"]), digests.get(gid),
                               scope if gid == "ai_red_team" else None, inherited)
        if key is None or key != previous.get(gid, {}):
            return False
    return True


def unstarted_retry(root, payload, task, *, replay):
    """Связать только доказанный повтор с исходной незапущенной постановкой."""
    runtime, session = task["runtime"], task["session_id"]
    if (runtime != "codex" or task["status"] != "pending" or not task.get("turn_id") or not payload.get("turn_id")
            or task["prompt"] != payload["prompt"]
            or any(k in task for k in ("execution", "intake", "preparation", "provider_preparation", "state_migration", "verification"))):
        return False
    if not replay:  # replay уже сверил точные байты immutable input receipt
        rejected = rejected_turn(root, payload)
        expected = task.get("input_latest") or task["request_id"]
        if not rejected or sessions.digest(json.dumps([runtime, session, rejected]))[:32] != expected:
            return False
    sessions.pending(root, runtime, session)
    fid = "session-" + task["request_id"]
    for prefix in sessions.ARTIFACT_ROOTS:
        path = sessions.within(root, f"{prefix}/{fid}")
        if path.exists() or path.is_symlink():
            raise ValueError("обнаружены артефакты прежней попытки; повтор не подтверждён")
    sessions.artifact_inputs(root, fid)
    return True


def rejected_turn(root, payload):
    """Предыдущий turn_id только для отказа до ответа/инструментов в этой сессии."""
    session, turn, raw = (payload.get(k) for k in ("session_id", "turn_id", "transcript_path"))
    if not all(isinstance(s, str) and s for s in (session, turn, raw)):
        return None
    directory = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "sessions"
    path = Path(raw)
    try:
        rel = path.relative_to(directory)
        if (not path.is_absolute() or directory.is_relative_to(root) or len(rel.parts) != 4
                or not re.fullmatch(r"\d{4}/\d{2}/\d{2}/rollout-[\dT-]+-" + re.escape(session) + r"\.jsonl", rel.as_posix())
                or path.resolve(strict=True) != path):
            return None
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return None
            limit = 2 * 1024 * 1024
            header = json.loads(stream.readline(limit))
            if header["type"] != "session_meta" or header["payload"]["id"] != session or header["payload"]["cwd"] != str(root):
                return None
            if info.st_size - stream.tell() > limit:
                stream.seek(-limit, os.SEEK_END)
                stream.readline(limit)  # only complete records from the tail
            data = stream.read(limit + 1)
        if len(data) > limit or not data.endswith(b"\n"):
            return None
        return _rejected_before_turn(data, turn)
    except (OSError, RuntimeError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
        return None


def _rejected_before_turn(data, turn):
    previous = rejected = None
    current = False
    for line in data.splitlines():
        record = json.loads(line)
        kind, body = record["type"], record["payload"]
        event = body.get("type")
        if kind == "event_msg" and event == "task_started":
            if current:
                return None
            current = body["turn_id"] == turn
            if current and not rejected:
                return None
            if not current:
                previous, rejected = body["turn_id"], None
        elif kind == "event_msg" and event == "task_complete" and previous and body["turn_id"] == previous:
            error = json.loads((body.get("error") or {}).get("message") or "{}")
            if (body["last_agent_message"] is None and error.get("status") == 400
                    and (error.get("error") or {}).get("code") == "model_not_found"):
                rejected = previous
            previous = None
        elif kind in ("world_state", "turn_context") or (kind == "event_msg" and event == "user_message"):
            continue
        elif kind == "response_item" and event == "message" and body.get("role") in ("user", "developer"):
            continue
        else:
            previous = rejected = None
    return rejected if current else None


def _diagnostic(directory):
    path = directory / "process.stderr.log"
    try:
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 4096))
            return stream.read().decode("utf-8", errors="replace").strip()
    except OSError as exc:
        return "диагностика worker недоступна: " + type(exc).__name__


def validate(root, task, *, timeout=None):
    """Не менять state/claim: вернуть управление только по квитанции точного snapshot."""
    timeout = sessions._process_timeout(TIMEOUT if timeout is None else timeout)
    raw = json.dumps({"root": str(root), "task": task}, ensure_ascii=False).encode()
    if len(raw) > SNAPSHOT_LIMIT:
        raise ValueError("resume snapshot превышает 4 MiB; проверка не запущена")
    with tempfile.TemporaryDirectory(prefix="ai-ops-resume-") as temporary:
        directory = Path(temporary)
        payload = directory / "snapshot.json"
        payload.write_bytes(raw)
        kit = str(Path(sessions.__file__).resolve().parents[2])
        # Python >=3.12: -P убирает cwd из sys.path; только точный корень Kit
        # в PYTHONPATH. Продуктовые ai_ops_kit/yaml/sitecustomize не исполняются.
        env = dict(os.environ, PYTHONPATH=kit)
        command = [sys.executable, "-P", "-m", "ai_ops_kit.cli.project_session_resume", str(payload)]
        try:
            result = sessions.run_process(command, root, directory, timeout=timeout, env=env,
                progress=lambda text: print(text, file=sys.stderr, flush=True))
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"проверка resume превысила {timeout:g} с; " + _diagnostic(directory)) from exc
        except KeyboardInterrupt:
            print("AI Ops: resume отменён; " + _diagnostic(directory), file=sys.stderr, flush=True)
            raise
        except OSError as exc:
            raise ValueError("resume worker прерван; " + _diagnostic(directory)) from exc
        if result.returncode:
            raise ValueError("resume worker не подтвердил проверку: " + _diagnostic(directory))
        try:
            with (directory / "response.json").open("rb") as stream:
                response_raw = stream.read(SNAPSHOT_LIMIT + 1)
        except OSError as exc:
            raise ValueError("нет подтверждённого ответа resume worker") from exc
        if len(response_raw) > SNAPSHOT_LIMIT:
            raise ValueError("ответ resume worker превышает 4 MiB")
        expected = {"request_id": task["request_id"], "snapshot_sha256": sessions.digest(raw),
                    "response_sha256": sessions.digest(response_raw)}
        if json.loads(result.stdout) != expected:
            raise ValueError("квитанция resume не соответствует snapshot задачи")
        response = json.loads(response_raw)
        if (not isinstance(response, dict) or set(response) - set(task) - {"host_actions"}
                or not set(task) <= set(response)
                or json.dumps({k: response[k] for k in task}, sort_keys=True) != json.dumps(task, sort_keys=True)):
            raise ValueError("ответ resume изменил исходную задачу")
        return response


def check(root, task, *, before_read=None):
    """Прежний inline validator: callbacks hooks не должны порождать 30s worker."""
    current = sessions.binding(root, "session-" + task["request_id"], before_read=before_read)
    expected = session_prepared_update.runtime_binding(root, task)
    if any(current.get(key) != expected.get(key) for key in
           ("root", "branch", "version", "managed_sha256", "config_sha256")):
        raise ValueError("контекст проектной сессии изменился; проверь сохранённую работу")
    execution = task["execution"]
    signals, command = execution.get("signals"), execution.get("command")
    try:
        saved = json.loads(command[command.index("--signals", 5) + 1])
    except (AttributeError, ValueError, TypeError, IndexError) as exc:
        raise ValueError("signals исходной controller command не подтверждены") from exc
    if (not isinstance(signals, dict) or not isinstance(signals.get("task_type"), str)
            or not signals["task_type"].strip() or saved != signals):
        raise ValueError("signals не соответствуют исходной controller command")
    fid = "session-" + task["request_id"]
    plan, report = None, None
    for relative, checksum in execution["files"].items():
        if before_read:
            before_read(root / relative)
        raw = sessions.within(root, relative).read_bytes()
        if sessions.digest(raw) != checksum:
            raise ValueError("подготовленный артефакт изменён: " + relative)
        if relative == f"features/{fid}/run-plan.yaml":
            plan = yaml.safe_load(raw)
        if relative == f"features/{fid}/run-report.json":
            report = json.loads(raw)
    if not isinstance(report, dict):
        raise ValueError("hashed controller report не подтверждён")
    from ai_ops_kit.engine import run_plan
    from ai_ops_kit.cli.project_session import current_task_type, current_task_types
    names, _ = current_task_types()
    kind = current_task_type(signals["task_type"], names)
    if kind is None:
        raise ValueError("signals содержат неизвестную классификацию")
    canonical = dict(signals, task_type=kind)
    if (isinstance(report, dict) and "input_signals" in report
            and json.dumps(report["input_signals"], sort_keys=True) != json.dumps(dict(canonical, task_text=task["prompt"]), sort_keys=True)):
        raise ValueError("signals не соответствуют исходному controller report")
    expected_plan = run_plan.build_plan(dict(canonical, task_text=task["prompt"]), workitem_id=fid)
    keys = ("workitem_id", "base_workflow", "gates", "task_hash")
    if isinstance(plan, dict) and ("execution_budget" in plan or signals.get("execution_budget") is not None):
        keys += ("execution_budget",)  # отсутствие необязательного поля legacy-плана сохраняет default
    if not isinstance(plan, dict) or any(plan.get(k) != expected_plan.get(k) for k in keys):
        raise ValueError("подготовленный план не соответствует signals исходной передачи")


def worker(snapshot):
    """Выполнить прежние проверки целиком, не приобретая locks родителя."""
    raw = Path(snapshot).read_bytes()
    if len(raw) > SNAPSHOT_LIMIT:
        raise ValueError("resume snapshot превышает 4 MiB")
    payload = json.loads(raw)
    root, task = Path(payload["root"]).resolve(), payload["task"]

    def reading(path):
        relative = Path(path).relative_to(root).as_posix()
        print("AI Ops resume read: " + json.dumps(relative, ensure_ascii=False), file=sys.stderr, flush=True)

    check(root, task, before_read=reading)
    from ai_ops_kit.cli import project_session_completion
    response = project_session_completion.response(root, task, before_read=reading)
    response_raw = json.dumps(response, ensure_ascii=False).encode()
    if len(response_raw) > SNAPSHOT_LIMIT:
        raise ValueError("ответ resume worker превышает 4 MiB")
    Path(snapshot).with_name("response.json").write_bytes(response_raw)
    print(json.dumps({"request_id": task["request_id"], "snapshot_sha256": sessions.digest(raw),
                      "response_sha256": sessions.digest(response_raw)}), flush=True)
    return 0


def _continuation_grant(root, task, *, stop_hook_active, turn):
    """Проверить opt-in. Привязку и prepared claim уже проверил stop_verdict."""
    from datetime import datetime, timezone
    if stop_hook_active is not False or "native_continuation" in task:
        return None
    raw = sessions.within(root, ".ai-ops.yaml").read_bytes()
    expected = session_prepared_update.runtime_binding(root, task)["config_sha256"]
    if sessions.digest(raw) != expected:
        raise ValueError("политика продолжения отличается от проверенной привязки")
    config = yaml.safe_load(raw)
    policy = (config.get("standard") or {}).get("native_stop_continuation") or {}
    if not isinstance(policy, dict) or type(policy.get("max_continuations")) is not int:
        return None
    if policy["max_continuations"] != 1:
        return None
    return {
        "request_id": task["request_id"], "runtime": task["runtime"],
        "session_id": task["session_id"], "turn_id": turn,
        "policy_sha256": sessions.digest(json.dumps(policy, sort_keys=True)),
        "config_sha256": expected,
        "state": "spent", "continuations": 1,
        "spent_at": datetime.now(timezone.utc).isoformat(),
    }


@sessions.session_migration_store.guarded
def stop_verdict(root, runtime, session, *, turn=None, stop_hook_active=None):
    """Все чтения/проверки ДО записи accepted, без повторного исполнения."""
    from ai_ops_kit.cli.project_session_completion import prepared, _reconcile, response
    directory = sessions.session_dir(root, runtime, session)
    with sessions.session_lock(directory / "requests"):
        continuation = None
        with sessions.reading():
            task = sessions.load(root, runtime, session)
            execution, verification = task.get("execution") or {}, task.get("verification") or {}
            finished = (task.get("status") != "accepted" and verification.get("phase") == "finished"
                        and execution.get("mode") == "current-session" and execution.get("prepared") is True)
            latest = task.get("input_latest") or task["request_id"]
            event = sessions.digest(json.dumps([runtime, session, turn])) if turn else ""
            unfinished = (runtime == "codex" and event[:32] == latest and task.get("status") == "running"
                          and not task.get("blocker") and "verification" not in task
                          and execution.get("mode") == "current-session" and execution.get("prepared") is True)
            if finished:
                task = _reconcile(root, runtime, session, save=False)
                if runtime == "codex" and event[:32] == latest and task.get("status") == "running":
                    action = response(root, task).get("host_actions") or {}
                    if action.get("jobs") or action.get("next_action") == "inspect_specialist_evidence":
                        continuation = _continuation_grant(root, task, stop_hook_active=stop_hook_active, turn=turn)
                        if continuation is not None:
                            task["native_continuation"] = continuation
            elif unfinished:
                prepared(root, runtime, session, task)
                continuation = _continuation_grant(root, task, stop_hook_active=stop_hook_active, turn=turn)
                if continuation is not None:
                    task["native_continuation"] = continuation
                else:
                    reason = "Ход Codex завершён до штатной проверки результата."
                    if sessions.git(root, "--no-optional-locks", "status", "--porcelain"):
                        reason += " Для finalize нужен чистый, зафиксированный результат."
                    task.update(status="blocked", blocker=reason, next_step="Продолжи ту же задачу и выполни finalize.")
            verdict = sessions._verify(root, runtime, session, task=task)
        if finished or unfinished:
            sessions.write(directory / (task["request_id"] + ".json"), task)
        if continuation is not None:
            verdict["native_continuation"] = {
                "decision": "block",
                "reason": (f"AI Ops: продолжи сохранённую задачу {task['request_id']} в этом же ходе. "
                           "Расход одного разрешённого продолжения записан. Выполни текущий RunPlan, "
                           "сохрани результат и вызови штатный finalize. Обработай доступные host_actions "
                           "до accepted либо конкретного внешнего блокера. Соблюдай прежние права и approvals.")}
        return verdict


if __name__ == "__main__":
    raise SystemExit(worker(sys.argv[1]))
