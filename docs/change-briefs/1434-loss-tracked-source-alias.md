# #1434 — захват утраты при штатной ссылке исходников

Дата: 11.12.2026. Бриф написан до нового кода. Реальный capture ИИ-Среды на
stock source65ff0f3b вернул отказ до snapshot/journal: отслеживаемая Git ссылка
`.ai/project/context/product/ProductVision.md` указывает на обычный отслеживаемый
`docs/product/PRODUCT_VISION.md` внутри проекта. Удалять или исключать ссылку нельзя.

**Результат:** явный захват учитывает такой alias как данные вместе с отпечатком
внутренней цели; прежняя утраченная задача не становится принятой.

**Затрагиваемые пути:** source inventory текущего checkout и сохранившихся старых
исходников → capture/CAS → apply/reconcile → ongoing old-source validation;
общие config/admin/runtime/claim/index fingerprint и обычные Windows пути неизменны.

**Инварианты:** допускается только mode120000 из stage0 Git и относительная ссылка
на stage0 обычный отслеживаемый файл того же root; владельцы, ограничение размера,
no-follow родители, стабильность link/target и полный CAS сохраняются. Generic
fingerprint не получает поддержку ссылок. Никаких исключений имён, пропуска путей,
восстановления утраченного payload, policy/permission/limit изменений и моделей.

**Failure modes:** внешний/абсолютный/неотслеживаемый/висячий/цепочечный target;
подмена ссылки или родителя во время чтения; foreign/hardlink/oversize цель;
изменение alias/target после capture; неподдерживаемые config/runtime ссылки.

**Доказательство:** красная репродукция штатного Git mode120000 alias, positive
capture/apply с полным учётом alias/target и side-effect proof; отрицательные
настоящие FS подмены и CAS, включая отсутствие journal после отказа; relevant
loss/recovery/read-boundary регрессии, macOS и Git без глобальной идентичности,
линтер/слои/согласованность и штатный замер поставки без повышения потолков.

**Не входит:** actual capture/apply/intake в рабочем child, installer, публикация,
release/deploy, продуктовый код, live модели и чужие Git/runtime/claim записи.
