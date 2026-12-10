# Автономная разработка кита через Grok (единая очередь)

## Принцип

Одна очередь: **`planning/plan.yaml`**. Команда `./ai-ops next` — единственный способ выбрать
«что делать дальше». GitHub issues без отражения в плане не являются параллельной очередью.

Peer-runtime **Grok** (слэш-команды, правила) не требует `XAI_API_KEY` — как Claude Code / Codex.

## Dogfood на этом репозитории

1. В корне есть `.ai-ops.yaml` с `runtimes.configured: [grok]`.
2. После изменения workflow/шаблонов:

```bash
python3 -m ai_ops_kit.devtools.kit_grok_sync
```

3. Cloud Agent / Grok Build: цикл **next → работа → PR → CI → next** без ручного «продолжай»,
   пока план отдаёт готовую задачу.

## Чего это не заменяет

- Не ставит `.ai/managed/` (рекурсия кита в себя запрещена own-medicine).
- Не включает замороженный `autonomous-work-distribution` (отдельный исполнитель кита).
- Headless Codex app-server — другой рантайм; для автономии здесь — Grok peer-runtime.