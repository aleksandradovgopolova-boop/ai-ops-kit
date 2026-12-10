# Change Brief: Grok + Cursor dual path

**Что.** Path A: доставка communication-policy в `AGENTS.md` и `.cursor/rules/` при `cursor`/`grok` в child-конфиге. Path B: рантаймы `cursor`/`grok` с `generated-commands`, materialize в `.cursor/commands/`, провайдер `xai` и модель `grok-4-fast`.

**Зачем.** Владелец #1629: слой правил для внешних исполнителей; peer-runtime как Claude/Codex для Grok в Cursor.

**Проверяемо.** `tests/unit/test_cursor_grok_runtime.py`, `test_generate_runtime.py` (RUNTIMES), `validate_ai_first_*`, targeted pytest orchestrator resolution для `xai`.

**Границы.** Без квалификации live xAI; без смешивания `planning/plan.yaml` в этом PR.