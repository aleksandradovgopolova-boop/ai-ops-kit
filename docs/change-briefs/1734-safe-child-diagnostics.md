# Безопасная причина отказа проверки установки — #1734

Результат: validate и update-report сохраняют настоящий exit и ограниченную причину расхождения managed с внешним источником, не публикуя значения конфигурации.
Пути: только уменьшающийся module-size baseline (managed_state ниже700, asset_ops700), parent CLI entrypoint печати, child validator, run_validators и renderer установщика; внутренний протокол в существующем shared-домене. Перенос небольшого subprocess-wrapper нужен потому, что оба installer-хаба уже на потолке размера; пороги не увеличиваем.
Инварианты: тот же source/argv/PYTHONPATH, один запуск; status только по returncode; release_drift и прочие проверки сохраняются; неизвестный вывод не публикуется и не становится PASS.
Протокол: opt-in env только для child-валидатора; один bounded JSON с точными ключами, enum и числом. Legacy игнорирует env; его plaintext скрывается без повторного запуска. У остальных валидаторов флаг удаляется из окружения. Это диагностика, не доверенное доказательство безопасности произвольного кода.
Failure modes: legacy/malformed/oversize/unknown output; секрет в stdout/stderr/JSON extras; исключение validator; неоднозначность нескольких причин; нарушение прежнего source selection.
Доказательство: реальный subprocess с расхождением и однократным исполнением; negative протокол; sentinel-секреты отсутствуют в консоли и сериализованном report; исходные конфиги/checksums неизменны; существующий source-selection тест сохранён.
Не входит: источник квалификационной установки, новые trust/security настройки, scope replan, модели, child install, подробная диагностика всех legacy-валидаторов.

Проводка: cmd_validate вызывает _print_validator_results родительского CLI; тот реально импортирует и печатает принятый render. Это штатный вход в новый publisher, а не фиктивный импорт ради достижимости. Новые CLI intent или исключения reachability не добавляются.
