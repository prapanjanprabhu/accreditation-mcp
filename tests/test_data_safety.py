"""Bad data must be reported, never silently used, and no tool may destroy a file."""

import shutil
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from accreditation_mcp import server
from accreditation_mcp.config import build_config

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
SMALL = SAMPLES / "CS3401_small"
WORKBOOK = SAMPLES / "program_CSE" / "CS3452.xlsx"


@pytest.fixture(autouse=True)
def no_root(monkeypatch):
    monkeypatch.delenv("ACCREDITATION_MCP_ROOT", raising=False)


@pytest.fixture
def course(tmp_path):
    folder = tmp_path / "course"
    shutil.copytree(SMALL, folder)
    return folder


def edit(folder, table, old, new):
    f = folder / f"{table}.csv"
    text = f.read_text()
    assert old in text
    f.write_text(text.replace(old, new, 1))


def co1(folder, **overrides):
    return server.compute_course_attainment(str(folder), overrides or None)["co_attainment"][0]


# 1, 2, 3, 6: bad entries are errors, and errors stop the calculation
@pytest.mark.parametrize(
    "table, old, new, message",
    [
        ("cie_marks", "Asha,8,", "Asha,1O,", "S01: CIA1.Q1 mark '1O' is not a number"),
        ("cie_marks", "Asha,8,", "Asha,inf,", "S01: CIA1.Q1 mark 'inf' is not a number"),
        ("cie_marks", "Asha,8,", "Asha,80,", "S01: CIA1.Q1 mark exceeds max_marks"),
        ("cie_marks", "S02,Bala", "S01,Bala", "S01 appears more than once"),
        ("question_map", "CIA1,Q3,CO3,10", "CIA1,Q3,CO3,10\nCIA1,Q3,CO3,10", "CIA1.Q3 appears more than once"),
        ("co_po_matrix", "CO1,3,", "CO1,high,", "CO1 x PO1: value 'high' is not a number"),
        ("see_marks", "S02,48", "S02,4B", "S02: mark '4B' is not a number"),
        ("see_marks", "S02,48", "S02,480", "S02: mark 480 exceeds max_marks (100)"),
        ("see_marks", "S01,72", "S01,-72", "S01: mark is negative"),
        ("see_marks", "S02,48,100", "S02,48,0", "S02: max_marks must be a positive number"),
        ("survey", "S02,3,", "S02,50,", "Response 2: CO1 rating 50 is outside 1 to 5"),
        ("survey", "S02,3,", "S02,0,", "Response 2: CO1 rating 0 is outside 1 to 5"),
        ("survey", "S02,3,", "S02,good,", "Response 2: CO1 rating 'good' is not a number"),
    ],
)
def test_bad_entry_is_reported_and_blocks_calculation(course, tmp_path, table, old, new, message):
    edit(course, table, old, new)
    report = server.validate_course_data(str(course))
    assert report["ready"] is False
    assert any(message in e["message"] for e in report["errors"])
    out = tmp_path / "report.xlsx"
    with pytest.raises(server.ToolError) as exc:
        server.compute_course_attainment(str(course), export_path=str(out))
    assert message in str(exc.value)
    assert not out.exists()


def test_clean_data_and_blank_tokens_still_accepted(course):
    edit(course, "survey", "S02,3,", "S02,,")
    edit(course, "cie_marks", "Asha,8,", "Asha,-,")
    report = server.validate_course_data(str(course))
    assert report["ready"] is True and report["errors"] == []
    server.compute_course_attainment(str(course))


def test_range_checks_use_the_settings_in_force(course):
    (course / "see_marks.csv").write_text("roll_no,marks\nS01,72\nS02,48\n")
    with pytest.raises(server.ToolError, match="exceeds max_marks"):
        co1(course, see_max_marks=60)
    with pytest.raises(server.ToolError, match="outside 1 to 4"):
        co1(course, survey_scale_max=4)
    co1(course, survey_scale_max=10)


@pytest.mark.parametrize("name", ["see_max_marks", "survey_scale_max"])
@pytest.mark.parametrize("value", [0, -5, "100", None])
def test_scale_settings_must_be_positive_numbers(name, value):
    with pytest.raises(ValueError, match=name):
        build_config({name: value})


def test_unknown_grade_is_a_warning_in_validation(course):
    (course / "see_marks.csv").write_text("roll_no,grade\nS01,A\nS02,XX\n")
    report = server.validate_course_data(str(course))
    assert any("unknown grade 'XX'" in w["message"] for w in report["warnings"])


def test_programme_leaves_out_courses_with_errors(course, tmp_path):
    edit(course, "see_marks", "S02,48", "S02,480")
    res = server.compute_program_attainment([str(course), str(WORKBOOK)])
    assert [c["course_code"] for c in res["courses"]] == ["CS3452"]
    assert "exceeds max_marks" in res["failed_courses"][0]["error"]


