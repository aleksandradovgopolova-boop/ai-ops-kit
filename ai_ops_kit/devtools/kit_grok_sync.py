#!/usr/bin/env python3
"""Dogfood Grok/Cursor на parent-репозитории кита без установки .ai/managed/.

Генерирует `.ai/generated/grok/commands/`, копирует в `.cursor/commands/`, вшивает
политику в AGENTS.md и `.cursor/rules/ai-ops-kit.mdc`. Требует `.ai-ops.yaml` с grok/cursor.

  python3 -m ai_ops_kit.devtools.kit_grok_sync [repo_root]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _pkg_root(start: Path) -> Path:
    for p in (start, *start.parents):
        if (p / "VERSION").is_file() and (p / "installer" / "ai_ops.py").is_file():
            return p
    raise SystemExit("не найден корень кита (VERSION + installer/ai_ops.py)")


def _bootstrap(root: Path, pkg: Path) -> None:
    inst = pkg / "installer"
    if str(inst) not in sys.path:
        sys.path.insert(0, str(inst))
    # модуль установщика — не пакет; имена REPO_ROOT/CHILD_CONFIG читает delivery_ops
    import ai_ops  # noqa: WPS433
    import core  # noqa: WPS433

    ai_ops.REPO_ROOT = root.resolve()
    ai_ops.PKG = pkg
    ai_ops.CHILD_CONFIG = root / ".ai-ops.yaml"
    ai_ops.AI_DIR = root / ".ai"
    ai_ops.MANAGED = root / ".ai" / "managed"
    core._AO_NS = ai_ops.__dict__


def sync_kit_grok_layer(root: Path | None = None) -> dict:
    root = (root or Path.cwd()).resolve()
    cfg = root / ".ai-ops.yaml"
    if not cfg.is_file():
        raise SystemExit(f"нет {cfg} — для dogfood нужен конфиг с runtimes.configured: [grok]")
    if (root / ".ai" / "managed").is_dir():
        raise SystemExit(
            "обнаружен .ai/managed/ — кит не устанавливается в себя; удалите managed-слой "
            "и повторите (источник правды — рабочее дерево)."
        )
    pkg = _pkg_root(root)
    _bootstrap(root, pkg)
    from installer import delivery_ops  # noqa: WPS433
    from installer import cursor_runtime_setup  # noqa: WPS433

    enabled = delivery_ops._configured_runtimes()
    if not enabled or not any(r in ("cursor", "grok") for r in enabled):
        raise SystemExit("в .ai-ops.yaml включите cursor и/или grok в runtimes.configured")
    mat = delivery_ops.materialize_runtime(root)
    adapter = cursor_runtime_setup._install_cursor_runtime_adapter(root)
    return {"materialize": mat, "cursor_runtime_adapter": adapter, "enabled_runtimes": enabled}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dogfood Grok/Cursor слоя на репозитории кита")
    ap.add_argument("root", nargs="?", default=".", type=Path)
    args = ap.parse_args(argv)
    out = sync_kit_grok_layer(args.root.resolve())
    mat = out["materialize"]
    n = mat.get("cursor_commands") or 0
    print(f"Grok/Cursor dogfood: {n} команд в .cursor/commands/, рантаймы {out['enabled_runtimes']}")
    comm = (out["cursor_runtime_adapter"].get("communication") or {}).get("action")
    rules = (out["cursor_runtime_adapter"].get("rules") or {}).get("action")
    if comm:
        print(f"  AGENTS.md политика: {comm}")
    if rules:
        print(f"  .cursor/rules/ai-ops-kit.mdc: {rules}")
    return 0


if __name__ == "__main__":
    sys.exit(main())