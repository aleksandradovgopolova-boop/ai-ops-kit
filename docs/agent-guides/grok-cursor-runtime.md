# Grok и Cursor как peer-runtime кита

Два дополняющих пути (можно включить оба):

| Путь | Что даёт | Включение |
|------|-----------|-----------|
| **A — Cursor layer** | Политика общения в `AGENTS.md`, правило `.cursor/rules/ai-ops-kit.mdc` | `runtimes.configured: [cursor]` или `[grok]` |
| **B — generated-commands** | Слэш-команды workflow в `.cursor/commands/` (как у Claude Code, но для Cursor) | `cursor` и/или `grok` в `runtimes.configured` + `./ai-ops update` |
| **B — провайдер xAI** | Живой orchestrator `--provider xai` | `providers.configured` + `XAI_API_KEY` |

## Пример `.ai-ops.yaml`

```yaml
runtimes:
  default: cursor
  configured: [claude-code, codex, cursor, grok, generic-orchestrator]
providers:
  default: anthropic
  configured:
    - {id: anthropic, credentials_ref: "env:ANTHROPIC_API_KEY"}
    - {id: xai, credentials_ref: "env:XAI_API_KEY"}
  fallback_chain: [anthropic, xai]
```

После правки: `./ai-ops update` — перегенерируются `.ai/generated/{cursor,grok}/commands/` и
скопируются в `.cursor/commands/`, обновятся AGENTS.md и правило Cursor.

## Отличие `cursor` и `grok`

- **`cursor`** — любой агент Cursor; `default_provider` в реестре — anthropic (типичный стек IDE).
- **`grok`** — тот же формат команд, но `default_provider: xai` для маршрутизации orchestrator и
  документации; удобно, если основная модель — Grok.

Генератор: `ai_ops_kit/shared/generate_runtime.py` (профили `cursor` / `grok`).
Установка: `installer/delivery_ops.py` → `materialize_runtime`.

## Orchestrator

```bash
export XAI_API_KEY=...
./ai-ops run --workflow QUICK --provider xai --model grok-4-fast --execute
```

Модели и endpoint: `registry/models.yaml`, `registry/providers.yaml`, код — `OPENAI_COMPATIBLE_VENDORS["xai"]`.

## Живая квалификация xAI (вне PR CI)

Минимальный round-trip к `api.x.ai` не гоняется в обычном CI — нужен `XAI_API_KEY` и сеть.
Пакет сценария и трассировка к регрессиям: `qualification/xai-provider-live-2026-12-10/`.

```bash
export XAI_API_KEY=...   # не коммитить
python3 -m ai_ops_kit.devtools.xai_live_smoke --record qualification/xai-provider-live-2026-12-10/live-report.json
# или
python3 -m pytest tests/live/test_xai_provider.py -v -m live
```

Без ключа smoke завершается с кодом `2` и явным сообщением; unit-тесты мокируют провайдер.

## Ограничения

- Native Cursor/Grok Build **не** исполняет гейты кита автоматически — enforcement остаётся за
  `./ai-ops run` или за дисциплиной по слэш-командам.
- Живой API xAI в реестре объявлен; отчёт с реальным ответом храните локально или в закрытом evidence.