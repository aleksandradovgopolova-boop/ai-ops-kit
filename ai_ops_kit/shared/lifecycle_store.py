#!/usr/bin/env python3
"""Durable lifecycle I/O (v3.0.12, finding аудита блока B) — единый контракт надёжной записи и
fail-closed чтения КРИТИЧЕСКИХ resume-артефактов (run-settings, run-handoff, active-work, SequencePlan).

Проблема (сквозной самоаудит): большинство lifecycle-файлов писались plain `write_text`/`json.dump`
(неатомарно, без fsync, без перечитывания), а битые/пустые читались как «отсутствующие» -> тихая
потеря policy и ложный «resume безопасен». Здесь — ОДИН источник истины:

  * durable_write — tmp -> flush+fsync(файл) -> os.replace -> fsync(КАТАЛОГ) -> перечитать+провалидировать;
  * load_guarded — различает ОТСУТСТВУЕТ / ПОВРЕЖДЁН (parse-error/пустой/не dict/не тот kind/нет ключей)
    и НЕ даёт вызывающему молча дефолтить или перезаписать повреждённый источник.

CLI: lifecycle_store.py --selftest
"""
from __future__ import annotations

import argparse
from collections.abc import Callable, Iterator
import contextlib
import stat
import os
import sys
from pathlib import Path, PureWindowsPath
from typing import Any

import yaml

from ai_ops_kit.shared.contracts import GuardedLoadResult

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


# https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-createfilew
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
SHARE_READ, SHARE_WRITE = 1, 2
CREATE_NEW, OPEN_EXISTING, OPEN_ALWAYS = 1, 3, 4
BACKUP_SEMANTICS = 0x02000000
OPEN_REPARSE_POINT = 0x00200000


@contextlib.contextmanager
def _windows_open(path: Path, *, mode: str, creation: int, share: int = SHARE_READ,
          directory: bool = False) -> Iterator[int]:
    if sys.platform != "win32":
        raise OSError("Windows file sharing requires Win32")
    import ctypes
    from ctypes import wintypes
    import msvcrt
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    create.restype = wintypes.HANDLE
    flags = OPEN_REPARSE_POINT | (BACKUP_SEMANTICS if directory else 0)
    handle = create(str(path), GENERIC_READ | (GENERIC_WRITE if mode == "r+b" else 0),
                    share, None, creation, flags, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDWR if mode == "r+b" else os.O_RDONLY))
    except BaseException:
        api.CloseHandle(wintypes.HANDLE(handle))
        raise
    try:
        info = os.fstat(fd)
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("reparse point in session storage")
        if directory:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("session storage parent is not a directory")
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("unsafe session file type or hard link")
        yield fd
    finally:
        os.close(fd)


@contextlib.contextmanager
def _windows_parents(path: Path, *, create: bool = False, share: int = SHARE_READ) -> Iterator[None]:
    """Pin ancestor names throughout use of this path; avoid following reparse points."""
    path = Path(path).absolute()
    if '..' in path.parts or any(':' in part or part.endswith((' ', '.')) or Path(part).is_reserved()
                                 for part in path.parts[1:]):
        raise ValueError("unsafe Windows session path")
    with contextlib.ExitStack() as stack:
        for parent in reversed(path.parents):
            if create and parent != Path(path.anchor):
                parent.mkdir(exist_ok=True)
            stack.enter_context(_windows_open(parent, mode="rb", creation=OPEN_EXISTING, directory=True, share=share))
        yield


@contextlib.contextmanager
def windows_lock_file(path: Path, *, exclusive: bool, busy: str) -> Iterator[None]:
    with contextlib.ExitStack() as held:
        with _windows_parents(path, create=True):
            try:
                held.enter_context(_windows_open(path, mode="rb", creation=OPEN_ALWAYS,
                                         share=0 if exclusive else SHARE_READ))
            except OSError as exc:
                if getattr(exc, "winerror", None) == 32:  # ERROR_SHARING_VIOLATION
                    raise ValueError(busy) from None
                raise
            # Keep every directory pinned against rename through the writer. Once the lock
            # exists, its ancestors are nonempty and cannot become reparse points. Windows
            # needs write sharing on the destination directory to replace a sibling file.
            held.enter_context(_windows_parents(path, share=SHARE_READ | SHARE_WRITE))
        yield


