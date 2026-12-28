"""A Fava report to browse the ledger's documents and read them in place.

Enable it in the ledger:

    2020-01-01 custom "fava-extension" "beancount_sg.ext.document_viewer"

The "Document Viewer" report lists the ``document`` directives within Fava's filters,
by account or by year, and shows the selected one beside the list; see
`beancount_sg.ext.document_viewer.preview` for how. If Fava's ``import-config`` has an
importer for the document, it's named, and if that's a beangulp CSV importer, the file
is read as the importer would.

The page works without its script, which only loads the selected document into the
page instead of reloading it, so that the list stays as it is. The selected document,
and how it's shown, are in the page's URL.
"""

from __future__ import annotations

import contextlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from beancount.core.data import Document
from beangulp.importers.csvbase import CSVReader
from fava.application import url_for
from fava.beans.funcs import hash_entry
from fava.context import g
from fava.core.ingest import WrappedImporter
from fava.ext import FavaExtensionBase, extension_endpoint
from fava.helpers import FavaAPIError
from flask import request

from beancount_sg.ext.period_status.periods import document_period

from .preview import CsvLayout, Preview, preview

# The ways to group the list, by the value of the ``by`` URL parameter.
GROUPINGS = {"account": "By account", "timeline": "Timeline"}


@dataclass(frozen=True)
class Item:
    """A document in the list."""

    id: str
    document: Document

    @property
    def name(self) -> str:
        """The file's name, without the document's own date in front."""
        name = Path(self.document.filename).name
        return name.removeprefix(f"{self.document.date}").lstrip(".-_ ") or name

    @property
    def period(self) -> str | None:
        """The period it covers, as for the Period Status report, if its name doesn't say."""
        period = document_period(self.document)
        return None if period and period in self.name else period


@dataclass(frozen=True)
class Group:
    """An account's or a year's documents, latest first."""

    title: str
    items: list[Item]


def csv_layout(importer: object) -> CsvLayout | None:
    """How the importer reads its files, if it's a beangulp CSV importer."""
    if not isinstance(importer, CSVReader):
        return None
    return CsvLayout(
        importer.encoding,
        int(importer.skiplines),
        importer.comments,
        bool(importer.names),
        importer.dialect,
    )


class DocumentViewer(FavaExtensionBase):
    """Fava report to browse and read the ledger's documents."""

    report_title = "Document Viewer"
    has_js_module = True

    groupings = GROUPINGS

    @property
    def by(self) -> str:
        """How the list is grouped."""
        by = request.args.get("by", "")
        return by if by in GROUPINGS else "account"

    @property
    def raw(self) -> bool:
        """Whether to show the selected document's raw text."""
        return request.args.get("raw") == "1"

    def groups(self) -> list[Group]:
        """The documents within Fava's filters: accounts by name, or years, latest first."""
        found: dict[str, list[Item]] = defaultdict(list)
        documents = [entry for entry in g.filtered.entries if isinstance(entry, Document)]
        for document in sorted(documents, key=lambda entry: entry.date, reverse=True):
            title = document.account if self.by == "account" else str(document.date.year)
            found[title].append(Item(hash_entry(document), document))
        titles = sorted(found) if self.by == "account" else found
        return [Group(title, found[title]) for title in titles]

    def selected(self) -> Item | None:
        """The document in the request's URL, whether or not Fava's filters include it."""
        wanted = request.args.get("document")
        if not wanted:
            return None
        for document in self.ledger.all_entries_by_type.Document:
            if hash_entry(document) == wanted:
                return Item(wanted, document)
        return None

    def importer(self, item: Item) -> WrappedImporter | None:
        """The first importer in Fava's ``import-config`` that identifies the document."""
        config = self.ledger.ingest.loaded_config
        path = Path(item.document.filename)
        if config is None or not path.is_file():
            return None
        for importer in config.importers.values():
            # An importer may fail on a file that isn't its own.
            with contextlib.suppress(FavaAPIError):
                if importer.identify(path):
                    return importer
        return None

    def preview(self, item: Item, importer: WrappedImporter | None) -> Preview | None:
        """How to show the document, or None if its file can't be read."""
        layout = csv_layout(importer.importer) if importer else None
        try:
            path = Path(item.document.filename)
            return preview(path, self.raw, layout) if path.is_file() else None
        except OSError:
            return None

    def url(self, item: Item | None, *, by: str | None = None, raw: bool = False) -> str:
        """The report's URL with the document selected."""
        params = {"by": by or self.by}
        if item:
            params["document"] = item.id
        if raw:
            params["raw"] = "1"
        return url_for("extension_report", extension_name=self.name, **params)

    @staticmethod
    def file_url(item: Item) -> str:
        """The URL Fava serves the document's file from."""
        return url_for("document", filename=item.document.filename)

    @extension_endpoint
    def viewer(self) -> str:
        """The selected document, as an HTML fragment."""
        template = self.jinja_env.get_template("DocumentViewerPreview.html")
        return template.render(extension=self, selected=self.selected())
