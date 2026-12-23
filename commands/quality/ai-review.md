# Команда: ai-review

## Назначение

Запустить набор независимых review по риску изменения.

## Порядок выполнения

1. Всегда запустить Code Reviewer.
2. Подключить Security Reviewer для данных, доступов и интеграций.
3. Подключить Accessibility Reviewer для UI.
4. Подключить Performance Reviewer для критичных путей.
5. Объединить findings без потери приоритета.

Если diff меняет нативные AI-конфиги, используй только адресный advisory-аудит из
`commands/maintenance/ai-audit-agents.md` (при наличии проверенной версии Agnix).
Не повторяй уже выполненный аудит неизменных файлов; для остальных изменений Agnix не нужен.

## Результат

Сводный review verdict.

## Ограничения

- Соблюдать scope, evidence policy и human approvals.
