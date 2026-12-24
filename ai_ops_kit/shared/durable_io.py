"""Общая durable запись: единый атомарный контракт для lifecycle и receipts."""
from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
from typing import Any


# Открытый JSON/YAML-документ хранилища: значения проверяют вызывающие валидаторы.
JsonDict = dict[str, Any]


def _durable(path: str | Path, data: JsonDict, serialize: Callable[[JsonDict], str], parse: Callable[[str], Any],
             require_keys: tuple[str, ...], keep_backup: bool) -> JsonDict:
    """v3.0.15 (LifecycleStore v1.1, finding аудита P1): АТОМАРНАЯ + FAIL-CLOSED запись с валидацией
    ПРОСПЕКТИВНОГО документа ДО os.replace (иначе программная ошибка могла заменить валидный файл
    невалидным, а потом вернуть ok=False — старый источник истины уже потерян). Порядок:
    validate(data) -> serialize -> validate(проспективный reparse) -> UNIQUE temp -> fsync ->
    [backup прежнего валидного] -> atomic replace -> fsync(dir) -> reread+validate -> cleanup temp.
    -> {ok} | {ok: False, error}."""
    import tempfile
    path = Path(path)
    # 1. валидируем ВХОД до любого касания целевого файла
    if not isinstance(data, dict):
        return {"ok": False, "error": "данные для записи не dict"}
    missing = [k for k in require_keys if k not in data]
    if missing:
        return {"ok": False, "error": f"перед записью отсутствуют ключи: {', '.join(missing)}"}
    try:
        text = serialize(data)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"сериализация не удалась: {type(e).__name__}: {e}"}
    # 2. проспективная валидация: сериализованное перечитывается в валидный dict — ДО замены старого файла
    try:
        prospective = parse(text)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"проспективный документ не парсится: {type(e).__name__}: {e}"}
    if not isinstance(prospective, dict) or [k for k in require_keys if k not in prospective]:
        return {"ok": False, "error": "проспективный документ невалиден — старый файл НЕ тронут"}
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 3. УНИКАЛЬНЫЙ temp (mkstemp) — конкурентные писатели не бьются об общий .tmp
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        # 4. backup прежнего валидного состояния (opt-in, для критических артефактов)
        if keep_backup and path.exists():
            try:
                path.with_suffix(path.suffix + ".bak").write_text(
                    path.read_text(encoding="utf-8"), encoding="utf-8")
            except OSError:
                pass
        # 5. атомарная замена + fsync каталога
        os.replace(str(tmp), str(path))
        tmp = None
        _fsync_dir(path.parent)
        # 6. повторная валидация ПОСЛЕ замены (defense-in-depth)
        back = parse(path.read_text(encoding="utf-8"))
        if not isinstance(back, dict) or [k for k in require_keys if k not in back]:
            return {"ok": False, "error": "перечитанный после замены документ невалиден"}
        return {"ok": True}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        if tmp is not None and Path(tmp).exists():
            try:
                Path(tmp).unlink()
            except OSError:
                pass


def durable_write_json(path: str | Path, data: JsonDict, require_keys: tuple[str, ...] = (),
                       keep_backup: bool = False) -> JsonDict:
    """v3.0.14/v3.0.15 (finding аудита #2/P1): durable JSON-запись (run-report/controller-report) с той же
    гарантией validate-before-replace, что durable_write. -> {ok} | {ok: False, error}."""
    import json as _json
    return _durable(path, data,
                    lambda d: _json.dumps(d, ensure_ascii=False, indent=2, default=str),
                    _json.loads, require_keys, keep_backup)


def _fsync_dir(directory: Path) -> None:
    """fsync каталога — иначе питание сразу после os.replace могло потерять сам rename, хотя контент
    уже на диске. best-effort: не все ФС/платформы дают fsync каталога (Windows/некоторые сетевые ФС)."""
    try:
        dfd = os.open(str(directory), os.O_DIRECTORY)
    except (OSError, AttributeError):
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)
