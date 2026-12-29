"""The MCP tools: registration, folder limit, course discovery, file formats and defaults."""

import asyncio
import shutil
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from accreditation_mcp import server

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
SMALL = SAMPLES / "CS3401_small"
PROGRAM = SAMPLES / "program_CSE"


@pytest.fixture(autouse=True)
def no_root(monkeypatch):
    monkeypatch.delenv("ACCREDITATION_MCP_ROOT", raising=False)


@pytest.fixture
def course(tmp_path):
    folder = tmp_path / "course"
    shutil.copytree(SMALL, folder)
    return folder


def test_all_tools_are_registered_and_described():
    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert set(tools) == {
        "describe_input_format",
        "create_course_template",
        "validate_course_data",
        "compute_course_attainment",
        "compute_program_attainment",
        "find_attainment_gaps",
        "list_criteria_frameworks",
        "get_criteria",
        "map_evidence_folder",
    }
    assert all(t.description for t in tools.values())


def test_information_tools():
    assert server.describe_input_format()["settings_with_defaults"]["see_absent"] == "not_attained"
    for key in server.list_criteria_frameworks():
        assert server.get_criteria(key)["criteria"]
    assert sum(c["marks"] for c in server.get_criteria("nba_ug_gapc4")["criteria"]) == 1000
    with pytest.raises(server.ToolError, match="Unknown framework"):
        server.get_criteria("nope")
    assert server.map_evidence_folder(str(SAMPLES / "evidence_CSE"), "nba_ug_gapc4")["total_files"] == 16


# ---- ACCREDITATION_MCP_ROOT


def test_tools_stay_inside_root(course, tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    shutil.move(str(course), root / "course")
    outside = tmp_path / "root_other"
    outside.mkdir()
    monkeypatch.setenv("ACCREDITATION_MCP_ROOT", str(root))
    assert server.validate_course_data("course")["ready"]  # relative paths start at the root
    for call in (
        lambda: server.validate_course_data(str(SMALL)),
        lambda: server.validate_course_data("../root_other"),
        lambda: server.map_evidence_folder(str(outside), "nba_ug_gapc4"),
        lambda: server.create_course_template(str(outside / "t.xlsx")),
        lambda: server.compute_course_attainment("course", export_path=str(outside / "r.xlsx")),
        lambda: server.compute_program_attainment(["course"], export_path="../root_other/p.xlsx"),
        lambda: server.compute_program_attainment(["course"], program_survey_path=str(SAMPLES / "program_exit_survey.csv")),
    ):
        with pytest.raises(server.ToolError, match="outside the allowed folder"):
            call()
    assert list(outside.iterdir()) == []


# ---- course discovery and programme export


def test_programme_over_a_folder(tmp_path):
    out = tmp_path / "programme.xlsx"
    res = server.compute_program_attainment(
        [str(PROGRAM)],
        program_survey_path=str(SAMPLES / "program_exit_survey.csv"),
        target_po_level=1.0,
        export_path=str(out),
    )
    assert res["failed_courses"] == [] and res["target"] == 1.0
    sheets = pd.read_excel(out, sheet_name=None, index_col=0)
    assert list(sheets["Course PO attainment"].index) == ["CS3452", "CS3491", "CS3551"]
    assert sheets["Programme PO attainment"].loc["Overall", "PO1"] == res["overall_po_attainment"]["PO1"]


def test_missing_and_empty_folders_are_reported(tmp_path):
    with pytest.raises(server.ToolError, match="Not found"):
        server.compute_program_attainment([str(tmp_path / "missing")])
    with pytest.raises(server.ToolError, match="neither a course nor a folder of courses"):
        server.compute_program_attainment([str(tmp_path)])


# ---- target is judged on the reported figure


@pytest.mark.parametrize("target, met, gap", [(1.62, True, 0.0), (1.63, True, 0.0), (1.64, False, 0.01)])
def test_target_agrees_with_reported_value(target, met, gap):
    # CO2 is 1.63 as reported, but 0.8 x 1.4 + 0.2 x 2.55 is fractionally below it in floating point
    res = server.compute_course_attainment(str(SMALL), {"target_attainment_level": target})
    co2 = res["co_attainment"][1]
    assert (co2["final_attainment"], co2["target_met"], co2["gap_to_target"]) == (1.63, met, gap)


# ---- file formats


def test_config_saved_by_notepad(course):
    (course / "course_config.json").write_text('{"course_code": "X1"}', encoding="utf-8-sig")
    assert server.validate_course_data(str(course))["course_code"] == "X1"


def test_config_must_be_an_object(course):
    (course / "course_config.json").write_text("[1]")
    with pytest.raises(server.ToolError, match="course_config.json must hold settings"):
        server.validate_course_data(str(course))


def test_xls_gets_clear_advice(course, tmp_path):
    book = tmp_path / "old.xls"
    book.write_bytes(b"x")
    with pytest.raises(server.ToolError, match="old.xls is in the old .xls format.*save it as .xlsx"):
        server.validate_course_data(str(book))
    res = server.compute_program_attainment([str(tmp_path)])  # reported, not silently left out
    assert [Path(f["course"]).name for f in res["failed_courses"]] == ["old.xls"]
    assert [c["course_code"] for c in res["courses"]] == ["CS3401"]

    (course / "see_marks.xls").write_bytes(b"x")
    assert server.validate_course_data(str(course))["ready"]  # the .csv is used
    (course / "see_marks.csv").unlink()
    with pytest.raises(server.ToolError, match="see_marks.xls is in the old .xls format"):
        server.validate_course_data(str(course))


# ---- template


@pytest.mark.parametrize("args, last_po", [({}, "PO11"), ({"po_count": 12}, "PO12")])
def test_template_po_count(tmp_path, args, last_po):
    out = tmp_path / "t.xlsx"
    server.create_course_template(str(out), pso_count=2, **args)
    header = [c.value for c in openpyxl.load_workbook(out)["co_po_matrix"][1]]
    assert header[-3:] == [last_po, "PSO1", "PSO2"]


def test_programme_shows_each_courses_warnings(course):
    f = course / "cie_marks.csv"
    f.write_text(f.read_text().replace("Asha,8,7,,", "Asha,8,7,3,"))
    res = server.compute_program_attainment([str(course), str(PROGRAM / "CS3452.xlsx")])
    warned, clean = (c["data_warnings"] for c in res["courses"])
    assert len(warned) == 1 and "look like an either/or choice" in warned[0]
    assert clean == []


def test_tools_are_labelled():
    tools = {t.name: t.model_dump(by_alias=True) for t in asyncio.run(server.mcp.list_tools())}
    for name, t in tools.items():
        writes = name in {"create_course_template", "compute_course_attainment", "compute_program_attainment"}
        assert t["title"] and t["annotations"]["title"] == t["title"]
        assert (t["annotations"]["readOnlyHint"], t["annotations"]["destructiveHint"]) == (not writes, writes)
