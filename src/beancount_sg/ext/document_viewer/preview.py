"""How to show a document in the browser: as a table, formatted text, or a file.

The browser shows PDFs, images and HTML itself. Everything else is shown as text if
it is text, whatever its extension:

- CSV and TSV files are parsed into a table, as a `CsvLayout` says or else by guessing.
  One whose rows don't line up is shown raw.
- JSON, XML and OFX are indented, and colored by Pygments, as is YAML. Formatting
  never changes a value, e.g. JSON's ``10.00`` isn't shown as ``10.0``. A file that
  can't be parsed is colored as it is.

"Raw" is the file's text, untouched. Text over `MAX_FORMATTED` is never colored or
made a table, but is still indented.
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

# Longer texts, in characters, would be slow for the browser to show in color or a table.
MAX_FORMATTED = 1_000_000

IMAGES = {".bmp", ".gif", ".ico", ".jpeg", ".jpg", ".png", ".svg", ".webp"}
HTML = {".htm", ".html"}
TABLES = {".csv", ".tsv"}

NOT_A_TABLE = "Shown raw, since its rows don't line up as a table."
NOT_VALID = "Not indented, since it isn't valid {}."

NUMBER = re.compile(r"[-+(]*[$€£]?[-+]?(\d[\d,]*)?\.?\d+\)?%?")

# An OFX tag, with the text after it.
OFX_TOKEN = re.compile(r"<(/?)([^<>\s/]+)\s*>([^<]*)")
INDENT = "  "


class Kind(enum.Enum):
    PDF = "pdf"
    IMAGE = "image"
    HTML = "html"
    TABLE = "table"
    TEXT = "text"
    BINARY = "binary"  # nothing to show


@dataclass(frozen=True)
class CsvLayout:
    """How to read a CSV file, like the class attributes of beangulp's ``CSVReader``."""

    encoding: str = "utf-8"
    # How many lines to skip before the header.
    skiplines: int = 0
    # What lines to ignore start with.
    comments: str | None = None
    # Whether there's a header.
    names: bool = True
    dialect: str | csv.Dialect | type[csv.Dialect] | None = None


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
    # Why the file isn't formatted, if it was expected to be.
    note: str | None = None


