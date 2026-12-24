"""Общий обход YAML-реестров с уникальным идентификатором, только для валидаторов parent."""
from pathlib import Path

import yaml


def check_yaml_registry(directory, pattern, id_key, check):
    errors, ids = [], set()
    for f in sorted(Path(directory).glob(pattern)) if Path(directory).is_dir() else []:
        try:
            data = yaml.safe_load(f.read_text(encoding="utf-8"))
        except yaml.YAMLError as ex:
            errors.append(f"{f.name}: не парсится YAML ({ex})")
            continue
        errors.extend(f"{f.name}: {message}" for message in check(data))
        aid = data.get(id_key) if isinstance(data, dict) else None
        if isinstance(aid, str):
            if f.stem != aid:
                errors.append(f"{f.name}: имя файла != {id_key} ({aid})")
            if aid in ids:
                errors.append(f"дубликат {id_key} {aid}")
            ids.add(aid)
    return errors, ids
