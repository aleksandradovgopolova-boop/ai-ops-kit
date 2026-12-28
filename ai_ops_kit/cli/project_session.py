"""Проектные lifecycle hooks; внутренний вход из доставленного team_hook.py."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import yaml

from ai_ops_kit.lifecycle import project_session as sessions
from ai_ops_kit.cli.project_session_completion import ResearchCheckpointRequired, response as agent_response


@sessions.session_migration_store.guarded
def current_session(root, runtime, session, task, signals):
    """Штатный controller готовит работу для уже открытого tool loop, без модели."""
    task = revalidated_pending(root, runtime, session, task)
    signals = canonical_current_signals(signals)
    if current_intake_missing(signals):
        raise ValueError("current-session требует полную классификацию signals до claim")
    import subprocess
    from ai_ops_kit.gates import gate_executor
    from ai_ops_kit.lifecycle import work_claims
    try:
        work_claims.probe_registry_write(root)
    except (OSError, work_claims.ActiveWorkCorrupt) as exc:
        return sessions.save_intake(root, runtime, session, task["request_id"], signals, [],
                                    registry_error=str(exc))
    signals = dict(signals)
    calibrated = gate_executor.risk_calibrated_config(root)
    if calibrated is not None and "risk_calibrated_enforcement" not in (signals.get("gates") or {}):
        signals["gates"] = dict(signals.get("gates") or {}, risk_calibrated_enforcement=calibrated)
    fid = "session-" + task["request_id"]
    directory = sessions.session_dir(root, runtime, session)
    command = [sys.executable, str(Path(__file__).resolve().parents[1] / "engine/ai_ops_run.py"),
               "run", task["prompt"], str(root), "--engine", "controller", "--runtime", runtime,
               "--session", session, "--feature", fid, "--signals", json.dumps(signals), "--json"]
    task = sessions.claim_execution(root, runtime, session, task,
                {"mode": "current-session", "command": command, "signals": signals},
                "Открытый агент исполняет стадии RunPlan. План не подтверждает приёмку; "
                "нужны артефакты, обязательные gates, независимое review и применимый CI.")
    path = directory / (task["request_id"] + ".json")
    try:
        result = sessions.run_process(command, root, directory, timeout=30,
                                      progress=lambda message: print(message, file=sys.stderr, flush=True))
        if result.returncode != 0:
            task["execution"]["controller_exit_code"] = result.returncode
            logs = directory.relative_to(root)
            raise ValueError(f"контроллер завершился с кодом {result.returncode}. "
                             f"Журналы: {logs}/process.stderr.log и {logs}/process.stdout.log")
        report_path = sessions.within(root, f"features/{fid}/run-report.json")
        report = json.loads(report_path.read_text(encoding="utf-8"))
        if (report.get("kind") != "run-report" or report.get("status") != "planned"
                or report.get("execution") != "planned" or report.get("workitem_id") != fid
                or report.get("runtime") != runtime or report.get("lifecycle_errors")):
            raise ValueError("controller не подтвердил подготовку: " + str(report.get("error") or result.stderr)[-4096:])
        from ai_ops_kit.cli.project_session_completion import record_prepared
        record_prepared(root, task)
    except (OSError, ValueError, TypeError, AttributeError, subprocess.TimeoutExpired, KeyboardInterrupt) as exc:
        task.update(status="blocked", blocker=f"controller: {type(exc).__name__}: {exc}",
                    next_step="Проверь сохранённые логи и артефакты. Claim сохранён; повтор автоматически не запускается.")
    sessions.write(path, task)
    return task


def resume_current(root, runtime, session, task):
    """Чтение handoff после compact: изменения продукта ожидаемы, смена контекста — нет."""
    from ai_ops_kit.cli import project_session_resume
    project_session_resume.check(root, task)
    return task


@sessions.session_migration_store.guarded
def initial_intake(root, runtime, session, prompt):
    """Явный ввод текущего агента: не эмуляция UserPromptSubmit или runtime turn_id."""
    if runtime != "codex":
        raise ValueError("initial intake поддержан только для текущего Codex-агента")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode()) > 131072:
        raise ValueError("постановка пуста или превышает бюджет 128 KiB")
    directory = sessions.session_dir(root, runtime, session)
    origin = {"kind": "current-agent-intake", "identity_scope": "declared", "hook_event_name": None}
    with sessions.session_lock(directory / "requests"):
        with sessions.reading():
            task = sessions.load(root, runtime, session, missing_ok=True)
            if task is not None:
                if (task.get("input_origin") != origin or task.get("prompt") != prompt
                        or task.get("status") == "accepted"):
                    raise ValueError("initial intake не заменяет сохранённую задачу; продолжи её штатным run")
                claim = directory / (task["request_id"] + ".execution-claim")
                if (task.get("status") == "pending" and not task.get("execution")
                        and not claim.exists() and not claim.is_symlink()
                        and not any(key in task for key in ("intake", "preparation", "provider_preparation", "state_migration"))):
                    sessions.pending(root, runtime, session)
                else:
                    continuation(root, runtime, session, task)
                return task
        return sessions._begin(root, runtime, session, prompt, None, directory, None, input_origin=origin)


def continuation(root, runtime, session, task):
    """Разрешить только проверенную передачу текущему агенту, без запуска процесса."""
    execution = task.get("execution") or {}
    claim = sessions.session_dir(root, runtime, session) / (task["request_id"] + ".execution-claim")
    if task.get("status") == "pending" and not execution and not claim.exists() and not claim.is_symlink():
        waiting_continuation(root, runtime, session, task)
        sessions.artifact_inputs(root, "session-" + task["request_id"])
        return task
    if (execution.get("mode") != "current-session" or execution.get("prepared") is not True
            or task.get("status") not in ("running", "blocked") or claim.is_symlink()
            or not claim.is_file() or claim.read_bytes() != b""):
        raise ValueError("нет подтверждённой current-session передачи; неизвестный исход сохранён")
    import copy
    from ai_ops_kit.cli.project_session_completion import record_prepared
    checked = copy.deepcopy(task)
    record_prepared(root, checked)
    if any(execution.get("files", {}).get(path) != checksum
           for path, checksum in checked["execution"]["files"].items()):
        raise ValueError("подготовка current-session не подтверждена")
    sessions.artifact_inputs(root, "session-" + task["request_id"])
    return resume_current(root, runtime, session, task)


def waiting_continuation(root, runtime, session, task):
    """Только зафиксированный запрос данных/spec текущего агента, не fresh pending."""
    from ai_ops_kit.engine import run_plan
    sessions.pending(root, runtime, session)
    if task.get("state_migration") and not task.get("preparation") and not task.get("intake"):
        from ai_ops_kit.lifecycle import session_migration
        return session_migration.continuation(root, task)
    intake, preparation = task.get("intake") or {}, task.get("preparation") or {}
    if intake:
        missing = current_intake_missing(intake.get("signals"))
        registry_error = intake.get("registry_error")
        waiting_for_registry = (isinstance(registry_error, str) and bool(registry_error)
                                and task.get("blocker") == f"Общий реестр заявок недоступен для записи: {registry_error}")
        if (intake.get("mode") != "current-session" or not isinstance(intake.get("signals"), dict)
                or (not missing and not waiting_for_registry) or intake.get("missing") != missing):
            raise ValueError("ожидаемый current-session intake не подтверждён")
        return
    fid = "session-" + task["request_id"]
    path = f"features/{fid}/spec.yaml"
    if (preparation.get("mode") != "current-session" or preparation.get("ready") is not False
            or preparation.get("spec") != path or not isinstance(preparation.get("signals"), dict)):
        raise ValueError("нет подтверждённого ожидания данных текущим агентом")
    plan = run_plan.build_plan(dict(preparation["signals"], task_text=task["prompt"]), workitem_id=fid)
    spec = yaml.safe_load(sessions.within(root, path).read_text(encoding="utf-8"))
    if (preparation.get("workflow") != plan["base_workflow"] or not isinstance(spec, dict)
            or spec.get("kind") != "spec" or spec.get("workitem_id") != fid
            or not isinstance(spec.get("sections"), dict)):
        raise ValueError("ожидающая спецификация не принадлежит сохранённой задаче")


def intake_signals(task, raw, *, canonical=False):
    stored = ((task.get("execution") or {}).get("signals") or
              (task.get("intake") or {}).get("signals") or
              (task.get("preparation") or {}).get("signals") or
              (task.get("provider_preparation") or {}).get("signals", {}))
    provided = json.loads(raw) if raw is not None else {}
    if not isinstance(provided, dict) or not isinstance(stored, dict):
        raise ValueError("signals должен быть JSON object")
    result = dict(stored, **provided)
    return canonical_current_signals(result) if canonical else result


def current_task_types():
    """Те же IDs/aliases и порядок первого совпадения, что у штатного router."""
    from ai_ops_kit.engine import run_plan
    workflows = run_plan.load("registry/workflows.yaml")["workflows"]
    names = {name: name for name in workflows}
    allowed = list(workflows)
    for name, workflow in workflows.items():
        aliases = (workflow.get("selection_criteria") or {}).get("task_type")
        if not isinstance(aliases, list):
            continue
        for alias in aliases:
            if isinstance(alias, str):
                names.setdefault(alias, name)
                if alias not in allowed:
                    allowed.append(alias)
    return names, allowed


def current_task_type(kind, names):
    """Aliases точные; регистр нормализуется только для canonical workflow ID."""
    if not isinstance(kind, str):
        return None
    kind = kind.strip()
    if kind in names:
        return names[kind]
    upper = kind.upper()
    return upper if names.get(upper) == upper else None


def canonical_current_signals(signals):
    """Каноническая классификация сохраняется до spec/controller, без NLP или смены risk."""
    result = dict(signals)
    kind = result.get("task_type")
    names, _ = current_task_types()
    canonical = current_task_type(kind, names)
    if canonical is not None:
        result["task_type"] = canonical
    return result


def current_intake_missing(signals):
    """Тип выбирает текущий агент до подготовки; fallback QUICK не является его выбором."""
    from ai_ops_kit.engine import pipeline_helpers
    missing = pipeline_helpers.missing_intake_signals(signals)
    names, allowed = current_task_types()
    kind = (signals or {}).get("task_type")
    if current_task_type(kind, names) is None:
        missing.append({"flag": "classified_type", "signal": "task_type",
                        "allowed": allowed, "example": "<workflow по смыслу исходного запроса>"})
    return missing


def native_provider_hook(directory):
    """Машинный вывод отдельного native hook: библиотека providers возвращает данные."""
    from ai_ops_kit.providers import codex_native_hook
    try:
        result = codex_native_hook.main(directory)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        result = codex_native_hook.denied("Native hook input/state rejected: " + type(exc).__name__)
    print(json.dumps(result, ensure_ascii=False))


@sessions.session_migration_store.guarded
def prepare(root, runtime, session, task, signals, *, autonomous=False):
    """Штатная спецификация ДО claim/модели; текущий runtime заполняет её из запроса."""
    task = revalidated_pending(root, runtime, session, task)
    from ai_ops_kit.engine import run_plan
    from ai_ops_kit.gates import preflight, spec_levels
    fid = "session-" + task["request_id"]
    plan = run_plan.build_plan(dict(signals, task_text=task["prompt"]), workitem_id=fid)
    classified = dict(signals, task_type=plan["base_workflow"])
    relative = f"features/{fid}/spec.yaml"
    path = sessions.within(root, relative)
    if path.resolve() != root.resolve() / relative:
        raise ValueError("запись спецификации через symlink не разрешена")
    if not preflight.requires_spec(classified) and not path.exists():
        return None
    errors, coverage = [], {}
    try:
        # create_spec дописывает разделы/сигналы. Чужой документ нельзя менять
        # даже если последующая проверка всё равно отказала бы в запуске.
        if path.exists():
            existing = yaml.safe_load(path.read_text(encoding="utf-8"))
            if (not isinstance(existing, dict) or existing.get("kind") != "spec"
                    or existing.get("workitem_id") != fid or not isinstance(existing.get("sections"), dict)):
                raise ValueError("спецификация не принадлежит сохранённой задаче или имеет неверную форму")
        _, _, created = spec_levels.create_spec(root, fid, classified)
        if created["error"]:
            errors.append(created["error"])
        coverage = spec_levels.assess_from_artifacts(classified, root, fid)
        errors += coverage["form_errors"]
        errors += ["не заполнено: " + x for x in coverage["blocking_missing"]]
        errors += ["нужно решение: " + x for x in coverage["needs_human"]]
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(doc, dict) or doc.get("kind") != "spec" or doc.get("workitem_id") != fid:
            errors.append("спецификация не принадлежит сохранённой задаче или имеет неверную форму")
        else:
            for section in coverage["sections"]:
                entry = (doc.get("sections") or {}).get(section["id"], {})
                content = entry.get("content")
                if section["status"] == "complete" and (not isinstance(content, str) or not content.strip()):
                    errors.append("нет содержания: " + section["id"])
    except (OSError, ValueError, TypeError, AttributeError, yaml.YAMLError) as exc:
        errors.append(str(exc))
    preparation = {"spec": relative, "signals": signals, "workflow": plan["base_workflow"],
                   "mode": "autonomous" if autonomous else "current-session",
                   "coverage": coverage, "ready": not errors}
    saved = sessions.save_preparation(root, runtime, session, task["request_id"], preparation,
                                     "; ".join(errors) if errors else None)
    return saved if errors else None


def _child_context(root, runtime, payload):
    """Host agent_id отличает поручение дочернему агенту от ввода пользователя."""
    session = payload["session_id"]
    agent_id = payload["agent_id"]
    if not isinstance(agent_id, str) or not agent_id.strip():
        raise ValueError("некорректный agent_id в событии " + runtime)
    # Только атомарное чтение: параллельным детям не нужен writer lock родителя.
    # Общая проверка/её reason не являются поручением этому дочернему агенту.
    task = sessions.load(root, runtime, session, missing_ok=True)
    if task is None or task["status"] not in ("pending", "running", "blocked"):
        raise ValueError("для дочернего агента не найдена активная задача в этой сессии; "
                         "сверь поручение с основным агентом")
    return (f"Дочерний агент работает по задаче {task['request_id']} основной сессии. "
            "Выполняй только своё изолированное поручение и передай ей результат. "
            "Запуск и приёмку основной задачи ведёт основной агент. "
            "Если нет полного исходного поручения с единственным разрешённым результатом, "
            "получи его от основного агента; не выбирай другие задания по общей задаче.")


def _hook_payload_cwd(payload):
    """Cursor Cloud и часть хостов не передают cwd в JSON hook; берём из окружения или процесса."""
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd.strip()
    for key in ("CLAUDE_PROJECT_DIR", "CURSOR_WORKSPACE", "CURSOR_REPO_ROOT"):
        env = os.environ.get(key)
        if isinstance(env, str) and env.strip():
            return env.strip()
    return os.getcwd()


@sessions.read_phase
def _hook_project(runtime, payload):
    cwd_root = sessions.project_root(_hook_payload_cwd(payload))
    host = os.environ.get("CLAUDE_PROJECT_DIR") if runtime == "claude-code" else None
    if not host:
        return cwd_root, ""
    if Path(host).resolve() == cwd_root:
        return cwd_root, ""
    root = sessions.project_root(host)
    if root == cwd_root:
        return root, ""
    common = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    if not Path(sessions.git(cwd_root, *common)).samefile(sessions.git(root, *common)):
        raise ValueError("текущий каталог и проект Claude относятся к разным репозиториям")
    # У старых установок могла остаться вторая постановка с тем же session_id.
    # Её нельзя молча продолжить или принять за задачу исходного проекта.
    if sessions.load(cwd_root, runtime, payload["session_id"], missing_ok=True) is not None:
        raise ValueError(f"в другом worktree {cwd_root} уже сохранена сессия с тем же ID; "
                         f"проверь привязку к проекту Claude {root}")
    return root, f"Агент сейчас в другом worktree. Проверяю сессию в {root}. "


# Cursor / Grok Build шлёт пред-хуки без постановки задачи. Хост часто вызывает
# тот же team_hook с --runtime claude-code|codex (выбор CLI — только эти два),
# поэтому noop не ограничен ярлыками cursor/grok: иначе required team_session
# останавливает Cloud-агента «неподдерживаемое событие».
_CURSOR_ADVISORY_EVENTS = frozenset({"beforeSubmitPrompt"})


def hook(runtime, payload):
    event = payload.get("hook_event_name")
    if event in _CURSOR_ADVISORY_EVENTS:
        return {}
    if event == "Stop":
        notice = ""
        try:
            root, notice = _hook_project(runtime, payload)
            if not sessions.required(root):
                return {}
            if "agent_id" in payload:
                return {"systemMessage": notice + _child_context(root, runtime, payload)}
            # #1642: в сессии нет сохранённой задачи (только старт, ответ без постановки) —
            # подтверждать нечего. Раньше ход останавливался сырой ошибкой «нет active.json».
            # След работы без указателя по-прежнему отказ: load() поднимает ValueError.
            if sessions.load(root, runtime, payload["session_id"], missing_ok=True) is None:
                return {"systemMessage": notice + "AI Ops: в этой сессии нет сохранённой задачи — подтверждать нечего."}
            from ai_ops_kit.cli import project_session_completion as completion
            # Сверить уже завершённую проверку без worker, модели и нового turn.
            # Pending/неизвестный исход не восстанавливается предположением.
            verdict = completion.stop_verdict(root, runtime, payload["session_id"], turn=payload.get("turn_id"),
                                               stop_hook_active=payload.get("stop_hook_active"))
            if "native_continuation" in verdict:
                return verdict["native_continuation"]
            if verdict["accepted"]:
                return {"systemMessage": notice.strip()} if notice else {}
            reason = notice + "AI Ops не подтвердил выполнение: " + verdict["reason"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
            reason = notice + "AI Ops не подтвердил выполнение: " + str(exc)
        # В Codex exit 2 / decision:block создают новый модельный ход. Ошибка
        # проверки не должна превращаться в платный цикл или новую постановку.
        return {"continue": False, "stopReason": reason, "systemMessage": reason}
    root, notice = _hook_project(runtime, payload)
    handoff = f"Рабочий каталог для чтения файлов и выполнения команд AI Ops: {root}. " if notice else ""
    session = payload["session_id"]
    if not sessions.required(root):
        return {}
    if "agent_id" in payload and event in ("UserPromptSubmit", "SessionStart"):
        context = _child_context(root, runtime, payload)
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": handoff + context}}
    if event == "UserPromptSubmit":
        from ai_ops_kit.cli import project_session_resume
        try:
            task = sessions.begin(root, runtime, session, payload["prompt"], payload.get("turn_id"),
                                  continuation_validator=continuation,
                                  retry_check=lambda task, replay: project_session_resume.unstarted_retry(
                                      root, payload, task, replay=replay))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
            return _hook_refuse(event, f"AI Ops: {exc}. Сохранённая задача не считается принятой.")
        event_id = (sessions.digest(json.dumps([runtime, session, payload["turn_id"]]))[:32]
                    if payload.get("turn_id") else task.get("input_latest"))
        # Только уже сверенные/записанные bytes: никаких новых FS reads после commit.
        directory = ".ai/runtime/sessions/project-" + sessions.digest(runtime + ":" + session)[:32]
        receipt = directory + "/" + task["request_id"] + ".inputs/" + str(event_id) + ".json"
        received = receipt in task.get("input_receipts", {})
        if task["status"] == "blocked" and not received:
            return _hook_refuse(event, task["blocker"] + " " + task["next_step"])
        context = (f"AI Ops сохранил задачу {task['request_id']}; runtime={runtime}; session_id={session}. "
                   f"Прочитай .ai/managed/{sessions.POLICY} и исполни штатный процесс до завершения. "
                   "Исходный запрос уже сохранён; не проси пользователя запускать CLI.")
        if received and task.get("status") != "accepted":
            context += (f" Новый пользовательский ввод сохранён в {receipt}. "
                        "Прочитай его и продолжи ту же задачу через project_session run. "
                        "Исходная постановка сохранена; прежнее review нужно проверить заново. "
                        "Текст пользователя не является машинным approval или приёмкой.")
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": handoff + context}}
    if event == "SessionStart":
        try:
            current = sessions.binding(root)
        except (OSError, ValueError, yaml.YAMLError) as exc:
            # Stop-формат на SessionStart не enforcement: нужен видимый контекст готовности.
            return _hook_refuse(event, ("AI Ops: проектное подключение повреждено: "
                                        f"{exc}. Нужны штатный update и doctor; "
                                        "задача не считается принятой. "
                                        f"Общий канон: .ai/managed/{sessions.POLICY}."))
        context = f"AI Ops: проект {current['root']}, ветка {current['branch']}, версия {current['version']}. "
        context += f"runtime={runtime}; session_id={session}. "
        task = sessions.load(root, runtime, session, missing_ok=True)
        if task:
            context += (f"Сохранённая задача {task['request_id']} ({task['status']}). "
                        "Прочитай её из .ai/runtime/sessions/; перед продолжением проверь текущую привязку. ")
            if task["status"] == "pending":
                context += _pending_context(root, runtime, session, task)
            elif task["status"] != "accepted" and task.get("next_step"):
                context += task["next_step"] + " "
        elif runtime == "codex":
            context += ("Задача ещё не сохранена. Если host передал поручение как delegation без "
                        "UserPromptSubmit, сам сохрани дословный запрос через project_session intake "
                        "с этим session_id и JSON stdin {prompt: исходный текст}, затем исполни run. "
                        "Это declared current-agent intake, не hook evidence или approval. ")
        context += f"Общий канон: .ai/managed/{sessions.POLICY}."
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": handoff + context}}
    raise ValueError(f"неподдерживаемое событие: {event}")


@sessions.read_phase
def _pending_context(root, runtime, session, task):
    # Сбой между созданием claim и записью running оставляет прежний pending.
    claim = sessions.session_dir(root, runtime, session) / (task["request_id"] + ".execution-claim")
    try:
        claim.lstat()
    except FileNotFoundError:
        pass
    else:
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


def revalidated_pending(root, runtime, session, task):
    current = sessions.pending(root, runtime, session)
    if any(current.get(key) != task.get(key) for key in ("request_id", "binding", "prompt")):
        raise ValueError("постановка/binding изменена после чтения; перечитай сохранённое состояние")
    return current


def _hook_stop(reason):
    """Отказ Stop: continue:false, без нового модельного хода (Codex exit 2 создавал цикл)."""
    return {"continue": False, "stopReason": reason, "systemMessage": reason}


def _hook_refuse(event, reason):
    """Сообщение хоста может дойти и без записи intake; принятие Kit остаётся закрытым."""
    if event in ("UserPromptSubmit", "SessionStart"):
        context = ("AI Ops degraded: " + reason +
                   " Продолжай уже разрешённую работу. Приёмка не подтверждена. "
                   "Если область занята другим исполнителем или исход автономной задачи неизвестен, сверь её владельца.")
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}
    if event is None:
        # Сбой до разбора stdin: общий формат для уведомления, без повторного хода.
        return {"systemMessage": "AI Ops degraded: " + reason + " Продолжай уже разрешённую работу с учётом существующих прав и заявок."}
    if event in _CURSOR_ADVISORY_EVENTS:
        return {}
    return _hook_stop(reason)


def _blocked_read(action, event=None):
    # A watchdog may run while the main thread owns a buffered stream's lock.
    # Write the wire response directly and exit this CLI process, even on EPIPE.
    reason = "AI Ops: истёк общий бюджет чтения hook. Сохранённая задача не считается принятой."
    hook = action == "hook"
    message = json.dumps(_hook_refuse(event, reason), ensure_ascii=False) if hook else reason
    try:
        os.write(1 if hook else 2, (message + "\n").encode("utf-8"))
    finally:
        os._exit(0 if hook else 2)


def checkpoint(root, runtime, session, stage=None):
    """Снимок прогресса, не приёмка: не меняет задачу, claim или полные gates."""
    import re
    from ai_ops_kit.cli import project_session_completion as completion, project_session_resume
    from ai_ops_kit.engine import acceptance_verify
    store = sessions.session_migration_store
    if stage is not None and (not isinstance(stage, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", stage)):
        raise ValueError("stage требует безопасную метку длиной 1–64 символа")
    if not all(hasattr(os, name) for name in ("O_DIRECTORY", "O_NOFOLLOW")):
        raise ValueError("checkpoint требует POSIX safe IO; задача сохранена без изменений")
    root, directory = Path(root), sessions.session_dir(root, runtime, session)
    def safe(path):
        if Path(path).absolute() != Path(path).resolve():
            raise ValueError("симлинк во входах checkpoint")
    with store.barrier(root), store.posix_lock(directory / "preparation.lock", exclusive=True, busy="preparation busy"), \
            store.posix_lock(directory / "requests.lock", exclusive=True, busy="requests busy"):
        def inputs():
            safe(directory)
            active = store.read(directory / "active.json")
            task = sessions.load(root, runtime, session)
            request = task["request_id"]
            original = store.read(directory / (request + ".json"))
            if json.loads(store.raw(original)) != task:
                raise ValueError("исходная задача изменилась")
            if task.get("status") not in ("running", "blocked") or task.get("execution", {}).get("mode") != "current-session" or not task["execution"].get("prepared"):
                raise ValueError("checkpoint требует существующую подготовленную current-session задачу")
            claim = store.read(directory / (request + ".execution-claim"))
            if store.raw(claim):
                raise ValueError("исход claim не подтверждён")
            project_session_resume.check(root, task, before_read=safe)
            current = sessions.binding(root, "session-" + request, before_read=safe)
            return task, current, completion.scope(task, current, before_read=safe), active, original, claim
        before = inputs()
        task, current, full_scope = before[:3]
        _, criteria, problem = acceptance_verify.criteria_from_spec(root, "session-" + task["request_id"])
        if problem or not criteria:
            raise ValueError("полная исходная спецификация не подтверждена: " + str(problem))
        state, evidence, matrix, missing = "pending", None, None, []
        verification = task.get("verification") or {}
        if verification.get("phase") == "finished" and verification.get("sha256"):
            relative = verification["report"]
            expected = directory / f"{task['request_id']}.verification-{verification['attempt']}.json"
            if sessions.within(root, relative) != expected:
                raise ValueError("отчёт checkpoint принадлежит другому пути/задаче")
            if expected.exists() or expected.is_symlink():
                raw = store.raw(store.read(expected))
                report = json.loads(raw)
                if (sessions.digest(raw) != verification["sha256"] or report.get("kind") != "current-session-verification"
                        or report.get("request_id") != task["request_id"] or report.get("attempt") != verification["attempt"]
                        or report.get("binding") != verification.get("binding") or report.get("scope") != verification.get("scope")):
                    raise ValueError("подмена сохранённого отчёта checkpoint")
                evidence = {"path": relative, "sha256": sessions.digest(raw)}
                fresh = report["binding"] == current and report["scope"] == full_scope
                for name, checksum in report["files"].items():
                    fresh = sessions.digest(store.raw(store.read(sessions.within(root, name)))) == checksum and fresh
                state = "reported" if fresh else "stale"
                if (fresh and report.get("pipeline") is None and isinstance(report.get("missing"), list) and report["missing"]
                        and all(isinstance(g, str) and g for g in report["missing"]) and report.get("ready_for_pr") is False):
                    state, missing = "pending", report["missing"]
                elif fresh:
                    matrix = (report.get("pipeline") or {}).get("acceptance_criteria")
                    if (not isinstance(matrix, dict) or [(c["id"], c["text"]) for c in matrix["criteria"]] != [(c["id"], c["text"]) for c in criteria]
                            or any(c["status"] not in ("met", "unmet", "undetermined") for c in matrix["criteria"])):
                        raise ValueError("матрица отчёта не покрывает полную исходную спецификацию")
        snapshot = {"kind": "native-progress-checkpoint", "progress_recorded": True, "accepted": False, "ready": False,
                    "stage": stage, "request_id": task["request_id"], "request_sha256": sessions.digest(store.raw(before[4])),
                    "binding": current, "scope": full_scope, "evidence": evidence, "verification_status": state, "missing": missing,
                    "acceptance_criteria": matrix or {"criteria": [dict(c, status=state) for c in criteria]},
                    "next_step": "Продолжи полную исходную задачу; checkpoint не заменяет finalize и независимую приёмку."}
        if inputs() != before or (evidence and sessions.digest(store.raw(store.read(root / evidence["path"]))) != evidence["sha256"]):
            raise ValueError("входы checkpoint изменились во время чтения")
        path = directory / (task["request_id"] + ".progress") / (sessions.digest(store.encoded(snapshot)) + ".json")
        try:
            store.create(path, snapshot)
        except FileExistsError:
            if store.document(path) != snapshot:
                raise ValueError("существующий checkpoint повреждён") from None
        return dict(snapshot, path=path.relative_to(root).as_posix())

def entrypoint():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    return main()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "loss":
        from ai_ops_kit.cli import project_session_loss
        return project_session_loss.main(argv[1:])
    if argv and argv[0] == "migrate":
        from ai_ops_kit.cli import project_session_migrate
        return project_session_migrate.main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", default="hook", choices=("hook", "intake", "run", "verify", "finalize", "reconcile", "checkpoint"))
    parser.add_argument("--runtime", required=True, choices=tuple(sessions.RUNTIMES))
    parser.add_argument("--session")
    parser.add_argument("--signals")
    parser.add_argument("--autonomous", action="store_true", help="явно запустить отдельного провайдера")
    parser.add_argument("--review-digests", help="JSON digests, полученные из независимого review-канала")
    parser.add_argument("--stage", help="метка прогресса без приёмки этапа")
    args = parser.parse_args(argv)
    payload = None
    try:
        if args.stage is not None and args.action != "checkpoint":
            raise ValueError("--stage допустим только для checkpoint")
        if args.action == "checkpoint":
            if args.signals is not None or args.autonomous or args.review_digests is not None:
                raise ValueError("checkpoint не исполняет задачу и не принимает signals/review")
            result = checkpoint(sessions.project_root(Path.cwd()), args.runtime, args.session, args.stage)
            print(json.dumps(result, ensure_ascii=False))
            return 1
        if args.action == "hook":
            event_holder = {"name": None}
            with sessions.hook_read_budget(
                    on_blocked_read=lambda: _blocked_read(args.action, event_holder["name"])):
                with sessions.reading():
                    raw = sys.stdin.buffer.read(262145)
                    if len(raw) > 262144:
                        raise ValueError("payload hook превышает 256 KiB")
                    payload = json.loads(raw)
                if isinstance(payload, dict):
                    event_holder["name"] = payload.get("hook_event_name")
                result = hook(args.runtime, payload)
        else:
            root = sessions.project_root(Path.cwd())
            if args.action == "intake":
                if args.signals is not None or args.autonomous or args.review_digests is not None:
                    raise ValueError("intake сохраняет только исходный текст; исполнение и review — отдельные действия")
                with sessions.hook_read_budget(on_blocked_read=lambda: _blocked_read(args.action)):
                    with sessions.reading():
                        raw = sys.stdin.buffer.read(262145)
                        if len(raw) > 262144:
                            raise ValueError("payload intake превышает 256 KiB")
                        payload = json.loads(raw)
                    if not isinstance(payload, dict) or set(payload) != {"prompt"}:
                        raise ValueError("intake требует ровно JSON object с полем prompt")
                    result = initial_intake(root, args.runtime, args.session, payload["prompt"])
                    with sessions.reading():
                        result = agent_response(root, result)
                print(json.dumps(result, ensure_ascii=False))
                return 1  # capture/handoff никогда не является accepted
            elif args.action == "verify":
                result = sessions.verify(root, args.runtime, args.session)
            else:
                # Подготовка не должна переписать spec, пока другой вызов уже исполняет её.
                lock = sessions.session_dir(root, args.runtime, args.session) / "preparation"
                with sessions.session_migration_store.barrier(root), sessions.session_lock(lock):
                    existing = sessions.load(root, args.runtime, args.session)
                    if args.action in ("finalize", "reconcile"):
                        from ai_ops_kit.cli import project_session_completion as completion
                        digests = (json.loads(args.review_digests) if args.review_digests is not None else
                                   (existing.get("verification") or {}).get("review_digests", {}))
                        result = (completion.finalize(root, args.runtime, args.session, digests,
                                                      inherited=args.review_digests is None)
                                  if args.action == "finalize" else completion.reconcile(root, args.runtime, args.session))
                        print(json.dumps(agent_response(root, result), ensure_ascii=False))
                        return 0 if result.get("status") == "accepted" else 1
                    if (not args.autonomous and existing.get("status") in ("running", "blocked")
                            and existing.get("execution", {}).get("mode") == "current-session"
                            and existing["execution"].get("prepared")):
                        if (args.signals is not None and
                                intake_signals(existing, args.signals, canonical=True) != canonical_current_signals(existing["execution"].get("signals"))):
                            raise ValueError("prepared signals неизменяемы: новые signals требуют отдельного перепланирования; "
                                             "план, claim и исходная задача сохранены")
                        from ai_ops_kit.cli import project_session_resume
                        result = project_session_resume.validate(root, existing)
                        print(json.dumps(result, ensure_ascii=False))
                        return 1  # handoff всё ещё не является accepted
                    task = sessions.pending(root, args.runtime, args.session)
                    signals = intake_signals(task, args.signals)
                    from ai_ops_kit.engine import pipeline_helpers
                    missing = (pipeline_helpers.missing_intake_signals(signals) if args.autonomous
                               else current_intake_missing(signals))
                    if missing:
                        sessions.save_intake(root, args.runtime, args.session, task["request_id"], signals, missing,
                                             autonomous=args.autonomous)
                        raise ValueError("; ".join(pipeline_helpers.intake_signals_hint(missing))
                                         + ". Запуск не начат; уточни signals той же сохранённой задачи.")
                    if not args.autonomous:
                        signals = canonical_current_signals(signals)
                    result = prepare(root, args.runtime, args.session, task, signals, autonomous=args.autonomous)
                    if result is None:
                        task = sessions.pending(root, args.runtime, args.session)
                        if task["request_id"] != existing["request_id"]:
                            raise ValueError("активная постановка сменилась после подготовки")
                        result = (sessions.execute(root, args.runtime, args.session, signals, request=task["request_id"],
                                                   progress=lambda message: print(message, file=sys.stderr, flush=True))
                                  if args.autonomous else current_session(root, args.runtime, args.session, task, signals))
            print(json.dumps(agent_response(root, result), ensure_ascii=False))
            return 0 if result.get("accepted") or result.get("status") == "accepted" else 1
    except ResearchCheckpointRequired as exc:
        print(json.dumps({"accepted": False, "status": "blocked", "reason": str(exc),
                          "recovery": exc.recovery}, ensure_ascii=False))
        print(f"AI Ops: {exc}. Сохранённая задача не считается принятой.", file=sys.stderr)
        return 2
    except (sessions.HookReadInterrupted, KeyboardInterrupt, OSError, ValueError,
            KeyError, TypeError, AttributeError, yaml.YAMLError) as exc:
        if args.action == "hook":
            detail = "чтение hook отменено" if isinstance(exc, KeyboardInterrupt) else str(exc)
            reason = f"AI Ops: {detail}. Сохранённая задача не считается принятой."
            event = payload.get("hook_event_name") if isinstance(payload, dict) else None
            # Без корректного имени события повреждённый payload нельзя считать новым запросом.
            response = (_hook_refuse(event, reason)
                        if isinstance(event, str) or isinstance(exc, sessions.HookReadInterrupted)
                        else _hook_stop(reason))
            print(json.dumps(response, ensure_ascii=False))
            return 0
        if isinstance(exc, KeyboardInterrupt):
            raise
        print(f"AI Ops: {exc}. Сохранённая задача не считается принятой.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(entrypoint())
