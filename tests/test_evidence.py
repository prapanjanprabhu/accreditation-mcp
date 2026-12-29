"""Evidence file names are matched to the right criteria."""

import pytest

from accreditation_mcp.evidence import map_evidence


def matches(tmp_path, name, framework="naac_baf"):
    f = tmp_path / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")
    res = map_evidence(tmp_path, framework)
    return [c["id"] for c in res["criteria"] if c["files_found"]], res["total_files"]


@pytest.mark.parametrize(
    "name, criterion",
    [
        ("Student_Placements_2025.pdf", "8"),
        ("Placement.pdf", "8"),
        ("Patents_2024.pdf", "9"),
        ("Laboratories.pdf", "3"),
        ("Laboratory.pdf", "3"),
        ("Results.pdf", "5"),
        ("Course_Outcomes.pdf", "1"),
        ("Criterion_03/x.pdf", "3"),
        ("Criterion 3/x.pdf", "3"),
        ("C10/x.pdf", "10"),
        ("Criterion 010/x.pdf", "10"),
    ],
)
def test_matches(tmp_path, name, criterion):
    assert matches(tmp_path, name)[0] == [criterion]


@pytest.mark.parametrize("name", ["Letter_to_ABC_Co_2024.pdf", "PO_for_chairs.pdf", "Computer.pdf", "Resulting.pdf"])
def test_does_not_match(tmp_path, name):
    ids, total = matches(tmp_path, name.replace("ABC_", ""))
    assert ids == [] and total == 1


@pytest.mark.parametrize("name", ["~$Placement.xlsx", "Thumbs.db", "Placement/desktop.ini"])
def test_clutter_is_not_evidence(tmp_path, name):
    assert matches(tmp_path, name) == ([], 0)


# ---- reading document contents


def write_docx(path, text):
    docx = pytest.importorskip("docx")
    doc = docx.Document()
    doc.add_paragraph(text)
    doc.save(str(path))


def write_blank_pdf(path, password=None):
    pypdf = pytest.importorskip("pypdf")
    writer = pypdf.PdfWriter()
    writer.add_blank_page(100, 100)
    if password:
        writer.encrypt(password, algorithm="RC4-128")
    writer.write(str(path))


def scan(tmp_path):
    res = map_evidence(tmp_path, "naac_baf", read_contents=True)
    return res, {u["file"]: u["reason"] for u in res["unread_files"]}


def test_contents_are_matched(tmp_path):
    (tmp_path / "a.txt").write_text("Placement drive")
    write_docx(tmp_path / "b.docx", "Patent filed")
    res, unread = scan(tmp_path)
    assert unread == {} and res["unread_count"] == 0
    assert "could not be read" not in res["method_note"]
    assert [c["id"] for c in res["criteria"] if c["files_found"]] == ["8", "9"]


def test_unreadable_documents_are_reported_and_matched_by_name(tmp_path):
    write_blank_pdf(tmp_path / "scan.pdf")
    write_blank_pdf(tmp_path / "locked.pdf", password="secret")
    (tmp_path / "Placement.pdf").write_bytes(b"not a pdf")
    (tmp_path / "broken.docx").write_bytes(b"not a docx")
    (tmp_path / "photo.zip").write_bytes(b"x")  # never read, so not a problem to report
    res, unread = scan(tmp_path)
    assert set(unread) == {"scan.pdf", "locked.pdf", "Placement.pdf", "broken.docx"}
    assert "scanned image" in unread["scan.pdf"]
    assert all("could not be opened" in unread[n] for n in ("locked.pdf", "Placement.pdf", "broken.docx"))
    assert "4 document(s) could not be read" in res["method_note"]
    assert [c["id"] for c in res["criteria"] if c["files_found"]] == ["8"]


@pytest.mark.parametrize("module, name", [("docx", "a.docx"), ("pypdf", "a.pdf")])
def test_missing_reader_is_reported(tmp_path, monkeypatch, module, name):
    monkeypatch.setitem(__import__("sys").modules, module, None)  # makes the import fail
    (tmp_path / name).write_bytes(b"x")
    assert "accreditation-mcp[documents]" in scan(tmp_path)[1][name]


def test_name_only_scan_has_no_unread_list(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"x")
    assert "unread_files" not in map_evidence(tmp_path, "naac_baf")
