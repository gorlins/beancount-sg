import csv

import pytest

from beancount_sg.ext.document_viewer.preview import (
    MAX_FORMATTED,
    CsvLayout,
    Kind,
    decode,
    guess_table,
    is_number,
    pretty_json,
    pretty_ofx,
    pretty_xml,
    preview,
)


def write(tmp_path, name, content):
    path = tmp_path / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


@pytest.mark.parametrize(
    ("name", "kind"),
    [("a.PDF", Kind.PDF), ("a.png", Kind.IMAGE), ("a.html", Kind.HTML), ("a.zip", Kind.BINARY)],
)
def test_files_that_are_not_text(tmp_path, name, kind):
    assert preview(write(tmp_path, name, b"PK\0\1")).kind is kind


def test_any_text_is_shown(tmp_path):
    shown = preview(write(tmp_path, "notes.unknown", "a < b"))
    assert (shown.kind, shown.text, shown.has_raw) == (Kind.TEXT, "a < b", False)


def test_decode():
    assert decode("é".encode("utf-8-sig")) == "é"
    assert decode("é".encode("utf-16")) == "é"
    assert decode("é".encode("cp1252")) == "é"


def test_formatted_and_raw(tmp_path):
    path = write(tmp_path, "a.json", '{"a":"<b>"}')
    formatted = preview(path)
    assert formatted.has_raw
    assert '<span class="nt">"a"</span>' in formatted.text
    assert "<b>" not in formatted.text
    raw = preview(path, raw=True)
    assert (raw.text, raw.has_raw) == ('{"a":"<b>"}', True)
    assert not hasattr(raw.text, "__html__")  # so the template escapes it


@pytest.mark.parametrize("name", ["a.json", "a.xml", "a.ofx"])
def test_invalid_files_are_shown_as_they_are(tmp_path, name):
    shown = preview(write(tmp_path, name, "OFXHEADER:100"))
    assert shown.kind is Kind.TEXT
    assert "OFXHEADER" in shown.text
    assert shown.note.startswith("Not indented")