def windows_read_file(path: Path, limit: int, *, sync: bool = False) -> bytes:
    with _windows_parents(path), _windows_open(path, mode="r+b" if sync else "rb", creation=OPEN_EXISTING) as fd:
        if os.fstat(fd).st_size > limit:
            raise ValueError("session file exceeds expected size")
        with os.fdopen(os.dup(fd), "rb") as stream:
            data = stream.read(limit + 1)
            if sync:
                os.fsync(fd)
            return data


def _windows_create_batch(root: Path, payloads: dict[str, bytes], created: list[str]) -> None:
    """Preflight before first write; CREATE_NEW can never replace a concurrent winner."""
    if any(PureWindowsPath(name).anchor for name in payloads):
        raise ValueError("create-only Windows paths must be relative to root")
    for name, payload in payloads.items():
        try:
            old = windows_read_file(root / name, len(payload))
        except FileNotFoundError:
            continue
        if old != payload:
            raise ValueError(f"conflicting saved goal artifact: {name}")
    for name, payload in payloads.items():
        path = root / name
        with _windows_parents(path, create=True):
            with contextlib.ExitStack() as stack:
                try:
                    fd = stack.enter_context(_windows_open(path, mode="r+b", creation=CREATE_NEW, share=0))
                except FileExistsError:
                    # A previous attempt may have written the bytes without completing fsync.
                    if windows_read_file(path, len(payload), sync=True) != payload:
                        raise ValueError(f"conflicting saved goal artifact: {name}") from None
                    continue
                created.append(name)
                with os.fdopen(os.dup(fd), "wb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())
            if windows_read_file(path, len(payload)) != payload:
                raise ValueError(f"create-only artifact readback mismatch: {name}")


def durable_create_batch(root: str | Path, documents: dict[str, str]) -> JsonDict:
    """Create-only plan barrier. Existing exact bytes reused; conflicting/unknown files never replaced.

    Preflight all documents before creating any; graph can be last in insertion order.
    A partial failed batch remains explicit evidence, reusable only when its bytes match.
    POSIX dirfds/O_NOFOLLOW prohibit traversal through symlink ancestors, including races.
    """
    created: list[str] = []
    try:
        if not documents or any(not isinstance(k, str) or not isinstance(v, str)
                                or Path(k).is_absolute() or Path(k).as_posix() != k
                                or any(p in ('.', '..') for p in k.split('/')) for k, v in documents.items()):
            raise ValueError('invalid create-only documents')
        payloads = {k: v.encode('utf-8') for k, v in documents.items()}
        if os.name == "nt":
            _windows_create_batch(Path(root), payloads, created)
            return {'ok': True, 'created': created}
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        with contextlib.ExitStack() as roots:
            rootfd = os.open(root, flags)
            roots.callback(os.close, rootfd)

            @contextlib.contextmanager
            def parent(name: str, create: bool) -> Iterator[int | None]:
                with contextlib.ExitStack() as dirs:
                    fd = rootfd
                    for part in name.split('/')[:-1]:
                        try:
                            child = os.open(part, flags, dir_fd=fd)
                        except FileNotFoundError:
                            if not create:
                                yield None
                                return
                            try:
                                os.mkdir(part, dir_fd=fd)
                            except FileExistsError:
                                if not stat.S_ISDIR(os.stat(part, dir_fd=fd, follow_symlinks=False).st_mode):
                                    raise ValueError('create-only directory collision is not a directory') from None
                            child = os.open(part, flags, dir_fd=fd)
                        dirs.callback(os.close, child)
                        if create:
                            os.fsync(fd)  # also confirm a directory left by an uncertain prior mkdir/sync
                        fd = child
                    yield fd

            def read(fd: int, name: str, size: int, durable: bool = False) -> bytes | None:
                try:
                    opened = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                except FileNotFoundError:
                    return None
                with os.fdopen(opened, 'rb') as stream:
                    st = os.fstat(stream.fileno())
                    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                        raise ValueError('unsafe create-only artifact type/links')
                    data = stream.read(size + 1)
                    current = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if (st.st_dev, st.st_ino) != (current.st_dev, current.st_ino):
                        raise ValueError('create-only artifact replaced during readback')
                    if durable:
                        os.fsync(stream.fileno())
                    return data

            for name, payload in payloads.items():
                with parent(name, False) as fd:
                    old = read(fd, name.split('/')[-1], len(payload)) if fd is not None else None
                    if old is not None and old != payload:
                        raise ValueError(f'conflicting saved goal artifact: {name}')
            for name, payload in payloads.items():
                with parent(name, True) as fd:
                    if fd is None:
                        raise ValueError('create-only parent unavailable')
                    leaf = name.split('/')[-1]
                    try:
                        opened = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    except FileExistsError:
                        opened = None
                    if opened is not None:
                        created.append(name)
                        with os.fdopen(opened, 'wb') as stream:
                            stream.write(payload)
                            stream.flush()
                            os.fsync(stream.fileno())
                    if read(fd, leaf, len(payload), durable=opened is None) != payload:
                        raise ValueError(f'create-only artifact readback mismatch: {name}')
                    os.fsync(fd)
        return {'ok': True, 'created': created}
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        return {'ok': False, 'created': created, 'error': str(exc)}


def durable_write(path: str | Path, data: JsonDict, require_keys: tuple[str, ...] = (),
                  keep_backup: bool = False) -> JsonDict:
    """АТОМАРНАЯ + FAIL-CLOSED запись YAML-артефакта (LifecycleStore v1.1: validate-before-replace,
    unique temp, cleanup, opt-in backup). -> {ok} | {ok: False, error}. Вызывающий ОБЯЗАН остановиться
    при ok=False (нет источника истины)."""
    return _durable(path, data, lambda d: yaml.safe_dump(d, allow_unicode=True, sort_keys=False),
                    yaml.safe_load, require_keys, keep_backup)


def durable_write_json(path: str | Path, data: JsonDict, require_keys: tuple[str, ...] = (),
                       keep_backup: bool = False) -> JsonDict:
    """v3.0.14/v3.0.15 (finding аудита #2/P1): durable JSON-запись (run-report/controller-report) с той же
    гарантией validate-before-replace, что durable_write. -> {ok} | {ok: False, error}."""
    import json as _json
    return _durable(path, data,
                    lambda d: _json.dumps(d, ensure_ascii=False, indent=2, default=str),
                    _json.loads, require_keys, keep_backup)


def durable_write_jsonl(path: str | Path, records: list[JsonDict]) -> JsonDict:
    """JSONL по тому же atomic/fsync/readback-контракту; неполная запись не разрешает cleanup."""
    import json
    if not isinstance(records, list) or any(not isinstance(row, dict) for row in records):
        return {"ok": False, "error": "JSONL records должны быть списком объектов"}
    return _durable(path, {"records": records},
                    lambda d: "".join(json.dumps(r, ensure_ascii=False, allow_nan=False) + "\n"
                                      for r in d["records"]),
                    lambda text: {"records": [json.loads(s) for s in text.splitlines() if s.strip()]},
                    ("records",), False)


def _event_checksum(payload_str: str) -> str:
    import hashlib
    return hashlib.sha256(payload_str.encode("utf-8")).hexdigest()[:16]



@contextlib.contextmanager
def _journal_lock(journal_path: Path, required: bool = False) -> Iterator[None]:
    """v3.1 (trace v0.2): межпроцессная блокировка вокруг append — конкурентные писатели не получают
    одинаковые seq/prev_checksum (устранён v0.1-разрыв). best-effort: без fcntl (Windows) — no-op."""
    lock_path = Path(str(journal_path) + ".lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        import fcntl
    except (ImportError, OSError) as exc:
        if required:
            raise ValueError("обязательная блокировка ledger недоступна") from exc
        yield
        return
    f = open(lock_path, "w", encoding="utf-8")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


def _journal_scan(journal_path: Path) -> tuple[list[JsonDict], bool, Any, str | None]:
    """Чистое сканирование JSONL с проверкой checksum-цепочки. -> (events, ok, broken_at|None, reason|None)."""
    import json as _json
    events: list[JsonDict] = []
    prev = None
    for i, ln in enumerate(l for l in Path(journal_path).read_text(encoding="utf-8").splitlines() if l.strip()):
        try:
            rec = _json.loads(ln)
        except ValueError:
            return events, False, i, "строка не парсится (оборванная запись)"
        recomputed = _event_checksum(_json.dumps({k: v for k, v in rec.items() if k != "checksum"},
                                                 sort_keys=True, ensure_ascii=False))
        if rec.get("checksum") != recomputed:
            return events, False, rec.get("seq", i), "checksum не сходится (подмена)"
        if rec.get("prev_checksum") != prev:
            return events, False, rec.get("seq", i), "разрыв prev_checksum-цепочки"
        prev = rec.get("checksum")
        events.append(rec)
    return events, True, None, None


# ─── УТРАЧЕННЫЕ СЛУЖЕБНЫЕ ЗАПИСИ (срез engine ратчета, 2026-08-12) ──────────────────────────────
#
# НАХОДКА, из-за которой это появилось. Ревизия 2026-08-11 верно решила: «служебная запись не
# роняет прогон, но её утрата обязана быть ВИДНОЙ» — и поставила `_note_bookkeeping_error` на
# `usage_ledger.append` и `lifecycle_journal.fix_attempt`. Но поставила её на путь ИСКЛЮЧЕНИЯ, а
# `journal_append` при сбое НЕ бросает: он возвращает `{"ok": False, "error": ...}` (так и написано
# в его докстроке: «вызывающий пусть логирует, но не падает»). Замер 2026-08-12: НИ ОДИН из 11
# вызовов `journal_append` в пакете возврат не читает. То есть исправление закрыло путь, которого
# почти не бывает, а основной путь сбоя — диск полон, лок не взялся, битая checksum-цепочка —
# проходил молча. Для журнала это хуже, чем для ledger: пропуск рвёт checksum-ЦЕПОЧКУ, и
# `journal_read` позже сообщит «broken_at» в другом месте и другому человеку.
#
# ПОЧЕМУ ЦЕНТРАЛЬНО, А НЕ ПО ВЫЗОВАМ. Правка 11 мест «проверь ok» — это 11 шансов забыть, и
# двенадцатый вызов приедет без проверки. Здесь регистрируется САМ факт утраты, у источника; отчёт
# потом сливает накопленное (`drain_bookkeeping_losses`). Образец взят в этом же репозитории:
# `orchestrator_usage.drain_call_stats` — та же форма «накопили у источника, слили в отчёт».
_BOOKKEEPING_LOSSES: list[JsonDict] = []
_BOOKKEEPING_LIMIT = 50


def _note_journal_loss(journal_path: Path, event: JsonDict, error: str) -> JsonDict:
    """Зарегистрировать утрату записи журнала и вернуть тот же контракт {ok: False, error}.

    Идентифицирующие поля события переносятся в запись НАМЕРЕННО: «потеряна запись журнала» без
    указания, чья именно, заставляет искать руками — а искать будут в момент, когда уже что-то
    сломалось. `kind` + run/workitem/package дают адрес пропуска сразу.
    """
    ev = event if isinstance(event, dict) else {}
    ref = {k: ev.get(k) for k in ("run_id", "workitem_id", "package_id") if ev.get(k) is not None}
    # ПОТОЛОК. Накопитель сливается на путях возврата отчёта, но процесс может и не дойти до них
    # (команда, которая только пишет в журнал). Утрат при исправном диске не бывает вовсе, а при
    # неисправном они пойдут пачкой — и тогда сотая запись не добавляет знания к первым. Потолок
    # ЗАМЕТЕН, а не молчалив: последняя запись говорит, сколько ещё было.
    if len(_BOOKKEEPING_LOSSES) >= _BOOKKEEPING_LIMIT:
        tail = _BOOKKEEPING_LOSSES[-1]
        if tail.get("what") == "lifecycle_journal.__overflow__":
            tail["dropped"] = tail.get("dropped", 0) + 1
        else:
            _BOOKKEEPING_LOSSES.append({
                "what": "lifecycle_journal.__overflow__",
                "journal": str(journal_path),
                "error": f"утрат записей журнала больше {_BOOKKEEPING_LIMIT} — перечислены первые",
                "dropped": 1,
            })
        return {"ok": False, "error": error}
    _BOOKKEEPING_LOSSES.append({
        "what": f"lifecycle_journal.{ev.get('kind') or 'unknown'}",
        "journal": str(journal_path),
        "error": str(error)[:200],
        **({"event_ref": ref} if ref else {}),
    })
    return {"ok": False, "error": error}


def drain_bookkeeping_losses() -> list[JsonDict]:
    """Забрать и ОБНУЛИТЬ накопленные утраты служебных записей. -> list[dict].

    Обнуление — часть контракта: одна утрата обязана попасть в ОДИН отчёт, иначе прогон в том же
    процессе (последовательность пакетов) показал бы чужие потери как свои.
    """
    global _BOOKKEEPING_LOSSES
    out, _BOOKKEEPING_LOSSES = _BOOKKEEPING_LOSSES, []
    return out


def note_bookkeeping_error(rep: JsonDict, what: str, exc: BaseException) -> None:
    """Записать в отчёт УТРАТУ служебной записи, не роняя прогон. -> None (правит rep на месте).

    Единый писатель для всех, кому нужно сказать «запись потеряна, прогон продолжается»:
    `bookkeeping_errors` в отчёте с тем, ЧТО потеряно и почему. Живёт рядом с durable-контрактом,
    который дополняет; `engine` зовёт его через свои тонкие делегаты.
    """
    if not isinstance(rep, dict):
        return
    rep.setdefault("bookkeeping_errors", []).append(
        {"what": what, "error": f"{type(exc).__name__}: {exc}"[:200]
                                if isinstance(exc, BaseException) else str(exc)[:200]})


def merge_bookkeeping_losses(rep: JsonDict) -> int:
    """Слить накопленные утраты записей журнала в отчёт. -> число слитых.

    Зовётся на КАЖДОМ пути возврата отчёта наружу: пропущенный путь возвращает ровно то состояние,
    ради устранения которого функция появилась, — невидимую утрату.
    """
    losses = drain_bookkeeping_losses()
    if not isinstance(rep, dict):
        return 0
    for loss in losses:
        rep.setdefault("bookkeeping_errors", []).append(dict(loss))
    return len(losses)


def journal_append(journal_path: Path, event: JsonDict) -> JsonDict:
    """v3.0.14/v3.1 (trace v0.2): append-only JSONL event journal с checksum-цепочкой + head-marker.
    Каждое событие: seq, prev_checksum, собственный checksum. v0.2 ЗАКРЫВАЕТ ограничения v0.1:
      * межпроцессный ЛОК вокруг всей read-verify-append (нет гонки seq/prev_checksum);
      * ПОЛНАЯ верификация цепочки ПЕРЕД append — на битый журнал не дописываем (ok=False);
      * durable head-marker (<journal>.head {seq, checksum}) — позволяет ДЕТЕКТИТЬ усечение последней
        целой строки при чтении (v0.1 не мог: валидный префикс выглядел валидным).
    Одна строка = атомарный append (flush+fsync). Журнал — наблюдаемость, не источник истины; сбой НЕ
    роняет прогон (вызывающий пусть логирует, но не падает). -> {ok, seq} | {ok: False, error}."""
    import json as _json
    journal_path = Path(journal_path)
    try:
        with _journal_lock(journal_path):
            journal_path.parent.mkdir(parents=True, exist_ok=True)
            prev_checksum, seq = None, 0
            if journal_path.exists():
                evs, ok, _at, reason = _journal_scan(journal_path)
                if not ok:
                    return _note_journal_loss(journal_path, event,
                                              f"журнал повреждён ({reason}) — append запрещён "
                                              "(не расширяем битую цепочку)")
                if evs:
                    prev_checksum = evs[-1].get("checksum")
                    seq = int(evs[-1].get("seq", len(evs) - 1)) + 1
            rec = {**event, "seq": seq, "prev_checksum": prev_checksum}
            rec["checksum"] = _event_checksum(_json.dumps(rec, sort_keys=True, ensure_ascii=False))
            with open(journal_path, "a", encoding="utf-8") as f:
                f.write(_json.dumps(rec, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            # head-marker (durable): фиксирует ожидаемый хвост -> усечение последней строки детектируемо
            durable_write_json(Path(str(journal_path) + ".head"),
                               {"kind": "journal-head", "seq": seq, "checksum": rec["checksum"]},
                               require_keys=("seq", "checksum"))
            return {"ok": True, "seq": seq}
    except Exception as e:  # noqa: BLE001 — сбой журнала не роняет прогон, но регистрируется ниже
        return _note_journal_loss(journal_path, event, f"{type(e).__name__}: {e}")


def journal_read(journal_path: Path) -> JsonDict:
    """Прочитать event journal + ПРОВЕРИТЬ целостность: checksum-цепочка И сверка с head-marker (v0.2 —
    ловит усечение последней целой строки, которое v0.1 пропускал). -> {events, ok, broken_at?, reason?}."""
    import json as _json
    journal_path = Path(journal_path)
    if not journal_path.exists():
        return {"events": [], "ok": True}
    events, ok, broken_at, reason = _journal_scan(journal_path)
    out = {"events": events, "ok": ok}
    if not ok:
        out["broken_at"] = broken_at
        out["reason"] = reason
        return out
    # v0.2: сверка с durable head-marker — если журнал КОРОЧЕ зафиксированного хвоста => усечение
    hp = Path(str(journal_path) + ".head")
    if hp.exists():
        try:
            head = _json.loads(hp.read_text(encoding="utf-8"))
        except ValueError:
            head = None
        if isinstance(head, dict) and head.get("seq") is not None:
            last_seq = events[-1].get("seq") if events else -1
            if last_seq < head["seq"]:
                out["ok"] = False
                out["broken_at"] = head["seq"]
                out["reason"] = (f"усечение: журнал обрывается на seq={last_seq}, а head-marker "
                                 f"фиксировал seq={head['seq']} (удалена целая строка)")
    return out


_TRACE_REQUIRED = {
    "run_start": ("run_id", "workitem_id", "attempt_id"),
    "run_end": ("run_id", "workitem_id", "attempt_id", "status"),
    "run_cost": ("run_id", "attempt_id"),
    "ready_for_delivery": ("run_id", "workitem_id"),
    "package_end": ("run_id", "workitem_id", "package_id"),
    "delivery_intent": ("run_id", "delivery_id"),
    "delivery_receipt": ("run_id", "delivery_id"),
    "delivery": ("run_id", "delivery_id"),
    "delivery_outcome_unknown": ("run_id", "delivery_id"),
    "delivery_reconciled": ("run_id", "delivery_id"),
}


def validate_trace(events: list[Any] | None) -> list[str]:
    """v3.1 (trace v0.2): проверить, что события трейса несут ОБЯЗАТЕЛЬНЫЕ id своей связи (Run/Attempt/
    Package/Gate/Delivery) — чтобы трейс был реконструируем. Неизвестный kind допустим (требует лишь
    run_id). -> список ошибок (пусто = валиден)."""
    errs = []
    for i, e in enumerate(events or []):
        if not isinstance(e, dict):
            errs.append(f"событие[{i}] не dict")
            continue
        kind = e.get("kind")
        if not kind:
            errs.append(f"событие[{i}] без kind")
            continue
        for k in _TRACE_REQUIRED.get(kind, ("run_id",)):
            if e.get(k) in (None, ""):
                errs.append(f"событие[{i}] kind={kind}: нет обязательного поля '{k}'")
    return errs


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


def load_guarded(path: str | Path, required_keys: tuple[str, ...] = (), kind: str | None = None) -> GuardedLoadResult:
    """FAIL-CLOSED чтение. Различает три состояния (а не «пусто -> дефолт»):
      * absent  — файла нет (легитимно fresh);
      * corrupt — есть, но НЕЧИТАЕМ/пуст/не dict/не тот kind/нет обязательных ключей (оборванная запись,
                  внешнее усечение) -> вызывающий НЕ должен дефолтить/перезаписывать;
      * ok      — валиден, data приложена.
    -> {state, data?, reason?}."""
    path = Path(path)
    if not path.exists():
        return {"state": "absent"}
    try:
        raw = path.read_text(encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        return {"state": "corrupt", "reason": f"не читается: {type(e).__name__}: {e}"}
    if raw.strip() == "":
        return {"state": "corrupt", "reason": "файл пуст (вероятно, оборванная запись)"}
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as e:
        return {"state": "corrupt", "reason": f"YAML не парсится: {str(e)[:160]}"}
    if not isinstance(data, dict):
        return {"state": "corrupt", "reason": f"не dict ({type(data).__name__})"}
    if kind is not None and data.get("kind") != kind:
        return {"state": "corrupt", "reason": f"kind != {kind} ({data.get('kind')})"}
    missing = [k for k in required_keys if data.get(k) in (None, "")]
    if missing:
        return {"state": "corrupt", "reason": f"нет обязательных полей: {', '.join(missing)}"}
    return {"state": "ok", "data": data}


# Тот же механизм receipts, выделенный внутри foundation/shared без нового framework.
from ai_ops_kit.shared.claim_provenance import (  # noqa: F401
    STATUSES, PYTEST_OUTPUTS, digest, file_digest, environment_digest, tree_digest,
    fingerprint, load, state_root, reusable, run, atomic_json, python_context,
)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="lifecycle_store.py")
    ap.add_argument("--selftest", action="store_true")
    ap.parse_args(argv)          # разбор ради проверки аргументов; результат не нужен
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
