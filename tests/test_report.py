"""The Excel report holds the computed figures, clearly laid out."""

from pathlib import Path

import openpyxl
import pytest

from accreditation_mcp import server
from accreditation_mcp.report import CO_COLUMNS, MET_FILL, MISS_FILL, SETTING_LABELS

SMALL = Path(__file__).resolve().parents[1] / "samples" / "CS3401_small"


@pytest.fixture
def report(tmp_path, monkeypatch):
    monkeypatch.delenv("ACCREDITATION_MCP_ROOT", raising=False)

    def make(**overrides):
        res = server.compute_course_attainment(str(SMALL), overrides or None, str(tmp_path / "new" / "report"))
        assert res["exported_to"].endswith("report.xlsx")  # folder and extension are added
        return openpyxl.load_workbook(res["exported_to"])

    return make


def rows(ws):
    return [list(r) for r in ws.iter_rows(values_only=True)]


def test_sheets_and_figures(report):
    wb = report()
    assert wb.sheetnames == ["Summary", "CO Attainment", "CO-PO Matrix & PO", "Student CO %", "Settings"]
    assert dict(rows(wb["Summary"])[1:])["COs below target"] == "CO1, CO2, CO3"
    header, *cos = rows(wb["CO Attainment"])
    assert header == list(CO_COLUMNS.values())
    final = header.index("Final attainment")
    assert [(r[0], r[final]) for r in cos] == [("CO1", 1.6), ("CO2", 1.63), ("CO3", 1.22)]
    assert rows(wb["CO-PO Matrix & PO"])[-1] == ["Course PO attainment", 1.55, 1.62, 1.32, "-", 1.35]
    assert rows(wb["Student CO %"])[1] == ["S01", 80, 80, 73.3, 72]


def test_settings_used_are_recorded(report):
    settings = dict(rows(report(student_target_pct=55, see_absent="exclude")["Settings"])[1:])
    assert set(settings) == set(SETTING_LABELS.values())
    assert settings[SETTING_LABELS["student_target_pct"]] == 55
    assert settings[SETTING_LABELS["see_absent"]] == "exclude"


def test_met_and_missed_targets_are_coloured(report):
    ws = report(target_attainment_level=1.6)["CO Attainment"]
    fills = [ws.cell(r, 1).fill.fgColor.rgb for r in (2, 3, 4)]
    assert fills == [MET_FILL.fgColor.rgb, MET_FILL.fgColor.rgb, MISS_FILL.fgColor.rgb]


def test_layout(report):
    for ws in report().worksheets:
        assert ws.freeze_panes == "B2"
        assert ws.page_setup.orientation == "landscape"
        assert ws["A1"].font.bold
