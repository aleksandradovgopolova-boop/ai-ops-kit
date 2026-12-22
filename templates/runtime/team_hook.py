"""Доверенный вход hook. Ошибка обработки не отклоняет сообщение и не выдаёт приёмку."""
import contextlib
import io
import json
import sys
from pathlib import Path


class HookOutput(io.StringIO):
    def __init__(self, transport):
        super().__init__()
        self.transport = transport

    def reconfigure(self, **options):
        # entrypoint sets UTF-8 on the actual pipe, including Windows pipes.
        self.transport.reconfigure(**options)

    def write(self, text):
        if self.tell() + len(text) > 1024 * 1024:
            raise ValueError("hook response too large")
        return super().write(text)


def main():
    try:
        # Не публикуем частичный ответ, за которым может последовать исключение.
        # Watchdog отдельно пишет завершённый ответ прямо в fd 1 и вызывает os._exit.
        with HookOutput(sys.stdout) as buffered, contextlib.redirect_stdout(buffered):
            managed = Path(__file__).resolve().parents[2]
            if not (managed / "ai_ops_kit/__init__.py").is_file():
                raise ImportError("отсутствует проектная копия AI Ops")
            sys.path.insert(0, str(managed))
            from ai_ops_kit.cli.project_session import entrypoint
            try:
                result = entrypoint()
            except SystemExit as exit_status:
                result = exit_status.code
            if result:
                raise SystemExit(result)
            response = json.loads(buffered.getvalue())
            if not isinstance(response, dict):
                raise ValueError("invalid hook response")
    except (Exception, SystemExit) as exc:  # noqa: BLE001 — граница транспорта, не гейта или исполнения.
        response = {"systemMessage": f"AI Ops degraded ({type(exc).__name__}). "
                    "Продолжай уже разрешённую работу. Приёмка не подтверждена. "
                    "Если область занята другим исполнителем или исход автономной задачи неизвестен, "
                    "сначала сверь владельца этой области."}
    print(json.dumps(response))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
