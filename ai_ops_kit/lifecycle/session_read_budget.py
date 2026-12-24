"""Общий бюджет чтения hook без зависимостей от durable storage и Git."""
from __future__ import annotations

import contextlib
import contextvars
import signal
import threading
import time


_read_deadline = contextvars.ContextVar("hook_read_deadline", default=None)
_reading = contextvars.ContextVar("hook_reading", default=False)
_read_timeout_action = contextvars.ContextVar("hook_read_timeout_action", default=None)


class HookReadInterrupted(BaseException):
    """Не превращать deadline/cancel в пойманную ошибку binding и запись blocked."""


@contextlib.contextmanager
def hook_read_budget(seconds, *, on_blocked_read=None):
    token = _read_deadline.set(time.monotonic() + seconds)
    action = _read_timeout_action.set(on_blocked_read)
    try:
        yield
    finally:
        _read_timeout_action.reset(action)
        _read_deadline.reset(token)


@contextlib.contextmanager
def reading():
    """Прерываемая read-only фаза; никогда не оборачивать durable mutation."""
    deadline = _read_deadline.get()
    if deadline is None or _reading.get():
        yield
        return
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise HookReadInterrupted("истёк общий бюджет чтения hook")
    if not all(hasattr(signal, name) for name in ("getitimer", "setitimer", "ITIMER_REAL", "SIGALRM")):
        # Windows cannot interrupt a blocked pipe/file read with a Python signal.
        # Only the CLI owns the process and may terminate it. Disarm and join
        # before returning control to code that can commit durable state.
        abort = _read_timeout_action.get()
        if abort is None:
            raise HookReadInterrupted("таймаут чтения требует отдельного процесса hook")
        watchdog = threading.Timer(remaining, abort)
        watchdog.daemon = True
        watchdog.start()
        token = _reading.set(True)
        try:
            yield
            if time.monotonic() >= deadline:
                raise HookReadInterrupted("истёк общий бюджет чтения hook")
        finally:
            watchdog.cancel()
            watchdog.join()
            _reading.reset(token)
        return
    if signal.getitimer(signal.ITIMER_REAL) != (0.0, 0.0):
        raise HookReadInterrupted("таймер чтения hook уже занят")
    def interrupt(signum, frame):
        raise HookReadInterrupted("чтение hook отменено" if signum == signal.SIGTERM
                                  else "истёк общий бюджет чтения hook")
    alarm = signal.signal(signal.SIGALRM, interrupt)
    termination = signal.signal(signal.SIGTERM, interrupt)
    token = _reading.set(True)
    try:
        signal.setitimer(signal.ITIMER_REAL, remaining)
        yield
        if time.monotonic() >= deadline:
            raise HookReadInterrupted("истёк общий бюджет чтения hook")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        _reading.reset(token)
        signal.signal(signal.SIGALRM, alarm)
        signal.signal(signal.SIGTERM, termination)
