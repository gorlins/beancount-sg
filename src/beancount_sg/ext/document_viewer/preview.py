"""How to show a document in the browser: as a table, formatted text, or a file.

The browser shows PDFs, images and HTML itself. Everything else is shown as text if
it is text, whatever its extension:

- CSV and TSV files are parsed into a table.
- JSON and XML (and OFX 2) are indented, and colored by Pygments, as is YAML.
  Formatting never changes a value, e.g. JSON's ``10.00`` isn't shown as ``10.0``. A
  file that can't be parsed is colored as it is.

"Raw" is the file's text, untouched. Text over `MAX_FORMATTED` is always raw.
"""

from __future__ import annotations

import codecs
import contextlib
import csv
import enum
import io
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from xml.dom import minidom
from xml.parsers.expat import ExpatError

from markupsafe import Markup
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import JsonLexer, XmlLexer, YamlLexer

# Longer texts, in characters, would be slow for the browser to show formatted.
MAX_FORMATTED = 1_000_000

IMAGES = {".bmp", ".gif", ".ico", ".jpeg", ".jpg", ".png", ".svg", ".webp"}
HTML = {".htm", ".html"}
TABLES = {".csv", ".tsv"}

NUMBER = re.compile(r"[-+(]*[$€£]?[-+]?(\d[\d,]*)?\.?\d+\)?%?")


class Kind(enum.Enum):
    PDF = "pdf"
    IMAGE = "image"
    HTML = "html"
    TABLE = "table"
    TEXT = "text"
    BINARY = "binary"  # nothing to show


@dataclass(frozen=True)
class Table:
    """A delimited file's cells. Every row is as wide as the header."""

    # Lines before the table, e.g. the account number and dates in a bank's export.
    preamble: tuple[str, ...]
    # Empty strings if the file has no header.
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    # Whether each column holds only numbers.
    numeric: tuple[bool, ...]


@dataclass(frozen=True)
class Preview:
    """What to show for a document."""

    kind: Kind
    # The text of a TEXT preview, as HTML if it's colored.
    text: str | Markup = ""
    table: Table | None = None
    # Whether there's both a formatted and a raw view of the file.
    has_raw: bool = False


def preview(path: Path, raw: bool = False) -> Preview:
    """How to show the file, or its raw text.

    Raises:
        OSError: if the file can't be read.
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return Preview(Kind.PDF)
    if suffix in IMAGES:
        return Preview(Kind.IMAGE)
    if suffix in HTML:
        return Preview(Kind.HTML)

    text = decode(path.read_bytes())
    if text is None:
        return Preview(Kind.BINARY)
    if len(text) > MAX_FORMATTED or not (suffix in TABLES or suffix in STRUCTURED):
        return Preview(Kind.TEXT, text)
    if raw:
        return Preview(Kind.TEXT, text, has_raw=True)
    if suffix in TABLES:
        try:
            table = parse_table(text, "\t" if suffix == ".tsv" else None)
        except csv.Error:
            return Preview(Kind.TEXT, text)
        return Preview(Kind.TABLE, table=table, has_raw=True)
    lexer, pretty = STRUCTURED[suffix]
    # If it isn't valid, color it as it is.
    with contextlib.suppress(ValueError, ExpatError, RecursionError):
        text = pretty(text)
    colored = highlight(text, lexer(stripnl=False), HtmlFormatter(nowrap=True))
    return Preview(Kind.TEXT, Markup(colored), has_raw=True)


def decode(data: bytes) -> str | None:
    """The file's text, or None if it isn't text."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_table(text: str, delimiter: str | None = None) -> Table:
    """The cells of a delimited file, guessing the delimiter unless given.

    Banks' exports often have a few lines before the header, and rows with more or
    fewer cells than it. The table starts at the first row that is over half as wide
    as the widest.
    """
    if delimiter is None:
        delimiter = guess_delimiter(text)
    rows = [row for row in csv.reader(io.StringIO(text), delimiter=delimiter) if any(row)]
    width = max(map(len, rows), default=0)
    start = next((i for i, row in enumerate(rows) if len(row) * 2 > width), 0)
    preamble = tuple(delimiter.join(row) for row in rows[:start])
    rows = rows[start:]
    # A header has names, not values.
    header: Sequence[str] = ()
    if rows and not any(is_number(cell) for cell in rows[0]):
        header, *rows = rows
    padded = tuple(_pad(row, width) for row in rows)
    return Table(
        preamble, _pad(header, width), padded, tuple(map(_all_numbers, zip(*padded, strict=True)))
    )


def guess_delimiter(text: str) -> str:
    """The delimiter that the file's first lines use, or a comma if it isn't clear."""
    try:
        return csv.Sniffer().sniff("\n".join(text.splitlines()[:50]), ",;\t|").delimiter
    except csv.Error:
        return ","


def is_number(cell: str) -> bool:
    return NUMBER.fullmatch(cell.strip()) is not None


def _all_numbers(column: Sequence[str]) -> bool:
    cells = [cell for cell in column if cell.strip()]
    return bool(cells) and all(map(is_number, cells))


def _pad(row: Sequence[str], width: int) -> tuple[str, ...]:
    return (*row, *[""] * (width - len(row)))


def pretty_json(text: str) -> str:
    """The JSON, indented.

    Raises:
        ValueError: if it isn't valid, or repeats a key, which would be lost.
    """

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        found = dict(pairs)
        if len(found) != len(pairs):
            raise ValueError("repeated key")
        return found

    # Python would rewrite numbers such as 10.00, so keep them as marked strings.
    data = json.loads(text, parse_float="\0{}\0".format, object_pairs_hook=unique)
    dumped = json.dumps(data, indent=2, ensure_ascii=False)
    return re.sub(r'"\\u0000([-+.\deE]+)\\u0000"', r"\1", dumped)


def pretty_xml(text: str) -> str:
    """The XML, indented.

    Raises:
        ExpatError: if it isn't valid.
    """
    document = minidom.parseString(text)
    _drop_blank_text(document)
    return document.toprettyxml(indent="  ")


def _drop_blank_text(node: minidom.Node) -> None:
    """Remove the whitespace between elements, which would be indented again."""
    for child in list(node.childNodes):
        if (
            child.nodeType == child.TEXT_NODE
            and len(node.childNodes) > 1
            and not child.data.strip()
        ):
            node.removeChild(child)
        else:
            _drop_blank_text(child)


def _unchanged(text: str) -> str:
    return text


# The lexer and formatter for each structured text format.
STRUCTURED: dict[str, tuple[type, Callable[[str], str]]] = {
    ".json": (JsonLexer, pretty_json),
    ".xml": (XmlLexer, pretty_xml),
    ".ofx": (XmlLexer, pretty_xml),
    ".qfx": (XmlLexer, pretty_xml),
    ".yaml": (YamlLexer, _unchanged),
    ".yml": (YamlLexer, _unchanged),
}