def preview(path: Path, raw: bool = False, layout: CsvLayout | None = None) -> Preview:
    """How to show the file, or its raw text. The layout, if known, is for a CSV file.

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

    data = path.read_bytes()
    text = decode(data)
    if text is None:
        return Preview(Kind.BINARY)
    if suffix in TABLES:
        return _preview_table(data, text, suffix, raw, layout)
    if suffix not in STRUCTURED:
        return Preview(Kind.TEXT, text)
    if raw:
        return Preview(Kind.TEXT, text, has_raw=True)

    lexer, pretty = STRUCTURED[suffix]
    note = None
    try:
        text = pretty(text)
    except (ValueError, ExpatError, RecursionError):
        note = NOT_VALID.format(suffix[1:].upper())
    if len(text) > MAX_FORMATTED:
        return Preview(Kind.TEXT, text, has_raw=note is None, note=note)
    colored = highlight(text, lexer(stripnl=False), HtmlFormatter(nowrap=True))
    return Preview(Kind.TEXT, Markup(colored), has_raw=True, note=note)


def _preview_table(
    data: bytes, text: str, suffix: str, raw: bool, layout: CsvLayout | None
) -> Preview:
    if len(text) > MAX_FORMATTED:
        return Preview(Kind.TEXT, text)
    table = None
    if layout:
        with contextlib.suppress(ValueError, LookupError, csv.Error):
            table = read_table(data.decode(layout.encoding), layout)
    if table is None:
        try:
            table = guess_table(text, "\t" if suffix == ".tsv" else None)
        except (ValueError, csv.Error):
            return Preview(Kind.TEXT, text, note=NOT_A_TABLE)
    if raw:
        return Preview(Kind.TEXT, text, has_raw=True)
    return Preview(Kind.TABLE, table=table, has_raw=True)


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


def read_table(text: str, layout: CsvLayout) -> Table:
    """The cells of a CSV file with a known layout.

    Raises:
        ValueError: if it has no rows.
        csv.Error: if it can't be parsed.
    """
    lines = text.removeprefix("\ufeff").splitlines(keepends=True)
    skipped, lines = lines[: layout.skiplines], lines[layout.skiplines :]
    if layout.comments:
        skipped += [line for line in lines if line.startswith(layout.comments)]
        lines = [line for line in lines if not line.startswith(layout.comments)]
    rows = [row for row in csv.reader(lines, dialect=layout.dialect or "excel") if any(row)]
    if not rows:
        raise ValueError("no rows")
    header = rows.pop(0) if layout.names else []
    return _table([line.strip() for line in skipped if line.strip()], header, rows)


def guess_table(text: str, delimiter: str | None = None) -> Table:
    """The cells of a delimited file, guessing its header, and its delimiter unless given.

    Banks' exports often have a few lines before the header, and rows with an extra
    empty cell. The table starts at the first row that is over half as wide as the
    widest.

    Raises:
        ValueError: if it has one column, or over a quarter of its rows have more or
            fewer cells than its first, such as if it holds several tables.
        csv.Error: if it isn't quoted correctly.
    """
    if delimiter is None:
        delimiter = guess_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter, strict=True)
    rows = [row for row in reader if any(row)]
    width = max(map(len, rows), default=0)
    start = next((i for i, row in enumerate(rows) if len(row) * 2 > width), 0)
    preamble = [delimiter.join(row) for row in rows[:start]]
    rows = rows[start:]
    if width < 2:
        raise ValueError("one column")
    first = len(rows[0])
    uneven = sum(len(row) < first or any(row[first:]) for row in rows)
    if uneven * 4 > len(rows):
        raise ValueError("uneven rows")
    # A header has names, not values.
    header = [] if any(is_number(cell) for cell in rows[0]) else rows.pop(0)
    return _table(preamble, header, rows)


def _table(preamble: Sequence[str], header: Sequence[str], rows: Sequence[Sequence[str]]) -> Table:
    width = max(map(len, [header, *rows]))
    padded = tuple(_pad(row, width) for row in rows)
    numeric = tuple(map(_all_numbers, zip(*padded, strict=True))) or (False,) * width
    return Table(tuple(preamble), _pad(header, width), padded, numeric)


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
    dumped = json.dumps(data, indent=INDENT, ensure_ascii=False)
    return re.sub(r'"\\u0000([-+.\deE]+)\\u0000"', r"\1", dumped)


def pretty_xml(text: str) -> str:
    """The XML, indented.

    Raises:
        ExpatError: if it isn't valid.
    """
    document = minidom.parseString(text)
    _drop_blank_text(document)
    return document.toprettyxml(indent=INDENT)


def pretty_ofx(text: str) -> str:
    """The OFX, indented.

    OFX 2 is XML. OFX 1 is SGML, where an element with a value, such as
    ``<TRNAMT>-5.00``, needn't be closed, so its tags are matched up loosely.

    Raises:
        ValueError: if it has no ``<OFX>`` element.
    """
    with contextlib.suppress(ExpatError):
        return pretty_xml(text)
    start = text.upper().find("<OFX>")
    if start < 0:
        raise ValueError("no <OFX> element")
    lines = [text[:start].strip(), ""] if text[:start].strip() else []
    tokens = OFX_TOKEN.findall(text[start:])
    closed = {name for closing, name, _ in tokens if closing}
    parents: list[str] = []
    value_of = None  # the element on the last line, if it's still open and has a value
    for closing, name, value in tokens:
        value = value.strip()
        if not closing:
            lines.append(f"{INDENT * len(parents)}<{name}>{value}")
            value_of = name if value or name not in closed else None
            if value_of is None:
                parents.append(name)
            continue
        if name == value_of:
            lines[-1] += f"</{name}>"
        elif parents and name == parents[-1] and lines[-1].endswith(f"<{name}>"):
            parents.pop()
            lines[-1] += f"</{name}>"
        else:
            if name in parents:
                # Anything inside that was never closed ends here too.
                while parents.pop() != name:
                    pass
            lines.append(f"{INDENT * len(parents)}</{name}>")
        if value:
            lines.append(f"{INDENT * len(parents)}{value}")
        value_of = None
    return "\n".join(lines) + "\n"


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
    ".ofx": (XmlLexer, pretty_ofx),
    ".qfx": (XmlLexer, pretty_ofx),
    ".yaml": (YamlLexer, _unchanged),
    ".yml": (YamlLexer, _unchanged),
}
