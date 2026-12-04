"""Коммит установки: ровно файлы, которые записала установка, и ни одной правки владельца (#1635).

Было: коммит собирался по списку путей (`.ai`, `.ai-ops.yaml`, …). Часть установленных файлов
(хуки `.claude/settings.json`, `.codex/hooks.json`, блоки в `AGENTS.md`/`CLAUDE.md`, обёртка
`./ai-ops`, workflow) оставалась незакоммиченной, а незакоммиченные правки владельца внутри этих
путей уходили в коммит кита.

Теперь состав считается по факту: снимок незакоммиченного ДО установки, снимок после `init` —
разница и есть файлы установщика. К ним добавляются изменения в служебных путях кита за время
setup (черновики `.ai/project` и т. п.). Всё, что было грязным до установки, в коммит не входит —
даже если установка потом дописала в тот же файл: смешанную правку честно оставляем владельцу.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

# Служебные пути кита: изменения в них за время setup — тоже установка (черновики шагов движка).
KIT_PATHS = (".ai", ".ai-ops.yaml", ".claude/skills", ".claude/commands", "AI-OPS-ONBOARDING.md")
_SETUP_LOGS = ".ai/runtime/setup"


def _git(root, *args, run=None):
    command = ["git", "-C", str(root), *args]
    if run is not None:
        accepted = (0, 1) if args[0] == "diff" else (0,)
        return run.command("git-" + args[0], command, accepted=accepted)
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")


def dirty(root) -> set[str] | None:
    """Пути с незакоммиченными изменениями (включая неотслеживаемые, без игнорируемых). None — не git."""
    try:
        r = subprocess.run(["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    except OSError:
        return None
    if r.returncode != 0:
        return None
    paths, tokens = set(), iter(r.stdout.split("\0"))
    for entry in tokens:
        if len(entry) < 4:
            continue
        paths.add(entry[3:])
        if entry[0] in "RC":                     # у переименования следом идёт старый путь
            paths.add(next(tokens, ""))
    paths.discard("")
    return paths


def _under_kit_paths(path):
    return any(path == p or path.startswith(p + "/") for p in KIT_PATHS)


def scope(before, after_init, now):
    """-> отсортированный список путей коммита установки."""
    installed = (after_init - before) | {p for p in now if _under_kit_paths(p)}
    return sorted(p for p in installed & now if p not in before and not p.startswith(_SETUP_LOGS + "/"))


def commit_kit_files(root: Path, *, before=None, after_init=None, version="", run=None):
    """Зафиксировать ТОЛЬКО файлы установки. -> (committed, detail).

    Никогда `git add -A`: пути передаются явно (`:(literal)`), коммит — `-- <paths>`, остальной индекс
    владельца не трогается. Сбой git не роняет setup — возвращаем (False, «ошибка git: …»).
    """
    now = dirty(root)
    if now is None:
        return False, "ошибка git: состояние рабочего дерева не читается"
    before = before if before is not None else set()
    after_init = after_init if after_init is not None else now
    files = scope(before, after_init, now)
    if not files:
        return False, "файлы кита уже зафиксированы"
    # Сотни путей не помещаются в командную строку Windows (WinError 206) — список идёт файлом.
    listing = Path(root) / _SETUP_LOGS / "commit-paths.nul"
    try:
        listing.parent.mkdir(parents=True, exist_ok=True)
        listing.write_bytes(b"".join((":(literal)" + p).encode("utf-8") + b"\0" for p in files))
        spec = ("--pathspec-from-file=" + str(listing), "--pathspec-file-nul")
        add = _git(root, "add", "-A", *spec, run=run)
        if add.returncode != 0:
            return False, f"ошибка git add: {(add.stderr or add.stdout).strip()[:200]}"
        commit = _git(root, "commit", "-m", f"chore: install AI Ops Kit {version}", *spec, run=run)
        if commit.returncode != 0:
            return False, f"ошибка git commit: {(commit.stderr or commit.stdout).strip()[:200]}"
    except OSError as e:
        return False, f"ошибка git: {e}"
    finally:
        listing.unlink(missing_ok=True)
    return True, f"коммит «chore: install AI Ops Kit {version}» ({len(files)} файлов)"


def dirty_warning(before) -> str | None:
    if not before:
        return None
    shown = ", ".join(sorted(before)[:5]) + (f" и ещё {len(before) - 5}" if len(before) > 5 else "")
    return (f"⚠ в рабочем дереве есть незакоммиченные правки ({len(before)}: {shown}). "
            "Setup их не закоммитит — они останутся вашими.")
