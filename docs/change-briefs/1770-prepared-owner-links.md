# Обновление подготовленной задачи с owner-ссылками — #1770

Результат: текущую подготовленную задачу можно обновить штатным установщиком, не удаляя
ссылку ProductVision и соседнее рабочее дерево Claude. Реальный отказ capture зафиксирован
до запуска установщика; отдельный read-only probe опубликованного 4.19.1 совместим.

Затрагиваемые пути: product fingerprint pending/prepared capture → повторная сверка →
prepared probe входящего footprint → install → postflight → rollback; общая выборка путей
product fingerprint/source binding исключает только untracked host worktrees, включая
случай отсутствующего owner ignore. Tracked paths не исключаются. Чтение committed
runtime binding остаётся совместимым с опубликованной версией.

Инварианты: только leaf-ссылка продукта читается как непрозрачная строка target + тип + mode;
родители без ссылок, цель не читается. `store.read` и install/protected inventory остаются
строгими. Все Git refs/index/config/claims, исходная task.binding, история и CAS сохраняются.
Только `.claude/worktrees` исключается из install snapshot как host-owned область; входящий
footprint, пересекающий её в любую сторону, отказывает до intent. Tracked product paths
внутри неё не исключаются из product fingerprint.

Failure modes: смена target/type ссылки; ссылка в родителе; попытка установить в чужой
worktree; изменение Git/task после capture; installer сбой с неизвестным исходом.

Доказательство: positive capture с реальными symlinks, реальная замена ссылки перед CAS,
отказ при parent link/footprint overlap, строгий install reader, apply/rollback штатного
installer с неизменным old source и отдельным outside witness. Целевые регрессии, core smoke,
ruff, независимое review и обязательный exact-head CI перед merge.

Координация: старая локальная claim `fix-1434-native-review-context` пересекает файлы;
открытого PR этой ветки сейчас нет. Новая работа касается только IO-границы снимка,
не меняет контекст/происхождение ревью и ведётся в отдельном checkout.

Не входит: acceptance/security #1434, новые модели, ручные правки `.ai/managed`, удаление
owner aliases/других checkout, исключение Git refs, новый релиз или production.
