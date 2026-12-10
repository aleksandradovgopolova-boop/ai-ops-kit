"""Однократная native Stop-continuation той же prepared-задачи Codex.

Расход хранится в задаче и записывается вызывающим под requests lock ДО ответа
runtime. Этот модуль не вызывает модель, не выдаёт approval и не принимает результат.
Для Codex CLI 0.147.0 Stop block продолжает тот же TurnContext без UserPromptSubmit.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import yaml

from ai_ops_kit.lifecycle import project_session as sessions, session_prepared_update


def grant(root, task, *, stop_hook_active, turn):
    """Проверить opt-in. Привязку и prepared claim уже проверил stop_verdict."""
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
