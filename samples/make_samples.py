"""Generate realistic sample course workbooks, a programme exit survey and a
dummy evidence folder. Data is random (seeded) and fictional."""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pandas as pd

HERE = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent
POS = [f"PO{i}" for i in range(1, 13)] + ["PSO1", "PSO2", "PSO3"]


def make_course(code: str, seed: int, students: int = 60, ability_shift: float = 0.0) -> Path:
    rng = random.Random(seed)
    cos = [f"CO{i}" for i in range(1, 6)]

    # CIA1 covers CO1-CO3, CIA2 covers CO3-CO5 (Anna University style:
    # Part A 2-mark questions, Part B 13-mark either/or questions).
    qrows = []
    for a, covered in (("CIA1", ["CO1", "CO2", "CO3"]), ("CIA2", ["CO3", "CO4", "CO5"])):
        for i in range(1, 6):
            qrows.append({"assessment": a, "question": f"A{i}", "co": covered[(i - 1) % 3], "max_marks": 2, "choice": ""})
        for i, co in enumerate(covered, start=11):
            qrows.append({"assessment": a, "question": f"{i}a", "co": co, "max_marks": 13, "choice": i})
            qrows.append({"assessment": a, "question": f"{i}b", "co": co, "max_marks": 13, "choice": i})
    for i, co in enumerate(cos, start=1):
        qrows.append({"assessment": "Assignment", "question": f"T{i}", "co": co, "max_marks": 5, "choice": ""})
    qmap = pd.DataFrame(qrows)

    co_difficulty = {co: rng.uniform(-0.12, 0.08) for co in cos}
    cie_rows, see_rows, survey_rows = [], [], []
    for s in range(1, students + 1):
        roll = f"9532{seed:02d}{s:03d}"
        ability = min(0.98, max(0.15, rng.gauss(0.62 + ability_shift, 0.15)))
        absent = {a for a in ("CIA1", "CIA2") if rng.random() < 0.04}
        row = {"roll_no": roll, "name": f"Student {s}"}
        for q in qrows:
            key = f"{q['assessment']}.{q['question']}"
            if q["assessment"] in absent:
                row[key] = "AB"
                continue
            if q["question"].endswith(("a", "b")):
                if q["question"].endswith("a"):  # one decision per pair; "b" follows "a"
                    chosen = "a" if rng.random() < 0.6 else "b"
                if not q["question"].endswith(chosen):
                    row[key] = ""
                    continue
            p = min(1.0, max(0.0, rng.gauss(ability + co_difficulty[q["co"]], 0.12)))
            row[key] = round(p * q["max_marks"]) if q["max_marks"] > 2 else rng.choice([0, 1, 2] if p < 0.6 else [1, 2, 2])
        cie_rows.append(row)
        see_rows.append({"roll_no": roll, "marks": max(0, min(100, round(rng.gauss(ability * 100, 12)))), "max_marks": 100})
        if rng.random() < 0.8:
            survey_rows.append({co: max(1, min(5, round(rng.gauss(3.2 + ability * 1.5, 0.7)))) for co in cos})

    matrix_rows = []
    for co in cos:
        r = {"co": co}
        for po in POS:
            r[po] = rng.choice(["", "", "1", "2", "3"]) if po not in ("PO6", "PO7", "PO8") else rng.choice(["", "", "", "1"])
        r["PO1"] = rng.choice(["2", "3"])
        matrix_rows.append(r)

    config = pd.DataFrame(
        [
            {"key": "course_code", "value": code},
            {"key": "student_target_pct", "value": 60},
            {"key": "target_attainment_level", "value": 2},
        ]
    )
    out = HERE / f"{code}.xlsx"
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        qmap.to_excel(xw, sheet_name="question_map", index=False)
        pd.DataFrame(cie_rows).to_excel(xw, sheet_name="cie_marks", index=False)
        pd.DataFrame(see_rows).to_excel(xw, sheet_name="see_marks", index=False)
        pd.DataFrame(survey_rows).to_excel(xw, sheet_name="survey", index=False)
        pd.DataFrame(matrix_rows).to_excel(xw, sheet_name="co_po_matrix", index=False)
        config.to_excel(xw, sheet_name="config", index=False)
    return out


def make_program_survey(seed: int = 7) -> Path:
    rng = random.Random(seed)
    rows = [{po: max(1, min(5, round(rng.gauss(3.8, 0.8)))) for po in POS} for _ in range(45)]
    out = HERE / "program_exit_survey.csv"
    pd.DataFrame(rows).to_csv(out, index=False)
    return out


def make_evidence() -> Path:
    root = HERE / "evidence_CSE"
    files = [
        "Criterion 1/Vision_Mission_PEO_statements.pdf",
        "Criterion 1/BoS_minutes_2025.pdf",
        "Criterion 1/R2021_Curriculum_and_Syllabus.pdf",
        "Criterion 2/Lesson_plan_CS3401.docx",
        "Criterion 2/Industrial_visit_report_TCS.pdf",
        "Criterion 3/CO_attainment_CS3401.xlsx",
        "Criterion 3/CIA1_question_paper_CS3452.pdf",
        "Criterion 3/Course_exit_survey_summary.xlsx",
        "Placement/Placement_record_2024-25.xlsx",
        "Placement/Higher_studies_GATE_qualified.xlsx",
        "Faculty/Faculty_list_with_qualification.xlsx",
        "Faculty/FDP_attended_2025.pdf",
        "Faculty/Journal_publications_2024.xlsx",
        "Labs/Laboratory_equipment_stock_register.xlsx",
        "Misc/Annual_day_photos.zip",
        "Misc/Mentoring_records_II_year.pdf",
    ]
    for f in files:
        p = root / f
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"sample")
    return root


if __name__ == "__main__":
    HERE.mkdir(parents=True, exist_ok=True)
    courses = HERE / "program_CSE"
    courses.mkdir(exist_ok=True)
    global_here = HERE
    HERE = courses
    print(make_course("CS3452", seed=11))
    print(make_course("CS3491", seed=12, ability_shift=0.05))
    print(make_course("CS3551", seed=13, ability_shift=-0.08))
    HERE = global_here
    print(make_program_survey())
    print(make_evidence())