@pytest.mark.parametrize("bad", ["50", "good"])
def test_programme_survey_is_checked(tmp_path, bad):
    survey = tmp_path / "exit.csv"
    survey.write_text(f"Position,PO1,PSO1\nx,4,5\ny,{bad},3\n")
    with pytest.raises(server.ToolError, match="Response 2: PO1 rating"):
        server.compute_program_attainment([str(WORKBOOK)], program_survey_path=str(survey))
    survey.write_text("Position,PO1,PSO1\nx,4,5\ny,,3\n")
    res = server.compute_program_attainment([str(WORKBOOK)], program_survey_path=str(survey))
    assert res["indirect_po_attainment"]["PO1"] == 2.4
    assert res["indirect_po_attainment"]["PSO1"] == 2.4


# 4: absent students are treated alike whether recorded as a mark or a grade
MARKS = "roll_no,marks\nS01,80\nS02,AB\nS03,100\nS04,60\nS05,0\nS06,50\n"
GRADES = "roll_no,grade\nS01,A\nS02,AB\nS03,O\nS04,B\nS05,U\nS06,C\n"


@pytest.mark.parametrize("see", [MARKS, GRADES], ids=["marks", "grades"])
@pytest.mark.parametrize("mode, assessed, level", [(None, 6, 1), ("exclude", 5, 2)])
def test_absent_in_see(course, see, mode, assessed, level):
    # 3 of 6 = 50% -> level 1; without the absentee 3 of 5 = 60% -> level 2
    (course / "see_marks.csv").write_text(see)
    row = co1(course, **({"see_absent": mode} if mode else {}))
    assert (row["see_students_attained"], row["see_students_assessed"], row["see_level"]) == (3, assessed, level)


def test_blank_see_result_is_left_out(course):
    (course / "see_marks.csv").write_text(MARKS.replace("AB", ""))
    assert co1(course)["see_students_assessed"] == 5


def test_absent_mark_with_grade_column(course):
    (course / "see_marks.csv").write_text("roll_no,marks,grade\nS01,80,A\nS02,AB,AB\nS03,,AB\nS04,,A\n")
    row = co1(course)
    assert (row["see_students_attained"], row["see_students_assessed"]) == (2, 4)


def test_bad_see_absent_rejected():
    with pytest.raises(ValueError, match="see_absent"):
        build_config({"see_absent": "maybe"})


# 5: existing files are protected
@pytest.fixture
def filled(tmp_path):
    return Path(shutil.copy(WORKBOOK, tmp_path / "filled.xlsx"))


@pytest.mark.parametrize("name", ["filled.xlsx", "filled"])
def test_template_does_not_replace_existing_file(filled, name):
    before = filled.read_bytes()
    with pytest.raises(server.ToolError, match="already exists"):
        server.create_course_template(str(filled.with_name(name)))
    assert filled.read_bytes() == before
    server.create_course_template(str(filled), overwrite=True)
    assert len(pd.read_excel(filled, sheet_name="cie_marks")) == 0


def test_reports_need_overwrite_to_replace(filled, tmp_path):
    out = tmp_path / "report.xlsx"
    for run in (
        lambda **kw: server.compute_course_attainment(str(filled), export_path=str(out), **kw),
        lambda **kw: server.compute_program_attainment([str(filled)], export_path=str(out), **kw),
    ):
        out.write_bytes(b"keep")
        with pytest.raises(server.ToolError, match="already exists"):
            run()
        assert out.read_bytes() == b"keep"
        run(overwrite=True)
        openpyxl.load_workbook(out)


def test_input_is_never_replaced_even_with_overwrite(filled, tmp_path):
    before = filled.read_bytes()
    survey = tmp_path / "exit.xlsx"
    pd.DataFrame({"PO1": [4]}).to_excel(survey, index=False)
    survey_before = survey.read_bytes()
    with pytest.raises(server.ToolError, match="input file"):
        server.compute_course_attainment(str(filled), export_path=str(filled), overwrite=True)
    for target in (filled, survey):
        with pytest.raises(server.ToolError, match="input file"):
            server.compute_program_attainment(
                [str(filled)], program_survey_path=str(survey), export_path=str(target), overwrite=True
            )
    assert filled.read_bytes() == before and survey.read_bytes() == survey_before


def test_table_inside_course_folder_is_never_replaced(course):
    table = course / "see_marks.xlsx"
    pd.read_csv(course / "see_marks.csv").to_excel(table, index=False)
    (course / "see_marks.csv").unlink()
    before = table.read_bytes()
    with pytest.raises(server.ToolError, match="input file"):
        server.compute_course_attainment(str(course), export_path=str(table), overwrite=True)
    assert table.read_bytes() == before
