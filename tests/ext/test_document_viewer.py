import html
import re

from fava.application import create_app

LEDGER = """
option "title" "Test"
option "documents" "documents"
2020-01-01 custom "fava-extension" "beancount_sg.ext.document_viewer"
2020-01-01 open Assets:Checking
2020-01-01 open Assets:Savings
2024-04-01 document Assets:Savings "other/2024-Q1.statement.pdf"
2024-04-18 document Assets:Savings "other/statement.pdf"
  period: "2024-03-18 - 2024-04-17"
2023-12-31 document Assets:Savings "other/gone.txt"
"""


def client(tmp_path):
    for name, content in {
        "documents/Assets/Checking/2024-02-01.data.csv": "Date,Amount\n2024-01-02,<1>\n",
        "documents/Assets/Checking/2023-02-01.data.json": '{"a":1}',
        "other/2024-Q1.statement.pdf": "%PDF-1.4",
        "other/statement.pdf": "%PDF-1.4",
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    ledger = tmp_path / "main.beancount"
    ledger.write_text(LEDGER)
    return create_app([ledger], load=True).test_client()


def get(app, query="", endpoint=""):
    response = app.get(f"/test/extension/DocumentViewer/{endpoint}{query}")
    assert response.status_code == 200
    return response.get_data(as_text=True)


def groups(body):
    """The names of the documents in each group."""
    return {
        title: re.findall(r'class="dv-name">([^<]*)<', items)
        for title, items in re.findall(r"<summary>(\S+) .*?</summary>(.*?)</details>", body, re.S)
    }


def link(body, name):
    """The query of the link to a document in the list."""
    [href] = [
        href
        for href, content in re.findall(r'<li><a href="([^"]*)"(.*?)</a>', body, re.S)
        if f">{name}<" in content
    ]
    return "?" + html.unescape(href).split("?")[1]


def test_by_account(tmp_path):
    assert groups(get(client(tmp_path))) == {
        "Assets:Checking": ["data.csv", "data.json"],
        "Assets:Savings": ["statement.pdf", "2024-Q1.statement.pdf", "gone.txt"],
    }


def test_timeline(tmp_path):
    body = get(client(tmp_path), "?by=timeline")
    assert groups(body) == {
        "2024": ["statement.pdf", "2024-Q1.statement.pdf", "data.csv"],
        "2023": ["gone.txt", "data.json"],
    }
    # Shown unless the name already says it.
    assert re.findall(r'class="dv-period">([^<]+)<', body) == ["2024-03-18 - 2024-04-17"]


def test_favas_filters_apply_and_are_kept(tmp_path):
    body = get(client(tmp_path), "?time=2023&account=Assets:Checking")
    assert groups(body) == {"Assets:Checking": ["data.json"]}
    assert "time=2023" in link(body, "data.json")


def test_selected_document(tmp_path):
    app = client(tmp_path)
    query = link(get(app), "data.csv")
    for body in (get(app, query), get(app, query, "viewer")):
        assert "&lt;1&gt;</td>" in body
        assert "<th" in body
        assert "Show raw" in body
    assert "aria-current>\n" in get(app, query).split("<ul>")[1]
    raw = get(app, f"{query}&raw=1", "viewer")
    assert "<pre>Date,Amount\n2024-01-02,&lt;1&gt;" in raw
    assert "Show formatted" in raw


def test_pdf_is_served_by_fava(tmp_path):
    app = client(tmp_path)
    body = get(app, link(get(app), "statement.pdf"), "viewer")
    [url] = re.findall(r'<object data="([^"]*)"', body)
    response = app.get(html.unescape(url))
    assert response.get_data() == b"%PDF-1.4"
    assert response.headers["Content-Disposition"].startswith("inline")


def test_missing_file_and_unknown_document(tmp_path):
    app = client(tmp_path)
    assert "can't be read" in get(app, link(get(app), "gone.txt"), "viewer")
    assert "Select a document" in get(app, "?document=unknown", "viewer")


IMPORTERS = """
from beangulp.importers import csvbase

class Broken(csvbase.Importer):
    def identify(self, path):
        raise ValueError

class Bank(csvbase.Importer):
    skiplines = 2
    names = False
    def identify(self, path):
        return path.endswith("data.csv")

CONFIG = [Broken("Assets:Savings", "USD"), Bank("Assets:Checking", "USD")]
"""


def test_configured_importer_is_named_and_used(tmp_path):
    (tmp_path / "importers.py").write_text(IMPORTERS)
    client(tmp_path)
    data = tmp_path / "documents/Assets/Checking/2024-02-01.data.csv"
    data.write_text("one,two,three\nfour,five,six\nseven,eight\nnine,ten\n")
    ledger = tmp_path / "main.beancount"
    ledger.write_text(f'{LEDGER}2020-01-01 custom "fava-option" "import-config" "importers.py"\n')
    app = create_app([ledger], load=True).test_client()
    body = get(app, link(get(app), "data.csv"), "viewer")
    assert re.search(r"Importer: \S*Bank<", body)
    assert "<pre>one,two,three\nfour,five,six</pre>" in body
    assert re.findall(r"<td>(\w+)</td>", body) == ["seven", "eight", "nine", "ten"]
    assert "Importer:" not in get(app, link(get(app), "data.json"), "viewer")
