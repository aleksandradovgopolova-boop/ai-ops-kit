"""Общие примитивы экстракторов поверхностей: записи по контракту схемы + разделяемые хелперы разбора.

Здесь лежит то, что нужно НЕСКОЛЬКИМ стекам сразу, чтобы одна реализация служила всем и не плодились
дубли:
  * `Surface` / `ParsedFile` — записи контракта схемы реестра фич и разобранный исходник дочки;
  * `_is_str_literal` — строковый ЛИТЕРАЛ (граница `verified`: значение взято из исходника буквально);
  * `_imports_module` — файл действительно импортирует модуль (сужает экстракторы к своему стеку).

Стек-специфичные хелперы (пути/имена конкретного фреймворка, конструкторы записей одного вида) живут
рядом со своим экстрактором, а не здесь — общим считается только то, что пересекает границы стеков.
Модуль читает лишь stdlib и не тянет ничего из ai_ops_kit — он в слое `checks` (primitives).
"""
from __future__ import annotations

import ast
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Surface:
    """Одна запись поверхности по контракту схемы реестра фич.

    Поля ровно те, что требует `surface` в схеме: kind ∈ {route,cli,screen,api};
    ref = "file:line" или "file:line|symbol"; confidence ∈ {verified,inferred}; extractor — id
    экстрактора, породившего запись (из surface-extractors.yaml).
    """
    kind: str
    ref: str
    confidence: str
    extractor: str

    def as_record(self) -> dict:
        """Плоский dict строго по схеме surface (без лишних ключей)."""
        return {"kind": self.kind, "ref": self.ref,
                "confidence": self.confidence, "extractor": self.extractor}


@dataclass(frozen=True)
class ParsedFile:
    """Разобранный исходник дочки, передаваемый экстрактору.

    Несёт и СЫРОЙ текст, и AST. AST-экстрактор (`needs_ast=True`) читает `tree` — ядро гарантирует,
    что дерево разобрано (иначе экстрактор не вызывается). Текстовый экстрактор (`needs_ast=False`,
    напр. console_scripts из TOML/INI, которые не парсятся `ast`) читает `source`. Так добавление
    не-Python стека остаётся «функция + запись», а не форком обхода.
    """
    rel_path: str            # путь относительно корня дочки, posix (идёт в ref как "file")
    source: str              # сырой текст исходника (для текстовых экстракторов)
    tree: ast.AST | None     # AST исходника (None, если файл не Python или не разобрался)


def _is_str_literal(node: ast.expr) -> bool:
    """Узел — строковый ЛИТЕРАЛ (не f-строка, не переменная, не конкатенация)."""
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _imports_module(tree: ast.AST, modname: str) -> bool:
    """Файл импортирует модуль modname (`import modname[.x]` или `from modname[.x] import ...`).

    Экстракторы argparse/click/веб-фреймворков сужены этим условием: `.add_parser(...)`/`@x.command()`,
    `path(...)`/`router.register(...)`/`app.add_get(...)` доказывают поверхность лишь в файле, который
    действительно тянет соответствующий модуль. Без этого атрибут/вызов с тем же именем в чужом коде
    дал бы ложный verified — прямой запрет инварианта честной силы.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == modname or alias.name.startswith(modname + "."):
                    return True
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod == modname or mod.startswith(modname + "."):
                return True
    return False


def _lineno(source: str, pos: int) -> int:
    """Номер строки (1-базный) позиции pos в source — по числу переводов строки до неё."""
    return source.count("\n", 0, pos) + 1


def _join_route_path(*parts: str) -> str:
    """Склеить URL-сегменты, не нормализуя внутренние слэши и остальной текст."""
    segs = [s.strip("/") for s in parts if s and s.strip("/")]
    return "/" + "/".join(segs) if segs else "/"


def _matching_brace(text: str, open_idx: int) -> int:
    """Индекс `}` в паре к `{` на позиции open_idx, либо -1 (пары нет — обрыв файла).

    Разделяемый примитив текстовых экстракторов формальных грамматик с блоками `{…}`
    (GraphQL SDL, .proto): строки/комментарии к моменту вызова уже замаскированы, так что
    `{`/`}` внутри них не считаются.
    """
    depth = 0
    for k in range(open_idx, len(text)):
        c = text[k]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _mask_quoted_string(src: str, out: list[str], start: int, multiline: bool) -> int:
    """Затереть строку и вернуть позицию после неё (или на необработанном переводе строки)."""
    quote = src[start]
    out[start] = " "
    i, n = start + 1, len(src)
    # В TS сохраняем даже экранированный перевод строки; proto/SDL его затирали.
    escape_mask = {"\n": "\n" if multiline else " "}
    while i < n:
        ch = src[i]
        if ch == quote:
            out[i] = " "
            return i + 1
        if ch == "\n" and not multiline:
            break
        if ch == "\\" and i + 1 < n:
            out[i] = " "
            i += 1
            out[i] = escape_mask.get(src[i], " ")
        elif ch != "\n":
            out[i] = " "
        i += 1
    return i


def _mask_text_noise(src: str, *, line_comment: str, block: tuple[str, str],
                     quotes: str, multiline: bool = False) -> str:
    """Затереть комментарии и строки указанного диалекта, сохраняя индексы исходника."""
    out = list(src)
    opener, closer = block
    i, n = 0, len(src)
    while i < n:
        if src.startswith(line_comment, i):
            end = src.find("\n", i)
        elif src.startswith(opener, i):
            end = src.find(closer, i + len(opener))
            if end >= 0:
                end += len(closer)
        elif src[i] in quotes:
            i = _mask_quoted_string(src, out, i, multiline)
            continue
        else:
            i += 1
            continue
        end = n if end < 0 else end
        for j in range(i, end):
            if src[j] != "\n":
                out[j] = " "
        i = end
    return "".join(out)


def _load_spec(parsed: ParsedFile, yaml_module) -> object | None:
    """Строгий JSON по расширению .json, иначе safe_load при наличии YAML-парсера.

    Любой сбой разбора означает пропуск спеки, не падение скана. YAML импортируют
    только экстракторы спек, остальные стеки остаются на stdlib.
    """
    rel = parsed.rel_path.lower()
    try:
        if rel.endswith(".json"):
            return json.loads(parsed.source)
        if yaml_module is not None:
            return yaml_module.safe_load(parsed.source)
        return None
    except Exception:  # noqa: BLE001 — сбой разбора = пропуск, не падение
        return None


def _key_line(lines: list, key: str, start: int) -> int:
    """0-базная строка с ключом YAML/JSON начиная со start; -1, если не найдена.

    Разбор спеки не несёт номеров строк: ищем первый очищенный префикс
    `key:` или ключ в кавычках (не совпадает с `keyById:`).
    """
    prefixes = (key + ":", '"' + key + '"', "'" + key + "'")
    for idx in range(start, len(lines)):
        if lines[idx].strip().startswith(prefixes):
            return idx
    return -1
