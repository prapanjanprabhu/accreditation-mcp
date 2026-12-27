"""Either/or questions, settings, duplicate courses and formula-like text."""

import shutil
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

from accreditation_mcp import server
from accreditation_mcp.attainment import student_co_percentages
from accreditation_mcp.config import AttainmentConfig, build_config
from accreditation_mcp.loaders import load_course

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


def edit(folder, table, old, new):
    f = folder / f"{table}.csv"
    text = f.read_text()
    assert old in text
    f.write_text(text.replace(old, new, 1))


def add_choice(folder, **values):
    q = pd.read_csv(folder / "question_map.csv", dtype=str)
    q["choice"] = [values.get(name, "") for name in q["question"]]
    q.to_csv(folder / "question_map.csv", index=False)


def warnings(course):
    return [i.message for i in course.issues if i.severity == "warning"]


# ---- either/or questions. S01 has CIA1.Q2a = 7/10 and CIA2.Q1 = 9/10 for CO2.


@pytest.mark.parametrize("q2b, counted, expected", [("3", "Q2a", 80.0), ("9", "Q2b", 90.0)])
def test_best_option_counts_when_both_are_answered(course, q2b, counted, expected):
    add_choice(course, Q2a="2", Q2b="2")
    edit(course, "cie_marks", "Asha,8,7,,", f"Asha,8,7,{q2b},")
    data = load_course(course)
    assert student_co_percentages(data).loc["S01", "CO2"] == pytest.approx(expected)
    assert [w for w in warnings(data) if w.startswith("S01") and f"counted CIA1.{counted}" in w]


def test_best_option_is_by_percentage(course):
    add_choice(course, Q2a="2", Q2b="2")
    edit(course, "question_map", "CIA1,Q2b,CO2,10", "CIA1,Q2b,CO2,20")
    edit(course, "cie_marks", "Asha,8,7,,", "Asha,8,7,8,")  # 7/10 beats 8/20
    assert student_co_percentages(load_course(course)).loc["S01", "CO2"] == pytest.approx(80.0)


def test_single_answers_give_no_choice_warning(course):
    add_choice(course, Q2a="2", Q2b="2")
    assert warnings(load_course(course)) == []


def test_undeclared_either_or_is_flagged_but_marks_kept(course):
    edit(course, "cie_marks", "Asha,8,7,,", "Asha,8,7,3,")
    data = load_course(course)
    assert any("look like an either/or choice, but 1 student(s)" in w for w in warnings(data))
    assert student_co_percentages(data).loc["S01", "CO2"] == pytest.approx(19 / 30 * 100)


def test_sub_parts_answered_together_are_not_flagged(course):
    df = pd.read_csv(course / "cie_marks.csv", dtype=str, keep_default_na=False)
    df["CIA1.Q2a"] = df["CIA1.Q2b"] = "5"
    df.to_csv(course / "cie_marks.csv", index=False)
    assert warnings(load_course(course)) == []


def test_choice_with_one_question_is_flagged(course):
    add_choice(course, Q2a="2")
    assert any("CIA1.2 has only one question" in w for w in warnings(load_course(course)))


@pytest.mark.parametrize("code", ["CS3452", "CS3491", "CS3551"])
def test_sample_students_answer_one_option(code):
    assert load_course(PROGRAM / f"{code}.xlsx").issues == []


# ---- settings


@pytest.mark.parametrize(
    "bad",
    [
        {"cie_weight": -1, "see_weight": 2},
        {"direct_weight": 1.5, "indirect_weight": -0.5},
        {"student_target_pct": "60"},
        {"student_target_pct": 101},
        {"level1_pct": None},
        {"level3_pct": float("nan")},
        {"target_attainment_level": 4},
        {"cie_weight": True, "see_weight": 0},
        {"grade_points": {"A": "80"}},
        {"grade_points": {"A": 180}},
        {"grade_points": 5},
    ],
)
def test_bad_settings_rejected(course, bad):
    with pytest.raises(server.ToolError, match=next(iter(bad))):
        server.compute_course_attainment(str(course), overrides=bad)


def test_boundary_settings_accepted():
    build_config({"cie_weight": 0, "see_weight": 1, "target_attainment_level": 3, "level3_pct": 100})
    build_config(AttainmentConfig().to_dict())


# ---- duplicate courses


def test_same_course_listed_twice_counts_once():
    one = PROGRAM / "CS3452.xlsx"
    res = server.compute_program_attainment([str(PROGRAM), str(one), str(one)])
    assert [c["course_code"] for c in res["courses"]] == ["CS3452", "CS3491", "CS3551"]
    assert res["courses_contributing"]["PO1"] == 3


def test_two_files_with_one_course_code_are_refused(tmp_path):
    for name in ("a.xlsx", "b.xlsx"):
        shutil.copy(PROGRAM / "CS3452.xlsx", tmp_path / name)
    with pytest.raises(server.ToolError, match="CS3452 is used by both"):
        server.compute_program_attainment([str(tmp_path)])
    wb = openpyxl.load_workbook(tmp_path / "b.xlsx")
    wb["config"]["B2"] = "CS3452-B"
    wb.save(tmp_path / "b.xlsx")
    res = server.compute_program_attainment([str(tmp_path)])
    assert [c["course_code"] for c in res["courses"]] == ["CS3452", "CS3452-B"]


# ---- text that looks like a formula


def formulas_and_text(path):
    cells = [c for ws in openpyxl.load_workbook(path).worksheets for row in ws.iter_rows() for c in row]
    return [c.value for c in cells if c.data_type == "f"], [c.value for c in cells]


def test_formula_like_text_stays_text(course, tmp_path):
    (course / "course_config.json").write_text('{"course_code": "=1+1"}')
    edit(course, "cie_marks", "S01,", "=2+2,")
    report, programme, template = (tmp_path / f"{n}.xlsx" for n in ("report", "programme", "template"))
    server.compute_course_attainment(str(course), export_path=str(report))
    server.compute_program_attainment([str(course)], export_path=str(programme))
    server.create_course_template(str(template), course_code="=1+1")
    for path in (report, programme, template):
        formulas, values = formulas_and_text(path)
        assert formulas == []
        assert "=1+1" in values
    assert "=2+2" in formulas_and_text(report)[1]


def test_template_has_choice_column(tmp_path):
    out = tmp_path / "t.xlsx"
    server.create_course_template(str(out))
    assert "choice" in pd.read_excel(out, sheet_name="question_map").columns
