#!/usr/bin/env python3
"""Запуск процесса во владении вызывающего: он и его потомки завершаются вместе.

POSIX — собственная сессия (`start_new_session`), завершение группы остаётся за вызывающим
(`os.killpg`). На Windows `os.killpg` нет, а `start_new_session` игнорируется: уборка за
успешно отработавшим процессом падала `AttributeError`, и задача считалась неподтверждённой.
Здесь Windows-ветка: процесс создаётся приостановленным, кладётся в приватный Job Object с
KILL_ON_JOB_CLOSE (тот же, что у `gitio.raw_group`) и только потом возобновляется — потомки
не успевают родиться вне job. `WindowsJob.terminate()` закрывает job, и ОС завершает всех
участников.
"""
from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
from collections.abc import Sequence
from typing import Any

from ai_ops_kit.shared import gitio

_CREATE_SUSPENDED = 0x00000004
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_SUSPEND_RESUME = 0x0800


class WindowsJob:
    """Владение Windows-процессом и его потомками до `terminate()`.

    Если ОС не дала job (создание или назначение отказали), `contained` — False, а `terminate()`
    завершает хотя бы сам процесс: запуск не должен падать из-за инфраструктуры уборки.
    """

    def __init__(self, process: subprocess.Popen[Any]) -> None:
        self.process = process
        self._kernel: Any = None
        self._job: int = 0

    @property
    def contained(self) -> bool:
        return bool(self._job)

    def _adopt_and_resume(self) -> None:
        if sys.platform != "win32":
            raise OSError("Windows Job Object requires Windows")
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
        ntdll.NtResumeProcess.restype = ctypes.c_long
        handle = kernel.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE | _PROCESS_SUSPEND_RESUME,
                                    False, self.process.pid)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            job_kernel: Any = None
            job = 0
            try:
                job_kernel, job = gitio._windows_job()
            except OSError as exc:
                # Без job запуск продолжается: terminate() завершит хотя бы сам процесс.
                logging.getLogger(__name__).warning("Windows Job Object недоступен (%s); потомки "
                                                    "процесса pid=%s не будут завершены", exc,
                                                    self.process.pid)
            if job and not job_kernel.AssignProcessToJobObject(job, handle):
                job_kernel.CloseHandle(job)
                job_kernel, job = None, 0
            self._kernel, self._job = job_kernel, job
            status = ntdll.NtResumeProcess(handle)
            if status != 0:
                raise OSError(f"NtResumeProcess: NTSTATUS {status & 0xFFFFFFFF:#010x}")
        finally:
            kernel.CloseHandle(handle)

    def terminate(self) -> None:
        """Завершить процесс и его потомков. Повторный вызов и уже завершённый процесс — не ошибка."""
        if self._job:
            job, self._job = self._job, 0
            self._kernel.CloseHandle(job)  # KILL_ON_JOB_CLOSE: ОС завершает всех участников job
        elif self.process.poll() is None:
            self.process.kill()


def spawn(command: Sequence[Any], **kwargs: Any) -> tuple[subprocess.Popen[Any], WindowsJob | None]:
    """Popen в собственной группе. Второй элемент — Windows-владелец; на POSIX — None (killpg)."""
    if sys.platform != "win32":
        return subprocess.Popen(command, start_new_session=True, **kwargs), None
    flags = kwargs.pop("creationflags", 0) | _CREATE_SUSPENDED
    process = subprocess.Popen(command, creationflags=flags, **kwargs)
    owner = WindowsJob(process)
    try:
        owner._adopt_and_resume()
    except BaseException:
        # Не оставляем навсегда приостановленный процесс: он держал бы файлы и pipe.
        owner.terminate()
        process.kill()
        process.wait()
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        raise
    return process, owner
