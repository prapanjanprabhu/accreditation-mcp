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
