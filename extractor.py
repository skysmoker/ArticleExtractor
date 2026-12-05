"""Загрузка веб-страницы, извлечение статьи и генерация чистого HTML.

Модуль не зависит от GUI и может использоваться отдельно. Основной публичный
API — функция :func:`extract_article`, возвращающая :class:`ArticleResult`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape, unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx
import trafilatura

# --------------------------------------------------------------------------- #
# Константы
# --------------------------------------------------------------------------- #

REQUEST_TIMEOUT = 15.0
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

# Минимальная длина текста, ниже которой строгий режим считается неудачным.
MIN_STRICT_LENGTH = 200

# Теги trafilatura, которые представляют собой блочные элементы (перенос строки
# до и после). Используется при конвертации в plain text.
_BLOCK_TAGS = {"p", "br", "h1", "h2", "h3", "h4", "li", "blockquote", "ul", "ol", "pre"}

# Соответствие разметки trafilatura атрибуту rend для выделений.
_REND_TO_TAG = {
    "b": "strong",
    "i": "em",
    "u": "u",
    "t": "code",
}


@dataclass
class ArticleResult:
    """Результат извлечения статьи."""

    title: str
    html: str
    text: str
    char_count: int
    word_count: int


class ExtractionError(Exception):
    """Ошибка загрузки или извлечения статьи."""


# --------------------------------------------------------------------------- #
# Загрузка страницы
# --------------------------------------------------------------------------- #


def fetch_html(url: str) -> str:
    """Скачать HTML-страницу по URL.

    :raises ExtractionError: при сетевой ошибке, неверном URL или HTTP-коде.
    """
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        url = "https://" + url

    try:
        with httpx.Client(
            timeout=REQUEST_TIMEOUT,
            headers=HEADERS,
            follow_redirects=True,
        ) as client:
            response = client.get(url)
            response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise ExtractionError(
            f"Сервер вернул ошибку: {exc.response.status_code} "
            f"{exc.response.reason_phrase}"
        ) from exc
    except httpx.TimeoutException as exc:
        raise ExtractionError(
            f"Таймаут запроса ({int(REQUEST_TIMEOUT)} с): сайт не ответил вовремя."
        ) from exc
    except httpx.HTTPError as exc:
        raise ExtractionError(f"Не удалось загрузить страницу: {exc}") from exc

    if not response.text or not response.text.strip():
        raise ExtractionError("Страница пуста — нечего извлекать.")

    return response.text


# --------------------------------------------------------------------------- #
# Извлечение trafilatura
# --------------------------------------------------------------------------- #


def _extract_xml(html: str, *, favor_precision: bool) -> str | None:
    """Один прогон trafilatura с заданным режимом точности."""
    try:
        result = trafilatura.extract(
            html,
            output_format="xml",
            include_formatting=True,
            include_links=True,
            include_images=False,
            include_tables=False,
            include_comments=False,
            favor_precision=favor_precision,
            favor_recall=not favor_precision,
        )
    except Exception:
        # trafilatura может упасть на некорректном вводе — считаем это неудачей.
        import os
        import traceback

        debug_log = os.environ.get("AE_DEBUG_LOG")
        if debug_log:
            try:
                with open(debug_log, "a", encoding="utf-8") as fh:
                    fh.write(traceback.format_exc() + "\n")
            except OSError:
                pass
        return None

    if not result:
        return None
    # Очищаем от возможного XML-пролога/инструкций перед парсингом.
    text = re.sub(r"<\?xml[^>]*\?>", "", result).strip()
    return text or None


def _plain_length(xml: str) -> int:
    """Грубая оценка длины текстового содержимого XML-вывода."""
    text = re.sub(r"<[^>]+>", "", xml)
    text = unescape(text)
    return len(text.strip())


def extract_article(html: str) -> ArticleResult:
    """Извлечь статью из HTML и вернуть структурированный результат.

    Используется двухступенчатый фолбэк: сначала строгий режим
    (``favor_precision=True``), затем, если текста меньше
    ``MIN_STRICT_LENGTH`` символов, повторная попытка с
    ``favor_precision=False, favor_recall=True``.
    """
    xml = _extract_xml(html, favor_precision=True)

    if xml is None or _plain_length(xml) < MIN_STRICT_LENGTH:
        fallback_xml = _extract_xml(html, favor_precision=False)
        if fallback_xml is not None and _plain_length(fallback_xml) >= _plain_length(xml or ""):
            xml = fallback_xml

    if xml is None:
        raise ExtractionError(
            "Не удалось распознать статью. Возможно, ссылка ведёт не на "
            "публикацию или страница защищена от автоматического чтения."
        )

    title = _extract_title(html, xml)
    article_html = _trafile_to_html(xml)
    article_html = _dedup_title_heading(article_html, title)
    article_text = _html_to_text(article_html)

    if not article_text.strip():
        raise ExtractionError("Извлечён пустой текст — статья не найдена.")

    return ArticleResult(
        title=title,
        html=article_html,
        text=article_text,
        char_count=len(article_text),
        word_count=len(article_text.split()),
    )


def _normalize(s: str) -> str:
    """Нормализация строки для сравнения заголовков."""
    return re.sub(r"\s+", " ", s).strip().casefold()


def _dedup_title_heading(article_html: str, title: str) -> str:
    """Убрать ведущий <h1>, если он дублирует заголовок публикации."""
    if not title:
        return article_html
    match = re.match(r"<h1>(.*?)</h1>", article_html, flags=re.DOTALL)
    if match and _normalize(unescape(match.group(1))) == _normalize(title):
        return article_html[match.end():].lstrip()
    return article_html


def _extract_title(html: str, xml: str) -> str:
    """Заголовок через метаданные trafilatura с фолбэком на первую строку."""
    try:
        meta_title = trafilatura.extract_metadata(html).title
        if meta_title and meta_title.strip():
            return meta_title.strip()
    except Exception:
        pass

    # Фолбэк: первая строка извлечённого текста.
    text = re.sub(r"<[^>]+>", "", xml)
    first_line = unescape(text).strip().splitlines()[0] if text.strip() else ""
    if first_line:
        # Обрезаем слишком длинную первую строку, чтобы не тащить абзац целиком.
        return first_line[:200]
    return "Без заголовка"


# --------------------------------------------------------------------------- #
# Конвертация XML trafilatura -> чистый HTML
# --------------------------------------------------------------------------- #


def _heading_level(rend: str | None) -> int:
    """Определить уровень заголовка по атрибуту rend trafilatura."""
    if not rend:
        return 1
    match = re.search(r"h?([1-6])", rend)
    if match:
        return int(match.group(1))
    return 1


def _inline_tags_for_rend(rend: str | None) -> tuple[str, ...]:
    """Список открывающих/закрывающих HTML-тегов для rend-выделения.

    Возвращает пары ``(open, close)`` в порядке вложенности, например для
    ``#b#i`` -> ``(("strong", "strong"), ("em", "em"))``.
    """
    if not rend:
        return ()
    tags = []
    for token in rend:
        tag = _REND_TO_TAG.get(token)
        if tag:
            tags.append((tag, tag))
    return tuple(tags)


# Трекер-параметры, которые вырезаются из ссылок.
_TRACKING_PARAMS = {
    "fbclid",
    "gclid",
    "yclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
    "igshid",
}

_ANCHOR_RE = re.compile(r'<a href="[^"]*">(.*?)</a>', flags=re.DOTALL)


def _clean_ws(s: str) -> str:
    """Убрать служебные пробелы/переносы из pretty-printed XML trafilatura."""
    return "" if not s.strip() else s


def _tag_name(node: ElementTree.Element) -> str:
    """Имя тега без пространства имён."""
    return node.tag.lower().split("}")[-1]


def _safe_href(url: str | None) -> str:
    """Безопасный http(s)-URL без трекер-параметров (или пустая строка)."""
    if not url:
        return ""
    url = url.strip()
    if not re.match(r"^https?://", url, flags=re.IGNORECASE):
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if not parts.netloc:
        return ""
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=False)
        if key.lower() not in _TRACKING_PARAMS
        and not key.lower().startswith("utm_")
    ]
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query, doseq=True), parts.fragment)
    )


def _inline_html(node: ElementTree.Element) -> str:
    """Сериализовать содержимое узла как строчный HTML (без переносов)."""
    out = escape(_clean_ws(node.text or ""))
    for child in node:
        out += _inline_node(child)
        out += escape(_clean_ws(child.tail or ""))
    return out


def _inline_node(node: ElementTree.Element) -> str:
    """Преобразовать один строчный узел (выделение, ссылка, код, br)."""
    tag = _tag_name(node)
    if tag == "hi":
        inner = _inline_html(node)
        for open_tag, close_tag in _inline_tags_for_rend(node.get("rend")):
            inner = f"<{open_tag}>{inner}</{close_tag}>"
        return inner
    if tag == "code":
        return f"<code>{_inline_html(node)}</code>"
    if tag == "ref":
        href = _safe_href(node.get("target"))
        inner = _inline_html(node)
        if href:
            return f'<a href="{escape(href, quote=True)}">{inner}</a>'
        return inner
    if tag == "lb":
        return "<br>"
    return _inline_html(node)


def _list_lines(node: ElementTree.Element, depth: int) -> list[str]:
    """Строки HTML для списка с отступами по уровню вложенности."""
    list_tag = "ol" if (node.get("rend") or "").startswith(("ol", "ord")) else "ul"
    indent = "  " * depth
    lines = [f"{indent}<{list_tag}>"]
    for child in node:
        if _tag_name(child) == "item":
            lines.extend(_item_lines(child, depth + 1))
        else:
            lines.extend(_block_lines(child, "list", depth + 1))
    lines.append(f"{indent}</{list_tag}>")
    return lines


def _item_lines(node: ElementTree.Element, depth: int) -> list[str]:
    """Строки HTML для пункта списка (с возможными вложенными списками)."""
    indent = "  " * depth
    inline_parts = [escape(_clean_ws(node.text or ""))]
    nested: list[str] = []
    for child in node:
        if _tag_name(child) == "list":
            nested.extend(_list_lines(child, depth + 1))
        else:
            inline_parts.append(_inline_node(child))
        inline_parts.append(escape(_clean_ws(child.tail or "")))
    text = "".join(inline_parts)
    if nested:
        return [f"{indent}<li>{text}", *nested, f"{indent}</li>"]
    return [f"{indent}<li>{text}</li>"]


def _block_lines(
    node: ElementTree.Element, parent_tag: str | None, depth: int
) -> list[str]:
    """Строки HTML для блочного узла."""
    tag = _tag_name(node)
    rend = node.get("rend")

    if tag in ("doc", "main"):
        lines: list[str] = []
        for child in node:
            lines.extend(_block_lines(child, tag, depth))
        return lines

    if tag == "head":
        level = max(1, min(_heading_level(rend), 4))
        return [f"<h{level}>{_inline_html(node)}</h{level}>"]

    if tag == "p":
        return [f"<p>{_inline_html(node)}</p>"]

    if tag == "quote":
        return [f"<blockquote>{_inline_html(node)}</blockquote>"]

    if tag == "list":
        return _list_lines(node, depth)

    if tag == "item":
        return _item_lines(node, depth)

    if tag == "code":
        # Код на блочном уровне — отдельный блок.
        return [f"<pre><code>{_inline_html(node)}</code></pre>"]

    if tag == "lb":
        return ["<br>"]

    inner = _inline_html(node)
    return [inner] if inner.strip() else []


def _trafile_to_html(xml: str) -> str:
    """Преобразовать XML-вывод trafilatura в чистый семантический HTML."""
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        # Последняя попытка: оборачиваем в корень, если вывод фрагментирован.
        try:
            root = ElementTree.fromstring(f"<doc>{xml}</doc>")
        except ElementTree.ParseError as exc:
            raise ExtractionError("Ошибка разбора результата извлечения.") from exc

    html = "\n".join(_block_lines(root, "doc", 0))
    # Убираем пустые блоки и лишние пустые строки.
    html = re.sub(r"<(p|li|h[1-4]|blockquote|pre|ul|ol)>\s*</\1>", "", html)
    html = re.sub(r"\n{3,}", "\n\n", html)
    return html.strip()


def without_links(article_html: str) -> str:
    """Вернуть HTML без гиперссылок (текст ссылок сохраняется)."""
    return _ANCHOR_RE.sub(r"\1", article_html)


# --------------------------------------------------------------------------- #
# HTML -> plain text
# --------------------------------------------------------------------------- #


class _TextExtractor(HTMLParser):
    """Преобразует чистый HTML в текст с учётом блочных переносов."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._pending_space = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _BLOCK_TAGS:
            self._newline()

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_TAGS:
            self._newline()

    def handle_data(self, data: str) -> None:
        if self._pending_space and self.parts:
            self.parts.append(" ")
            self._pending_space = False
        self.parts.append(data)

    def _newline(self) -> None:
        self._pending_space = False
        if self.parts and self.parts[-1] != "\n":
            self.parts.append("\n")


