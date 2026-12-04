#!/usr/bin/env python3
"""Единый Git-вход: run/git возвращают strip-вывод и rc=124 при timeout.

raw_group сохраняет точный вывод, завершает собственную POSIX-группу и учитывает
ребёнка; timeout поднимает TimeoutExpired. История переноса — Change Brief #1434.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import signal
import subprocess
import sys
from pathlib import Path

GIT_TIMEOUT_DEFAULT = 90   # сек: обычные plumbing-команды завершаются мгновенно; потолок против зависаний


_EXIT_GRACE = 0.5   # сек: сколько ждать завершения ребёнка, ответившего на killpg ESRCH/EPERM


def _exited(process: subprocess.Popen[str]) -> bool:
    """Завершился ли ребёнок — с коротким ожиданием: на macOS EPERM приходит посреди выхода."""
    try:
        process.wait(timeout=_EXIT_GRACE)
    except subprocess.TimeoutExpired:
        return False
    return True


def _windows_job() -> tuple[ctypes.CDLL, int]:
    """Private non-inheritable job. Closing its last handle terminates every member."""
    if sys.platform != "win32":
        raise OSError("Windows Job Object requires Windows")
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                    ("flags", wintypes.DWORD), ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t),
                    ("max_processes", wintypes.DWORD), ("affinity", ctypes.c_size_t),
                    ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("basic", BasicLimits), ("io_counters", ctypes.c_uint64 * 6),
                    ("memory_limits", ctypes.c_size_t * 4)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    limits = ExtendedLimits()
    limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        error = ctypes.WinError(ctypes.get_last_error())
        kernel.CloseHandle(job)
        raise error
    return kernel, job


def _raw_windows(args: list[str], cwd: str | Path | None, timeout: float,
                 binary: bool) -> subprocess.CompletedProcess:
    """Assign a waiting launcher before it can spawn Git (including Git for Windows shims)."""
    if sys.platform != "win32":
        raise OSError("Windows Git launcher requires Windows")

    command = ["git", *args]
    kernel, job = _windows_job()
    closed = False
    try:
        process = subprocess.Popen([sys.executable, "-I", "-S", str(Path(__file__).resolve()),
                                    "--windows-job-git", *args],
                                   cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=not binary, encoding=None if binary else "utf-8")
        try:
            # The gated child is alive; acquire exactly the rights required for assignment.
            handle = kernel.OpenProcess(0x0100 | 0x0001, False, process.pid)  # SET_QUOTA | TERMINATE
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not kernel.AssignProcessToJobObject(job, handle):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                kernel.CloseHandle(handle)
            stdout, stderr = process.communicate(b"1" if binary else "1", timeout=timeout)
        finally:
            kernel.CloseHandle(job)
            closed = True
            process.kill()  # also removes the waiting launcher if assignment failed
            with process:
                process.wait()
    finally:
        if not closed:
            kernel.CloseHandle(job)
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def raw_group(args: list[str], *, cwd: str | Path | None = None,
              timeout: float = GIT_TIMEOUT_DEFAULT, binary: bool = False) -> subprocess.CompletedProcess:
    """Дословный вывод, конечное ожидание и cleanup собственной POSIX Git-группы."""
    if sys.platform == "win32":
        return _raw_windows(args, cwd, timeout, binary)
    with subprocess.Popen(["git", *args], cwd=cwd, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=not binary, start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                # Группы нет (ESRCH) — или, на macOS, лидер как раз завершается, и тогда ответ
                # EPERM (#1575, замер: сразу после него poll() ещё None, через миг — код выхода).
                # Оба допустимы только для ЗАВЕРШИВШЕГОСЯ ребёнка; иначе исходный TimeoutExpired
                # подменялся бы PermissionError. Живой ребёнок после короткого ожидания — отказ.
                if not _exited(process):
                    raise
            process.wait()
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def run(args: list[str], *, cwd: str | Path | None = None, timeout: int = GIT_TIMEOUT_DEFAULT,
        env: dict[str, str] | None = None) -> tuple[int, str, str]:
    """git <args...> (без подстановки `-C`) -> (returncode, stdout.strip(), stderr.strip()).

    Для форм, не сводимых к `git -C <root>`: `git clone <src> <dst>` и команды, задающие рабочий
    каталог через `cwd=`, а не `-C`. Таймаут по умолчанию тот же, что у `git`; при таймауте —
    (124, '', reason), а не блокировка."""
    try:
        r = subprocess.run(["git", *args], cwd=(str(cwd) if cwd is not None else None),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        return 124, "", f"git timeout {timeout}s: {' '.join(str(a) for a in args)[:120]}"
    return r.returncode, r.stdout.strip(), r.stderr.strip()


def git(root: str | Path, *args: str, timeout: int = GIT_TIMEOUT_DEFAULT,
        env: dict[str, str] | None = None) -> tuple[int, str, str]:
    """git -C <root> <args...> -> (returncode, stdout.strip(), stderr.strip()). Таймаут -> (124, '', reason)."""
    return run(["-C", str(root), *args], timeout=timeout, env=env)


def committed_changed_files(root: str | Path, sha: str) -> list[str]:
    """Пути коммита от первого родителя; -z сохраняет не-ASCII и переводы строк."""
    if not sha:
        return []
    rc, out, _ = git(root, "diff", "--name-only", "-z", f"{sha}~1", sha)
    if rc != 0:
        rc, out, _ = git(root, "show", "--name-only", "-z", "--pretty=format:", sha)
    if rc != 0:
        return []
    return [ln for ln in out.split("\0") if ln.strip()]


def resolve_base(root: str | Path, base_ref: str | None) -> dict:
    """Разрешение base-ветки. ТОЛЬКО ветка (локальная/origin), не tag/SHA.

    ПЕРЕЕХАЛА СЮДА 2026-09-10 из `engine/pipeline_git.py` (`_resolve_base`, приватная): её звали
    по приватному имени ЧЕРЕЗ границу пакета и engine (review), и lifecycle (active_work) — та же
    неявная связность, что описана у `committed_changed_files`. Резолвер базы — чистый git-запрос,
    его место рядом с остальными обёртками. `pipeline_git._resolve_base` оставлен алиасом для
    внутренних вызовов engine (K5-развязка engine<->lifecycle).

    Два режима:
    * base_ref=None -> AUTO: текущая ветка -> upstream (@{u}) -> remote default (origin/HEAD).
      Никакого хардкода 'main'. Порядок «текущая ветка первой» — F-014: работа продолжается с того
      места, где стоит пользователь. Не резолвится только detached HEAD без upstream/origin/HEAD.
    * base_ref задан -> EXPLICIT: обязана существовать (refs/heads/<ref> или origin/<ref>); иначе
      resolved=False (вызывающий обязан заблокировать прогон ДО модели — не выполнять от HEAD).
    -> {base_ref, base_sha, source, mode, resolved, reason}."""
    if git(root, "rev-parse", "--is-inside-work-tree")[0] != 0:
        return {"base_ref": base_ref, "resolved": False, "mode": "explicit" if base_ref else "auto",
                "reason": "не git-репозиторий"}
    if base_ref:   # EXPLICIT — строго ветка
        rc_l, sha_l, _ = git(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{base_ref}")
        if rc_l == 0 and (sha_l or "").strip():
            return {"base_ref": base_ref, "base_sha": sha_l.strip(), "source": "explicit-local",
                    "mode": "explicit", "resolved": True}
        rc_r, sha_r, _ = git(root, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{base_ref}")
        if rc_r == 0 and (sha_r or "").strip():
            return {"base_ref": base_ref, "base_sha": sha_r.strip(), "source": "explicit-remote",
                    "mode": "explicit", "resolved": True}
        return {"base_ref": base_ref, "resolved": False, "mode": "explicit",
                "reason": f"явная base '{base_ref}' не найдена ни локально (refs/heads), ни в origin"}
    # AUTO: текущая ветка -> upstream -> remote default (F-014: ветка пользователя первой).
    rc_c, cur, _ = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    cur = (cur or "").strip()
    if rc_c == 0 and cur and cur != "HEAD":      # 'HEAD' = detached: имя ветки не получено
        rc_h, head, _ = git(root, "rev-parse", "--verify", "--quiet", "HEAD")
        if rc_h == 0 and (head or "").strip():
            return {"base_ref": cur, "base_sha": head.strip(), "source": "current-branch",
                    "mode": "auto", "resolved": True}
    rc_u, up, _ = git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    if rc_u == 0 and (up or "").strip():
        ref = up.strip()
        rc_s, sha, _ = git(root, "rev-parse", "--verify", "--quiet", ref)
        if rc_s == 0 and (sha or "").strip():
            br = ref.split("origin/", 1)[1] if ref.startswith("origin/") else ref
            return {"base_ref": br, "base_sha": sha.strip(), "source": "upstream",
                    "mode": "auto", "resolved": True}
    rc_d, dref, _ = git(root, "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD")
    if rc_d == 0 and (dref or "").strip():
        rc_s, sha, _ = git(root, "rev-parse", "--verify", "--quiet", dref.strip())
        if rc_s == 0 and (sha or "").strip():
            br = dref.strip().split("refs/remotes/origin/", 1)[-1]
            return {"base_ref": br, "base_sha": sha.strip(), "source": "remote-default",
                    "mode": "auto", "resolved": True}
    # сюда попадаем только при detached HEAD без upstream и без origin/HEAD. Честный отказ:
    # 'HEAD' не ветка, а контракт резолвера требует именно ветку.
    if cur == "HEAD":
        return {"base_ref": None, "resolved": False, "mode": "auto",
                "reason": "detached HEAD без upstream и origin/HEAD — база не ветка; "
                          "переключись на ветку или задай --base <ветка>"}
    return {"base_ref": None, "resolved": False, "mode": "auto",
            "reason": "не удалось определить base автоматически (нет текущей ветки/upstream/remote-default)"}


def _windows_git(args: list[str]) -> Path:
    """Select Git from an absolute inherited PATH entry outside the working project."""
    cwd = Path.cwd().resolve()
    roots = [cwd]
    if args[:1] == ["-C"] and len(args) > 1:
        roots.append((cwd / args[1]).resolve())
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry.startswith('"') and entry.endswith('"'):
            entry = entry[1:-1]
        directory = Path(entry)
        if not directory.is_absolute() or any(directory.is_relative_to(root) for root in roots):
            continue
        try:
            candidate = (directory / "git.exe").resolve(strict=True)
            if candidate.is_file() and not any(candidate.is_relative_to(root) for root in roots):
                return candidate
        except (OSError, RuntimeError):
            continue
    raise FileNotFoundError("git.exe отсутствует в абсолютных каталогах PATH вне проекта")


def main(argv: list[str]) -> int:
    if argv[:1] == ["--windows-job-git"]:
        # EOF or a bad token means the parent never authorized this child to start Git.
        if sys.platform != "win32" or not (sys.flags.isolated and sys.flags.no_site):
            return 2
        if sys.stdin.buffer.read(1) != b"1":
            return 2
        try:
            executable = _windows_git(argv[1:])
        except OSError as exc:
            sys.stderr.buffer.write((str(exc) + "\n").encode("utf-8"))
            return 2
        return subprocess.call([str(executable), *argv[1:]], stdin=subprocess.DEVNULL)
    ap = argparse.ArgumentParser(prog="gitio.py")
    ap.add_argument("--selftest", action="store_true")
    ap.parse_args(argv)          # разбор ради проверки аргументов; результат не нужен
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
