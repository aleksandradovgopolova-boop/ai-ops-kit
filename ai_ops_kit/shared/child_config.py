"""Чтение необязательных настроек из первого существующего конфига дочки."""
from __future__ import annotations

from os import PathLike
from pathlib import Path
from typing import Any

import yaml


def read_optional_config(root: str | PathLike[str]) -> Any:
    """Для читателей с legacy-default: нет/битый YAML -> {}; тип и политика остаются у вызывающего."""
    for name in (".ai-ops.yaml", ".ai-ops.yml"):
        cfg = Path(root) / name
        if not cfg.is_file():
            continue
        try:
            return yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 — не заменяем битый primary alternate-конфигом
            return {}
    return {}
