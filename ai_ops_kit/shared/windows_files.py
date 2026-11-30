"""Windows session storage: pin directories and refuse reparse points before opening children."""
from __future__ import annotations

from collections.abc import Iterator
import contextlib
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import stat
import sys

# https://learn.microsoft.com/windows/win32/api/fileapi/nf-fileapi-createfilew
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
SHARE_READ = 1
CREATE_NEW, OPEN_EXISTING, OPEN_ALWAYS = 1, 3, 4
BACKUP_SEMANTICS = 0x02000000
OPEN_REPARSE_POINT = 0x00200000


@contextlib.contextmanager
def _open(path: Path, *, mode: str, creation: int, share: int = SHARE_READ,
          directory: bool = False) -> Iterator[int]:
    if sys.platform != "win32":
        raise OSError("Windows file sharing requires Win32")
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
def parents(path: Path, *, create: bool = False) -> Iterator[None]:
    """Deny delete/rename and writable handles to each ancestor while opening its children."""
    path = Path(path).absolute()
    if '..' in path.parts or any(':' in part or part.endswith((' ', '.')) or Path(part).is_reserved()
                                 for part in path.parts[1:]):
        raise ValueError("unsafe Windows session path")
    with contextlib.ExitStack() as stack:
        for parent in reversed(path.parents):
            if create and parent != Path(path.anchor):
                parent.mkdir(exist_ok=True)
            stack.enter_context(_open(parent, mode="rb", creation=OPEN_EXISTING, directory=True))
        yield


@contextlib.contextmanager
def lock(path: Path, *, exclusive: bool, busy: str) -> Iterator[None]:
    with parents(path, create=True):
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(_open(path, mode="rb", creation=OPEN_ALWAYS,
                                          share=0 if exclusive else SHARE_READ))
            except OSError as exc:
                if getattr(exc, "winerror", None) == 32:  # ERROR_SHARING_VIOLATION
                    raise ValueError(busy) from None
                raise
            yield


def read_file(path: Path, limit: int) -> bytes:
    with parents(path), _open(path, mode="rb", creation=OPEN_EXISTING) as fd:
        if os.fstat(fd).st_size > limit:
            raise ValueError("session file exceeds expected size")
        with os.fdopen(os.dup(fd), "rb") as stream:
            return stream.read(limit + 1)


def create_batch(root: Path, payloads: dict[str, bytes], created: list[str]) -> None:
    """Preflight before first write; CREATE_NEW can never replace a concurrent winner."""
    for name, payload in payloads.items():
        try:
            old = read_file(root / name, len(payload))
        except FileNotFoundError:
            continue
        if old != payload:
            raise ValueError(f"conflicting saved goal artifact: {name}")
    for name, payload in payloads.items():
        path = root / name
        with parents(path, create=True):
            try:
                with _open(path, mode="r+b", creation=CREATE_NEW, share=0) as fd:
                    created.append(name)
                    with os.fdopen(os.dup(fd), "wb") as stream:
                        stream.write(payload)
                        stream.flush()
                        os.fsync(stream.fileno())
            except FileExistsError:
                pass
            if read_file(path, len(payload)) != payload:
                raise ValueError(f"create-only artifact readback mismatch: {name}")