def _html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    lines = [line.strip() for line in "".join(parser.parts).splitlines()]
    # Схлопываем пустые строки до одной и убираем лишние пробелы.
    result: list[str] = []
    blank = False
    for line in lines:
        if not line:
            if not blank and result:
                result.append("")
            blank = True
        else:
            result.append(line)
            blank = False
    return "\n".join(result).strip()


# --------------------------------------------------------------------------- #
# Автономный HTML-шаблон
# --------------------------------------------------------------------------- #

_READING_CSS = """
:root { color-scheme: light; }
body {
    font-family: "Segoe UI", "Inter", -apple-system, system-ui, sans-serif;
    font-size: 17px;
    line-height: 1.6;
    color: #1f2328;
    background: #ffffff;
    margin: 0;
    padding: 32px 16px;
}
article {
    max-width: 720px;
    margin: 0 auto;
}
h1 {
    font-size: 1.9em;
    line-height: 1.25;
    margin: 0 0 0.6em;
    font-weight: 700;
    color: #111418;
}
h2 { font-size: 1.45em; margin: 1.4em 0 0.5em; }
h3 { font-size: 1.2em; margin: 1.3em 0 0.4em; }
h4 { font-size: 1.05em; margin: 1.2em 0 0.3em; }
p { margin: 0 0 1em; }
blockquote {
    margin: 1.2em 0;
    padding: 0.2em 0 0.2em 1em;
    border-left: 3px solid #c9d1d9;
    color: #57606a;
}
ul, ol { margin: 0 0 1em; padding-left: 1.6em; }
li { margin: 0.25em 0; }
code {
    font-family: "JetBrains Mono", "Consolas", monospace;
    background: #f6f8fa;
    padding: 0.15em 0.4em;
    border-radius: 4px;
    font-size: 0.9em;
}
pre {
    background: #f6f8fa;
    padding: 1em;
    border-radius: 8px;
    overflow-x: auto;
}
pre code { background: none; padding: 0; }
a { color: #0969da; text-decoration: underline; text-underline-offset: 2px; }
"""


