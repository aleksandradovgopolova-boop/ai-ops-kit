# Живая квалификация провайдера xAI (grok-4-fast)

Срез после merge Grok/Cursor peer-runtime (#1701): проводка `make_provider("xai")` объявлена в
реестре, но **живой** round-trip к `api.x.ai` не входит в PR-контур CI (нужен `XAI_API_KEY` и сеть).

## Что считается «пройдено»

1. Офлайн-регрессии из `bundle.json` зелёные на каждом PR.
2. Владелец или агент с ключом выполняет smoke и сохраняет отчёт (без секретов в git):

```bash
export XAI_API_KEY=...   # не коммитить, не писать в issue/PR
python3 -m ai_ops_kit.devtools.xai_live_smoke --record \
  qualification/xai-provider-live-2026-12-10/live-report.json
```

Успех: код выхода `0`, в отчёте `status: ok`, непустой `response_preview`, `latency_ms` записана.

Альтернатива для pytest:

```bash
python3 -m pytest tests/live/test_xai_provider.py -v -m live
```

## Границы

- Не заменяет полный orchestrator/workflow прогон — только минимальный chat completion.
- Не доказывает SLA, стоимость на объёме и поведение tool-loop Cursor/Grok Build.
- Отчёт с живым ответом в репозиторий **не** коммитится, если он может содержать PII; шаблон —
  `report.template.json`, фактический файл — локально или в закрытом evidence.