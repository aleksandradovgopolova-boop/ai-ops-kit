# Ограниченный план отката без неизменных архивов — #1773

Результат: успешная штатная установка не оставляет prepared-задачу в installing из-за
дублирования неизменной истории резервных копий в plan.json. Реальное проявление:
snapshot 49 МБ + install_before 80 МБ + install_after 90 МБ превышали 128 MiB.

Затрагиваемые пути: prepared apply → полный intent/snapshot → installer → полный postflight
→ план отката → task CAS → installed runtime binding → canonical rollback. Восстановление
реального случая уже отдельно квалифицировано и выполнено, текущая работа исправляет apply.

Инварианты: полный исходный intent и original snapshot неизменны; _preserved перед CAS
использует полный исходный footprint. Только неизменённые backup-файлы не дублируются в плане
отката. Все nonbackup records и затронутые backup leaves сохраняются. LIMIT, schema/protocol,
Git/claims/binding/history и правила неизвестного исхода не меняются; один installer.

Failure modes: потеря изменённого backup; ослабление nonbackup guard; перекрывающий ancestor
footprint; конкурентная правка после installer; изменение reader/rollback формата.

Доказательство: реальный stock fixture с 60 MiB неизменным архивом; доказанный размер исходного
неуплотнённого плана сверх LIMIT; actual installed source change; committed/resume/rollback;
проверка исходных Git/task/backup bytes. Отдельная реальная конкурентная правка отказывает
до task CAS и сохраняется. Целевые регрессии, core smoke, ruff, независимое review и exact CI.

Не входит: увеличение лимита, новый формат/codec, новый CLI восстановления, release,
ещё одна установка в ИИ-Среду, модели или production.