def build_standalone_html(title: str, article_html: str) -> str:
    """Собрать автономный HTML-файл со встроенными стилями чтения."""
    safe_title = escape(title)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="ru">\n'
        "<head>\n"
        '    <meta charset="utf-8">\n'
        '    <meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"    <title>{safe_title}</title>\n"
        f"    <style>{_READING_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        "    <article>\n"
        f"        <h1>{safe_title}</h1>\n"
        f"{_indent_html(article_html, 8)}\n"
        "    </article>\n"
        "</body>\n"
        "</html>\n"
    )


def _indent_html(html: str, spaces: int) -> str:
    """Добавить отступ к каждой строке HTML-фрагмента."""
    pad = " " * spaces
    return "\n".join(pad + line if line else "" for line in html.splitlines())


def reading_html(title: str, article_html: str, *, dark: bool = False) -> str:
    """HTML-разметка для режима чтения (без полного каркаса документа).

    Возвращает готовый к отображению фрагмент с заголовком и стилями.
    При ``dark=True`` используется тёмная палитра для встроенного
    режима чтения в приложении.
    """
    safe_title = escape(title)
    css = _READING_CSS_DARK if dark else _READING_CSS
    return (
        f"<style>{css}</style>\n"
        f"<article><h1>{safe_title}</h1>\n{article_html}\n</article>"
    )


