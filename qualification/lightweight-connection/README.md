# Полный след локального подключения

[Решение](https://github.com/aleksandradovgopolova-boop/ai-ops-kit/blob/aaa5e1ef81f10aaaad2f6ba268f2b44c70178bed/docs/research/lightweight-connection/README.md), [measurements.json](measurements.json). Срез e01c23ff, macOS/Python 3.12.16, 16.12.2026. Это прямые CLI-пробы на новых synthetic Git-проектах, не испытание первого пользователя.

В каждом проекте: tracked README/app.py/owner `.gitignore`, ignored owner-cache witness; отдельный Git config/пустой template. Из child environment убраны ambient Git overrides, PYTHONPATH/PYTHONHOME, CODEX_HOME; выставлены PYTHONDONTWRITEBYTECODE, GIT_OPTIONAL_LOCKS=0, GIT_CONFIG_NOSYSTEM=1 и task-local пустой GIT_CONFIG_GLOBAL. Родительская среда не менялась. GIT_ALLOW_PROTOCOL=file исключал Git-сеть; общей сетевой изоляции процесса эксперимент не доказывает.

Порядок повторения в **новом одноразовом Git-проекте**, готовый Python 3.12+/PyYAML и закреплённый checkout:

1. Сохранить независимую опись types/modes/SHA256 всех путей проекта, включая `.git`; создать app.py и ignored контрольный файл. Зафиксировать исходный commit/index/config/refs/logs.
2. Для отдельного проекта без Kit вызвать внешний `installer/ai_ops.py audit architecture --json`. rc=0, kind ArchitectureBaseline; сравнить опись. Это не отчёт о требованиях. Регрессии в `tests/unit/test_installer_entrypoint.py` повторяют вызов на Windows/POSIX, а также no-Git и внешний witness.
3. Для каждого **нового** проекта отдельно запустить `init .`, выбрав AI_OPS_INSTALL_PROFILE=minimal либо full только в child environment. Не подменять это запуском setup: тот добавит другие стадии. Считать `git ls-files --cached --others --exclude-standard -z`, physical дерево, managed/generated/runtime, Git-private `.git/ai-ops`, workflows и pyc отдельно. Три исходных tracked файла вычесть из добавленного footprint.
4. Для minimal вызвать `sh ./ai-ops plan`: ожидается rc=2 с предложением full, без traceback и записи. Эта shell-проба выполнена на macOS, не на Windows.
5. В том же synthetic проекте выполнить прямой `update --in-place --allow-untagged` из закреплённого source checkout. Это локальный same-version тест, не пользовательская рекомендация и не загрузка/релиз. Ещё раз измерить все категории, включая backup.
6. Сохранить полную опись, вызвать `uninstall`, доказать отсутствие изменений, получить digest; затем `uninstall --apply --quiescent-window --plan-sha256 <digest>`. Runtime/задачи здесь отсутствуют. Сравнить исходные owner-данные и Git identity, отдельно записать ожидаемый сохранённый merge-driver config и оставшуюся историю/документы. Проверить Git-видимость backup — обнаруженная #1767, а не чистый remove PASS.

Bytes — размер содержимого файлов, ссылки считаются по target bytes; размер блоков FS, inode/ctime/mtime не входят. Physical-перепись исключает только `.git`, Git-private Kit-учёт приведён отдельно. Суммы managed/runtime/generated — категории внутри дерева, их нельзя ещё раз прибавлять к physical total. Git-visible объединяет tracked и неигнорируемые пути без дублей.

Отличие `.git/config` после uninstall учитывается отдельно: публичный контракт сохраняет общие Git-настройки. Это не основание объявлять restore всего Git. Подробные описи и ожидаемая разница сохранены; история и Git-настройки рабочего репозитория не менялись.

SHA256 всех исходников, влияющих на пробы, включены в JSON и совпали с названным commit. stdout/stderr хэшированы, подробные описи/логи сохранены приватно; в JSON нет абсолютных путей владельца. Времена одного прогретого вызова, отсутствие live моделей и повтор тёплого init не оценивают токены/first-value/cold download. Windows lifecycle, внешний общий cache и межверсионный rollback здесь не исполнялись.
