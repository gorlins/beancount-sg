# Document Viewer

```beancount
2020-01-01 custom "fava-extension" "beancount_sg.ext.document_viewer"
```

Browse the ledger's documents and read them in place, without downloading them.

![Document Viewer report](images/document-viewer.png)

Fava's own Documents page also lists documents by account and previews PDFs, images, and some text
files as they are, and it can move and rename them. This report adds a timeline, tables, formatted
text, and a link to each document.

## Finding a document

The list has every `document` directive within Fava's time, account, and other filters, including
those Beancount adds for files in its `documents` folders. Switch between:

- **By account:** a group for each account
- **Timeline:** a group for each year, across accounts

Either way, the latest documents come first, by the directive's date. A document's period, as read by
[Period Status](period-status.md#covered), is shown beside its name unless the name already says it.

Click a document to read it, or move through the list with the up and down arrow keys. The page's URL
includes the selected document, so it can be bookmarked or opened in another tab.

## What's shown

| Files | Shown as |
| --- | --- |
| PDF, images, HTML | The browser shows them; scripts in HTML don't run |
| `.csv`, `.tsv` | A table; click a column's title to sort by it |
| `.json`, `.xml`, `.ofx`, `.qfx` | Indented and colored |
| `.yaml`, `.yml` | Colored |
| Any other text | As it is |
| Anything else | Not shown, only a link to download it |

**Show raw** switches a table or formatted text to the file's own text. Every document also has a
**Download** link.

- Formatting never changes a value: `10.00` in JSON stays `10.00`. A file that isn't valid is colored
  without being indented.
- OFX files needn't be XML. Older ones (OFX 1), as most `.qfx` files are, leave some tags open, and are
  indented by matching up the tags that are closed.
- To keep the page fast, text over a million characters isn't colored, and is raw instead of a table.

### CSV files

Without an [importer](#importers), the delimiter (a comma, semicolon, tab, or `|`) and the header are
guessed. Lines before the header, as in many banks' exports, are shown above the table.

A file that doesn't work as a table is shown raw, with a note: one with a single column, mismatched
quotes, or many rows with more or fewer cells than the first, such as several tables in one file.

### Importers

If Fava's `import-config` option is set, the page names the first of its importers that identifies the
document. If that's a beangulp CSV importer (`beangulp.importers.csvbase`), its `encoding`,
`skiplines`, `comments`, `names`, and `dialect` are used to read the file instead of guessing. The
lines it skips are shown above the table.

Importers that identify files by name might not recognize a document that was renamed when it was
filed.

Formatting is done by the Fava server with [Pygments](https://pygments.org), so documents aren't sent
anywhere else and it works offline.