_READING_CSS_DARK = """
:root { color-scheme: dark; }
body {
    font-family: "Segoe UI", "Inter", -apple-system, system-ui, sans-serif;
    font-size: 16px;
    line-height: 1.6;
    color: #e6e8eb;
    background: transparent;
    margin: 0;
    padding: 24px 16px;
}
article { max-width: 720px; margin: 0 auto; }
h1 {
    font-size: 1.8em;
    line-height: 1.25;
    margin: 0 0 0.6em;
    font-weight: 700;
    color: #f0f3f5;
}
h2 { font-size: 1.4em; margin: 1.4em 0 0.5em; color: #f0f3f5; }
h3 { font-size: 1.18em; margin: 1.3em 0 0.4em; color: #f0f3f5; }
h4 { font-size: 1.05em; margin: 1.2em 0 0.3em; color: #f0f3f5; }
p { margin: 0 0 1em; }
blockquote {
    margin: 1.2em 0;
    padding: 0.2em 0 0.2em 1em;
    border-left: 3px solid #4b5563;
    color: #9aa4b2;
}
ul, ol { margin: 0 0 1em; padding-left: 1.6em; }
li { margin: 0.25em 0; }
code {
    font-family: "JetBrains Mono", "Consolas", monospace;
    background: #23272e;
    padding: 0.15em 0.4em;
    border-radius: 4px;
    font-size: 0.9em;
    color: #e6e8eb;
}
pre {
    background: #23272e;
    padding: 1em;
    border-radius: 8px;
    overflow-x: auto;
}
pre code { background: none; padding: 0; }
a { color: #6cb6ff; text-decoration: underline; text-underline-offset: 2px; }
"""
