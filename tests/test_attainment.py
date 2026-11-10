"""Hand-checked numbers for samples/CS3401_small (defaults: 60% student target,
levels 70/60/50, CIE 0.4 / SEE 0.6, direct 0.8 / indirect 0.2, 5-point survey).

CO1 = CIA1.Q1 (10) + CIA2.Q2 (20)
  S01 24/30 80% Y | S02 15/30 50% N | S03 28/30 Y | S04 absent CIA1, 12/20 60% Y
  S05 12/30 40% N | S06 21/30 70% Y            -> 4/6 = 66.67% -> level 2
CO2 = CIA1.Q2a/Q2b (either/or, 10) + CIA2.Q1 (10)
  S01 16/20 Y | S02 9/20 N | S03 19/20 Y | S04 6/10 Y | S05 9/20 N | S06 14/20 Y
                                                -> 4/6 -> level 2
CO3 = CIA1.Q3 (10) + CIA2.Q2 (20)
  S01 22/30 Y | S02 13/30 N | S03 28/30 Y | S04 12/20 Y | S05 8/30 N | S06 16/30 53% N
                                                -> 3/6 = 50% -> level 1
SEE  72 Y, 48 N, 88 Y, 61 Y, 35 N, 59 N        -> 3/6 = 50% -> level 1
Direct  CO1 0.4*2+0.6*1 = 1.4, CO2 1.4, CO3 1.0
Survey  CO1 mean 4.00 -> 2.40, CO2 4.25 -> 2.55, CO3 3.50 -> 2.10
Final   CO1 1.60, CO2 1.63, CO3 1.22
PO1  (3*1.60 + 2*1.63 + 1*1.22) / 6 = 1.55
PO2  (2*1.60 + 3*1.63) / 5          = 1.62
PO3  (1*1.63 + 3*1.22) / 4          = 1.32
PO4  not mapped -> None
PSO1 (1*1.60 + 2*1.22) / 3          = 1.35
"""

from pathlib import Path

import pytest

from accreditation_mcp.attainment import compute_co_attainment, compute_po_attainment, program_po_attainment
from accreditation_mcp.config import build_config
from accreditation_mcp.evidence import map_evidence
from accreditation_mcp.loaders import load_course

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
SMALL = SAMPLES / "CS3401_small"


@pytest.fixture
def small():
    course = load_course(SMALL)
    cfg = build_config(course.config_overrides)
    co = compute_co_attainment(course, cfg)
    po = compute_po_attainment(course, co)
    return course, co, po


def by_co(result):
    return {r["co"]: r for r in result["co_attainment"]}


def test_loads_cleanly(small):
    course, _, _ = small
    assert course.course_code == "CS3401"
    assert [i for i in course.issues if i.severity == "error"] == []
    assert course.cos == ["CO1", "CO2", "CO3"]


def test_cie_levels(small):
    rows = by_co(small[1])
    assert rows["CO1"]["cie_students_attained"] == 4 and rows["CO1"]["cie_students_assessed"] == 6
    assert rows["CO1"]["cie_pct_students_attained"] == 66.67
    assert rows["CO1"]["cie_level"] == 2
    assert rows["CO2"]["cie_level"] == 2
    assert rows["CO3"]["cie_students_attained"] == 3
    assert rows["CO3"]["cie_level"] == 1


def test_either_or_and_absent_excluded_from_max(small):
    pct = small[1]["_student_co_pct"]
    assert pct.loc["S04", "CO1"] == pytest.approx(60.0)  # absent CIA1 -> only CIA2.Q2 counts
    assert pct.loc["S02", "CO2"] == pytest.approx(45.0)  # chose Q2b; Q2a blank not counted
    assert pct.loc["S05", "CO3"] == pytest.approx(8 / 30 * 100)  # explicit 0 counts


def test_see_direct_indirect_final(small):
    rows = by_co(small[1])
    assert rows["CO1"]["see_level"] == 1
    assert rows["CO1"]["direct_attainment"] == 1.4
    assert rows["CO3"]["direct_attainment"] == 1.0
    assert rows["CO1"]["indirect_attainment"] == 2.4
    assert rows["CO2"]["indirect_attainment"] == 2.55
    assert rows["CO1"]["final_attainment"] == 1.6
    assert rows["CO2"]["final_attainment"] == 1.63
    assert rows["CO3"]["final_attainment"] == 1.22
    assert rows["CO1"]["target_met"] is False
    assert small[1]["summary"]["cos_below_target"] == ["CO1", "CO2", "CO3"]


