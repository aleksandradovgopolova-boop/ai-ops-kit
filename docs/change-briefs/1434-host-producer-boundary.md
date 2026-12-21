# #1434: явная граница producer-а модельных квитанций

**Результат:** native host_actions явно показывает отсутствие штатного producer-а и владельца интеграционного блокера; не предлагает новый model-call как способ создать свидетельство.
**Пути:** registry/runtimes.yaml → specialist_route → host_actions model_jobs/integration_blockers; обычный native dispatcher, существующий внешний receipt/human путь и Stop-продолжение; безопасный progress_checkpoint argv из сохранённого resume той же сессии (только обнаружение, без исполнения).
**Инварианты:** все прежние проверки receipt/identity/scope/attack bytes, NO_SELF_REVIEW, request/base/claim и статусы приёмки сохраняются. Registry — источник декларации, отсутствие/ошибка декларации остаётсяunknown.
**Сбои:** false supported из registry; missing receipt принят за доступный native запуск; unusable receipt принят за missing; сломан existing external valid receipt; лишний I/O/side effects обычного review.
**Доказательство:** реальные registry reads и caller path на synthetic fixtures; valid existing receipt продолжает inspect, missing/unusable не становятсяpass; task/files/inputs и provider calls не меняются, обычная очередь сохраняется.
**Не входит:** producer/privileged service, изменение trust/permissions, новые модельные вызовы, положительные реальные receipt, child update и UI-policy/critical overrides.
