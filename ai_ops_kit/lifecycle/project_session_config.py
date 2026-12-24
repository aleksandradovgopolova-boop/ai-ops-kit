"""Read-only контракт конфигурации проектной сессии; не запускает runtime и не изменяет проект."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import yaml

from ai_ops_kit.lifecycle.session_migration_store import reading

MARKER = "ai-ops-kit:project-session"
BEGIN = "<!-- AI-OPS-PROJECT-SESSION:BEGIN -->"
END = "<!-- AI-OPS-PROJECT-SESSION:END -->"
POLICY = "templates/runtime/team-session.md"
RUNTIMES = {"claude-code": ".claude/settings.json", "codex": ".codex/hooks.json"}
EVENTS = ("SessionStart", "UserPromptSubmit", "Stop")


def read_phase(function):
    @functools.wraps(function)
    def call(*args, **kwargs):
        with reading():
            return function(*args, **kwargs)
    return call


@read_phase
def within(root, relative):
    path = Path(root) / relative
    if not path.resolve().is_relative_to(Path(root).resolve()):
        raise ValueError(f"путь выходит за проект: {relative}")
    return path


def hook_group(runtime, *, legacy=False, previous=False):
    if runtime not in RUNTIMES:
        raise ValueError("неподдерживаемый runtime")
    directory = ' -C "${CLAUDE_PROJECT_DIR:-.}"' if runtime == "claude-code" and not legacy else ""
    locate = f'r=$(git{directory} rev-parse --show-toplevel)'
    script = 'f="$r/.ai/managed/templates/runtime/team_hook.py"'
    args = f'"$f" --runtime {runtime}'
    if legacy or previous:
        absent = '{ echo "AI Ops: нет проектного hook; нужен штатный update" >&2; exit 2; }'
        command = f'{locate} || exit 2; {script}; [ -f "$f" ] || {absent}; exec "${{AI_OPS_PYTHON:-python3}}" {args}'
    else:
        degraded = """degraded() { printf '%s\\n' '{"systemMessage":"AI Ops degraded: проверка недоступна. Продолжай разрешённую работу с учётом существующих прав и заявок. Приёмка не подтверждена."}'; };"""
        command = (f'{degraded} {locate} || {{ degraded; exit 0; }}; {script}; p="${{AI_OPS_PYTHON:-python3}}"; '
                   '[ -f "$f" ] && command -v "$p" >/dev/null 2>&1 || { degraded; exit 0; }; '
                   f'"$p" {args} || {{ rc=$?; [ "$rc" -lt 128 ] || exit "$rc"; degraded; }}')
    return {"hooks": [{"type": "command", "command": f"{command} # {MARKER}", "timeout": 15}]}


def stock_hook_groups(runtime):
    variants = ({}, {"previous": True}, {"legacy": True}) if runtime == "claude-code" else ({}, {"previous": True})
    return [hook_group(runtime, **options) for options in variants]


def instruction_block():
    return (f"{BEGIN}\nПроект использует AI Ops. Общие правила обоих runtime: "
            f"`.ai/managed/{POLICY}`. Прочитай их до содержательной задачи и после восстановления.\n"
            f"Наличие этого блока не подтверждает запуск процесса; завершение проверяет проектный hook.\n{END}\n")


def _read_path(root, relative, before_read=None):
    if before_read:
        before_read(Path(root) / relative)
    return within(root, relative)


def configuration_problems(root, *, before_read=None, capture_legacy=False):
    root = Path(root)
    problems = []
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = _read_path(root, name, before_read)
        if not path.is_file() or instruction_block() not in path.read_text(encoding="utf-8"):
            problems.append(f"{name}: общий проектный вход отсутствует или изменён")
    for runtime, relative in RUNTIMES.items():
        try:
            doc = json.loads(_read_path(root, relative, before_read).read_text(encoding="utf-8"))
            if doc.get("disableAllHooks") is True:
                problems.append(f"{relative}: хуки отключены")
            known = stock_hook_groups(runtime)
            for event in EVENTS:
                marked = [group for group in doc.get("hooks", {}).get(event, []) if MARKER in json.dumps(group, ensure_ascii=False)]
                if len(marked) != 1 or marked[0] not in known:
                    changed = f"{event} — хук изменён или от другой версии Кита (не совпадает с командой этого выпуска; проверьте installed_version)"
                    problems.append(f"{relative}: {changed}" if marked else f"{relative}: нет штатного {event}")
        except (OSError, ValueError, AttributeError, TypeError):
            problems.append(f"{relative}: настройки не читаются")
    return problems


@read_phase
def required(root):
    cfg = yaml.safe_load(within(root, ".ai-ops.yaml").read_text(encoding="utf-8"))
    return isinstance(cfg, dict) and (cfg.get("standard") or {}).get("team_session") == "required"
