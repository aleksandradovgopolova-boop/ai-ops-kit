# #1434 — event-shaped fail-closed для required team_session

- Результат: повтор UserPromptSubmit после повреждённого required-подключения блокирует
  постановку (`decision: block`), а не отвечает формой Stop. SessionStart показывает
  причину в контексте; Stop и doctor сохраняют прежний fail-closed.
- Пути: `ai_ops_kit/cli/project_session.py` (`_hook_refuse`), целевые unit-тесты,
  fixture `docs/change-briefs/fixtures/1434-team-session-enforcement.yaml`, таблица
  приёмки в `docs/agent-guides/team-session-integration.md`.
- Инварианты: Stop не создаёт модельный цикл; UserPromptSubmit не fail-open через
  чужой wire shape; fixture ≠ живая приёмка двух аккаунтов.
- Failure modes: config-block → второй prompt; SessionStart на пустых hooks; doctor
  exit 1; здоровый prompt по-прежнему сохраняет pending.
- Доказательство: positive / fail-closed / side-effect в
  `tests/unit/test_team_session_enforcement.py` для Claude Code и Codex.
- Не входит: live Claude+Codex, два реальных аккаунта, trust UI, закрытие #1434.
