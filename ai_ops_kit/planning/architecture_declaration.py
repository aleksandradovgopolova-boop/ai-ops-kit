"""Read-only объявление архитектурных зон для инвариантов и lint-профиля."""
from pathlib import Path

import yaml

# Где дочка объявляет инвариант: файл в корне ИЛИ блок в .ai-ops.yaml (standard.architecture).
DECL_FILE = "architecture-invariants.yaml"
CONFIG_REL = ".ai-ops.yaml"


def load_declaration(child_root, *, declaration_file=DECL_FILE, config_rel=CONFIG_REL) -> dict:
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

