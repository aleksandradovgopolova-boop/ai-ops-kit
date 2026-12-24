"""Лёгкое чтение настроек дочки и объявления архитектурных зон."""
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


# Где дочка объявляет инвариант: файл в корне ИЛИ блок в .ai-ops.yaml (standard.architecture).
DECL_FILE = "architecture-invariants.yaml"
CONFIG_REL = ".ai-ops.yaml"


def load_architecture_declaration(child_root: str | PathLike[str], *,
                                  declaration_file: str = DECL_FILE,
                                  config_rel: str = CONFIG_REL) -> dict[str, Any]:
    """Объявление инварианта дочки: файл `architecture-invariants.yaml` ИЛИ `.ai-ops.yaml`.

    Приоритет у отдельного файла; при его отсутствии — блок `standard.architecture` конфига. Так
    зона объявлена в ОДНОМ месте (SR-10): два источника не складываются, второй лишь запасной.
    """
    root = Path(child_root)
    f = root / declaration_file
    if f.is_file():
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            if isinstance(data, dict):
                data.setdefault("_source", declaration_file)
                return data
        except (OSError, yaml.YAMLError):
            return {}
    cfg = root / config_rel
    if cfg.is_file():
        try:
            c = yaml.safe_load(cfg.read_text(encoding="utf-8")) or {}
            arch = ((c.get("standard") or {}).get("architecture")) if isinstance(c, dict) else None
            if isinstance(arch, dict):
                arch = dict(arch)
                arch.setdefault("_source", f"{config_rel} standard.architecture")
                return arch
        except (OSError, yaml.YAMLError):
            return {}
    return {}
