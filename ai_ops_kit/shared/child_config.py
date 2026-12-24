"""Чтение необязательных настроек из первого существующего конфига дочки."""
from __future__ import annotations

from os import PathLike
from pathlib import Path
from typing import Any

import yaml


def read_optional_config(root: str | PathLike[str], *,
                         read_errors: tuple[type[Exception], ...] = (Exception,)) -> Any:
    """Нет/битый YAML -> {}; read_errors сохраняет границу перехвата каждого потребителя."""
    for name in (".ai-ops.yaml", ".ai-ops.yml"):
        cfg = Path(root) / name
        if not cfg.is_file():
            continue
        try:
            return yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
        except read_errors:  # не заменяем битый primary alternate-конфигом
            return {}
    return {}