def test_long_text_is_not_colored(tmp_path):
    shown = preview(write(tmp_path, "a.csv", "a,b\n" * (MAX_FORMATTED // 4 + 1)))
    assert (shown.kind, shown.has_raw) == (Kind.TEXT, False)
    shown = preview(write(tmp_path, "a.json", f'{{"a":"{"x" * MAX_FORMATTED}"}}'))
    assert shown.text.startswith('{\n  "a": "x')
    assert not hasattr(shown.text, "__html__")


def test_json_keeps_values():
    text = '{"b":10.00,"a":[1e5,12345678901234567890,-0.10,null],"é":"1.50"}'
    pretty = pretty_json(text)
    assert "".join(pretty.split()) == text
    assert '\n  "b": 10.00,\n' in pretty
    with pytest.raises(ValueError, match="repeated key"):
        pretty_json('{"a":1,"a":2}')


def test_xml_is_indented_once():
    pretty = pretty_xml("<a>\n <!-- c --><b x='1'>text</b>\n\n</a>")
    lines = ["<a>", "  <!-- c -->", '  <b x="1">text</b>', "</a>"]
    assert pretty.splitlines()[1:] == lines
    assert pretty_xml(pretty) == pretty


def test_table():
    table = guess_table('Date,Payee,Amount\n2024-01-02,"A, Inc.","-1,000.00"\n\n2024-01-03,B,\n')
    assert table.preamble == ()
    assert table.header == ("Date", "Payee", "Amount")
    assert table.rows == (("2024-01-02", "A, Inc.", "-1,000.00"), ("2024-01-03", "B", ""))
    assert table.numeric == (False, False, True)


def test_table_with_preamble_and_uneven_rows():
    table = guess_table("Account: 0042\n\nDate,Payee,Amount\n2024-01-02,A,1.00,\n")
    assert table.preamble == ("Account: 0042",)
    assert table.header == ("Date", "Payee", "Amount", "")
    assert table.rows == (("2024-01-02", "A", "1.00", ""),)


def test_table_without_header():
    table = guess_table("2024-01-02,A,1.00\n2024-01-03,B,2.00\n")
    assert table.header == ("", "", "")
    assert len(table.rows) == 2


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_delimiters(delimiter):
    lines = [["Date", "Payee", "Amount"], ["2024-01-02", "A", "1.00"], ["2024-01-03", "B", "2.00"]]
    table = guess_table("\n".join(delimiter.join(line) for line in lines))
    assert table.header == ("Date", "Payee", "Amount")


SECTIONS = """Positions
Symbol,Shares,Price
VTI,10,280.00

Activity
Date,Payee,Symbol,Amount
2024-01-02,A,VTI,1.00
"""


@pytest.mark.parametrize(
    "text", ["", "one line", "a\nb\n", SECTIONS, 'a,b\n"1,2\n3,4\n', 'a,b\n"1"x,2\n']
)
def test_a_file_that_is_not_a_table_is_raw(tmp_path, text):
    shown = preview(write(tmp_path, "a.csv", text))
    assert (shown.kind, shown.text, shown.has_raw) == (Kind.TEXT, text, False)
    assert shown.note.startswith("Shown raw")


def test_table_with_a_known_layout(tmp_path):
    text = "Caf\u00e9;x;y\nskipped;x;y\n# comment\nDate;Payee\n2024-01-02;A;extra\n"
    path = write(tmp_path, "a.csv", text.encode("cp1252"))

    class Semicolons(csv.excel):
        delimiter = ";"

    layout = CsvLayout("cp1252", skiplines=2, comments="#", dialect=Semicolons)
    table = preview(path, layout=layout).table
    assert table.preamble == ("Caf\u00e9;x;y", "skipped;x;y", "# comment")
    assert table.header == ("Date", "Payee", "")
    assert table.rows == (("2024-01-02", "A", "extra"),)


def test_a_layout_that_does_not_fit_is_ignored(tmp_path):
    path = write(tmp_path, "a.csv", "Date,Amount\n2024-01-02,1.00\n")
    table = preview(path, layout=CsvLayout("no-such-encoding")).table
    assert table == preview(path, layout=CsvLayout(skiplines=9)).table == preview(path).table


OFX_1 = """OFXHEADER:100
DATA:OFXSGML

<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS>
<LANGUAGE>ENG</SONRS></SIGNONMSGSRSV1>
<STMTTRN><TRNAMT>-5.00
<NAME>A &amp; B</NAME><MEMO></MEMO><EMPTY>
</STMTTRN></OFX>
"""


def test_ofx_1_is_indented_loosely():
    assert (
        pretty_ofx(OFX_1)
        == """OFXHEADER:100
DATA:OFXSGML

<OFX>
  <SIGNONMSGSRSV1>
    <SONRS>
      <STATUS>
        <CODE>0
        <SEVERITY>INFO
      </STATUS>
      <LANGUAGE>ENG
    </SONRS>
  </SIGNONMSGSRSV1>
  <STMTTRN>
    <TRNAMT>-5.00
    <NAME>A &amp; B</NAME>
    <MEMO></MEMO>
    <EMPTY>
  </STMTTRN>
</OFX>
"""
    )
    assert pretty_ofx(pretty_ofx(OFX_1)) == pretty_ofx(OFX_1)


def test_ofx_with_unmatched_tags():
    assert pretty_ofx("<OFX><A><B></B><B></A></X></OFX>").split() == [
        *("<OFX>", "<A>", "<B></B>", "<B>", "</A>", "</X>", "</OFX>")
    ]


def test_ofx_2_is_xml():
    text = '<?xml version="1.0"?><?OFX OFXHEADER="200"?><OFX><CODE>0</CODE></OFX>'
    assert pretty_ofx(text).endswith("<OFX>\n  <CODE>0</CODE>\n</OFX>\n")


def test_is_number():
    for text in ["1", "-1,234.50", "$5.00", "(5.00)", "-$5", ".5", "3%", " 1 "]:
        assert is_number(text)
    for text in ["", "-", "2024-01-02", "1a", "A"]:
        assert not is_number(text)
