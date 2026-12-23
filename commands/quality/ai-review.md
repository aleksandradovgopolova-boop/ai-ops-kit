# Команда: ai-review

## Назначение

Запустить набор независимых review по риску изменения.

## Порядок выполнения

1. Всегда запустить Code Reviewer.
2. Подключить Security Reviewer для данных, доступов и интеграций.
3. Подключить Accessibility Reviewer для UI.
4. Подключить Performance Reviewer для критичных путей.
5. Объединить findings без потери приоритета.

Если diff меняет нативные AI-конфиги, учитывай адресный advisory-аудит из Integration Report
(процедура `commands/maintenance/ai-audit-agents.md`). Судья не вызывает shell и не повторяет
аудит неизменных файлов. Для остальных изменений Agnix не нужен.

## Результат

Сводный review verdict.

## Ограничения

- Соблюдать scope, evidence policy и human approvals.
