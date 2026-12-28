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

- Formatting never changes a value: `10.00` in JSON stays `10.00`. A file that isn't valid, such as an
  OFX 1 file, which isn't XML, is colored without being indented.
- A CSV file's delimiter can be a comma, semicolon, tab, or `|`. Lines before its header, as in many
  banks' exports, are shown above the table.
- Text over a million characters is always shown raw, to keep the page fast.

Formatting is done by the Fava server with [Pygments](https://pygments.org), so documents aren't sent
anywhere else and it works offline.