def test_po_attainment(small):
    po = small[2]["po_attainment"]
    assert po["PO1"] == 1.55
    assert po["PO2"] == 1.62
    assert po["PO3"] == 1.32
    assert po["PO4"] is None
    assert po["PSO1"] == 1.35


def test_overrides_change_result():
    course = load_course(SMALL)
    cfg = build_config(course.config_overrides, {"student_target_pct": 50, "cie_weight": 1.0, "see_weight": 0.0})
    rows = by_co(compute_co_attainment(course, cfg))
    # At 50%: CO1 -> S01,S02,S03,S04,S06 = 5/6 = 83% -> level 3
    assert rows["CO1"]["cie_level"] == 3
    assert rows["CO1"]["direct_attainment"] == 3.0


def test_class_average_mode():
    course = load_course(SMALL)
    cfg = build_config(course.config_overrides, {"student_target_mode": "class_average"})
    rows = by_co(compute_co_attainment(course, cfg))
    # CO1 %: 80, 50, 93.3, 60, 40, 70 -> mean 65.6 -> above: S01, S03, S06 = 50% -> level 1
    assert rows["CO1"]["cie_student_target_pct"] == pytest.approx(65.56, abs=0.01)
    assert rows["CO1"]["cie_students_attained"] == 3
    assert rows["CO1"]["cie_level"] == 1


def test_bad_config_rejected():
    with pytest.raises(ValueError):
        build_config({"cie_weight": 0.5, "see_weight": 0.6})
    with pytest.raises(ValueError):
        build_config({"not_a_setting": 1})


def test_program_average_and_indirect():
    a = {"po_attainment": {"PO1": 2.0, "PO2": None}}
    b = {"po_attainment": {"PO1": 1.0, "PO2": 3.0}}
    res = program_po_attainment([a, b], indirect={"PO1": 3.0}, target=2.0)
    assert res["direct_po_attainment"] == {"PO1": 1.5, "PO2": 3.0}
    assert res["courses_contributing"] == {"PO1": 2, "PO2": 1}
    assert res["overall_po_attainment"]["PO1"] == pytest.approx(0.8 * 1.5 + 0.2 * 3.0)
    assert res["overall_po_attainment"]["PO2"] == 3.0
    assert res["below_target"] == ["PO1"]


def test_validation_catches_errors(tmp_path):
    import shutil

    bad = tmp_path / "bad"
    shutil.copytree(SMALL, bad)
    (bad / "cie_marks.csv").write_text(
        (bad / "cie_marks.csv").read_text().replace("S03,Chitra,9,", "S03,Chitra,15,") + "S01,Dup,1,1,,1,1,1\n"
    )
    (bad / "co_po_matrix.csv").write_text((bad / "co_po_matrix.csv").read_text().replace("CO3,1,", "CO3,5,"))
    course = load_course(bad)
    msgs = [i.message for i in course.issues if i.severity == "error"]
    assert any("exceeds max_marks" in m for m in msgs)
    assert any("S01 appears more than once" in m for m in msgs)
    assert any("CO3 x PO1" in m for m in msgs)


def test_workbook_course_loads():
    course = load_course(SAMPLES / "program_CSE" / "CS3452.xlsx")
    assert course.course_code == "CS3452"
    assert len(course.cos) == 5
    assert [i for i in course.issues if i.severity == "error"] == []


def test_evidence_mapping():
    res = map_evidence(SAMPLES / "evidence_CSE", "nba_ug_gapc4")
    crit = {c["id"]: c for c in res["criteria"]}
    files3 = [f["file"] for f in crit["3"]["files"]]
    assert any("CO_attainment" in f for f in files3)
    assert crit["4"]["files_found"] >= 2  # placement + GATE
    assert "Misc/Annual_day_photos.zip" in res["unmatched_files"]
    # short keywords must not match inside other words ("co" inside "computer")
    res2 = map_evidence(SAMPLES / "evidence_CSE", "naac_baf")
    assert res2["total_files"] == 16
