"""Cursor/Grok runtime: доставка AGENTS.md, `.cursor/rules/` и materialize `.cursor/commands/`."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

_HERE = Path(__file__).resolve()
_AO_NS = None

if __package__:
    from .asset_ops import COMM_MARK_BEGIN, COMM_MARK_END  # noqa: F401
else:
    from asset_ops import COMM_MARK_BEGIN, COMM_MARK_END  # noqa: F401


def _ao():
    if str(_HERE.parent) not in sys.path:
        sys.path.insert(0, str(_HERE.parent))
    import core
    return core._installer_view(core._AO_NS)


def _core():
    return _ao()._core()


def _cursor_runtime_layer_active() -> bool:
    enabled = _core()._configured_runtimes()
    if enabled is None:
        return False
    return any(rt in enabled for rt in ("cursor", "grok"))


def _install_cursor_runtime_adapter(root: Path, dry=False):
    if not _cursor_runtime_layer_active():
        return {"skipped": "runtime-not-configured"}
    comm_src = _core()._delivery_source("templates", "runtime", "cursor-communication.md")
    rules_src = _core()._delivery_source("templates", "runtime", "cursor-ai-ops-rules.mdc")
    comm_res = _core()._install_communication_block(comm_src, root / "AGENTS.md", dry=dry)
    rules_res = {"action": "skipped-no-template", "path": None}
    if rules_src.is_file():
        rdst = root / ".cursor" / "rules" / "ai-ops-kit.mdc"
        text = rules_src.read_text(encoding="utf-8")
        action = "unchanged"
        if not rdst.is_file() or rdst.read_text(encoding="utf-8") != text:
            action = "created" if not rdst.is_file() else "updated"
            if not dry:
                rdst.parent.mkdir(parents=True, exist_ok=True)
                rdst.write_text(text, encoding="utf-8", newline="\n")
        rules_res = {"action": action, "path": str(rdst)}
    return {"communication": comm_res, "rules": rules_res}


def materialize_cursor_commands(child_root: Path, enabled):
    """Скопировать generated cursor/grok commands в `.cursor/commands/`."""
    cursor_generated = 0
    for rt in ("cursor", "grok"):
        csrc = child_root / ".ai" / "generated" / rt / "commands"
        if csrc.is_dir():
            cursor_generated += len(list(csrc.glob("*.md")))
    cursor = 0
    cursor_ids = ("cursor", "grok")
    want_cursor = enabled is None or any(rt in (enabled or []) for rt in cursor_ids)
    if want_cursor:
        cdst = child_root / ".cursor" / "commands"
        cdst.mkdir(parents=True, exist_ok=True)
        for rt in cursor_ids:
            if enabled is not None and rt not in (enabled or []):
                continue
            csrc = child_root / ".ai" / "generated" / rt / "commands"
            if csrc.is_dir():
                for f in sorted(csrc.glob("*.md")):
                    shutil.copy2(f, cdst / f.name)
        cursor = len(list(cdst.glob("*.md"))) if cdst.is_dir() else 0
    return {"cursor_commands": cursor, "cursor_generated": cursor_generated}


def cursor_runtime_assets_report_line(assets: dict) -> str:
    c_ad = assets.get("cursor_runtime_adapter") or {}
    if c_ad.get("skipped"):
        return ""
    out = ""
    comm = (c_ad.get("communication") or {})
    if comm.get("action") in ("created", "updated"):
        out += ("\nПолитика общения подключена к Cursor/Grok (блок в AGENTS.md между маркерами; "
                "текст вне них не тронут).")
    rules = (c_ad.get("rules") or {})
    if rules.get("action") in ("created", "updated"):
        out += ("\nПравила AI Ops в `.cursor/rules/ai-ops-kit.mdc` обновлены.")
    return out