"""CO and PO/PSO attainment calculations (NBA outcome-based education).

Method (all thresholds and weights come from AttainmentConfig):

CO attainment, per course
  CIE   For each student and CO: % = marks scored / max marks, over every
        attempted CIE question mapped to that CO (blank = not attempted, left
        out). The student attains the CO if % >= student_target_pct.
        % of students attaining -> level 0-3 via level thresholds.
  SEE   Each student's university result as a %. Same target and levels.
        SEE has no question-wise CO split, so its level applies to every CO.
  Direct   = cie_weight * CIE level + see_weight * SEE level
  Indirect = mean course-exit-survey rating / survey_scale_max * 3
  Final    = direct_weight * Direct + indirect_weight * Indirect
             (Final = Direct when there is no survey for that CO)

PO / PSO attainment, per course
  PO_j = sum_i(strength_ij * CO_i final) / sum_i(strength_ij)
  over COs mapped to PO_j (strength 1-3). Unmapped POs are reported as None.

PO / PSO attainment, programme
  Mean of the course-level values for each PO over the courses that map to it.
"""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

from .config import AttainmentConfig
from .loaders import CourseData, Issue


def _r(x: float | None, nd: int = 2) -> float | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return round(float(x), nd)


def _threshold(values: pd.Series, cfg: AttainmentConfig) -> float:
    if cfg.student_target_mode == "class_average":
        return float(values.mean()) if len(values) else float("nan")
    return cfg.student_target_pct


def _count_attained(values: pd.Series, threshold: float, cfg: AttainmentConfig) -> int:
    if cfg.student_target_mode == "class_average":
        return int((values > threshold).sum())
    return int((values >= threshold).sum())


def _see_percentages(course: CourseData, cfg: AttainmentConfig) -> pd.Series:
    see = course.see_marks
    pct = pd.Series(float("nan"), index=see.index)
    if "marks" in see.columns:
        maxes = see["max_marks"] if "max_marks" in see.columns else pd.Series(cfg.see_max_marks, index=see.index)
        maxes = maxes.fillna(cfg.see_max_marks)
        pct = see["marks"] / maxes * 100.0
    if "grade" in see.columns:
        grade_map = {k.upper(): v for k, v in cfg.grade_points.items()}
        for idx, grade in see["grade"].items():
            if not math.isnan(pct.loc[idx]):
                continue
            if grade in ("", "NAN"):
                continue
            if grade in grade_map:
                pct.loc[idx] = grade_map[grade]
            else:
                course.issues.append(
                    Issue("warning", "see_marks", f"{see.loc[idx, 'roll_no']}: unknown grade '{grade}', left out.")
                )
    pct.index = see["roll_no"]
    return pct


def student_co_percentages(course: CourseData) -> pd.DataFrame:
    """Rows = roll_no, columns = CO, values = CIE % on that CO (NaN if no attempt)."""
    qmap = course.question_map
    cie = course.cie_marks.set_index("roll_no")
    result = pd.DataFrame(index=cie.index)
    for co in course.cos:
        keys = [k for k, cos in zip(qmap["key"], qmap["co_list"]) if co in cos and k in cie.columns]
        if not keys:
            result[co] = float("nan")
            continue
        scored = cie[keys]
        maxes = qmap.set_index("key").loc[keys, "max_marks"]
        attempted = scored.notna()
        total_scored = scored.fillna(0).sum(axis=1)
        total_max = attempted.mul(maxes, axis=1).sum(axis=1)
        result[co] = (total_scored / total_max.where(total_max > 0)) * 100.0
    return result


def compute_co_attainment(course: CourseData, cfg: AttainmentConfig) -> dict[str, Any]:
    co_pct = student_co_percentages(course)
    see_pct = _see_percentages(course, cfg)
    see_valid = see_pct.dropna()
    see_n = int(len(see_valid))
    see_threshold = _threshold(see_valid, cfg)
    see_att = _count_attained(see_valid, see_threshold, cfg)
    see_share = (see_att / see_n * 100.0) if see_n else float("nan")
    see_level = cfg.level_for(see_share) if see_n else None

    survey = course.survey if course.survey is not None and not course.survey.empty else None

    rows = []
    for co in course.cos:
        col = co_pct[co].dropna() if co in co_pct else pd.Series(dtype=float)
        n = int(len(col))
        cie_threshold = _threshold(col, cfg)
        att = _count_attained(col, cie_threshold, cfg)
        share = (att / n * 100.0) if n else float("nan")
        cie_level = cfg.level_for(share) if n else None

        notes = []
        if cie_level is None and see_level is None:
            direct = None
            notes.append("No CIE or SEE data.")
        elif cie_level is None:
            direct = float(see_level)
            notes.append("No CIE questions mapped; direct attainment uses SEE only.")
        elif see_level is None:
            direct = float(cie_level)
            notes.append("No SEE results; direct attainment uses CIE only.")
        else:
            direct = cfg.cie_weight * cie_level + cfg.see_weight * see_level

        indirect = None
        survey_n = 0
        if survey is not None and co in survey.columns:
            ratings = survey[co].dropna()
            survey_n = int(len(ratings))
            if survey_n:
                indirect = ratings.mean() / cfg.survey_scale_max * 3.0

        if direct is None:
            final = None
        elif indirect is None:
            final = direct
            if survey is not None:
                notes.append("No survey responses for this CO; final = direct.")
        else:
            final = cfg.direct_weight * direct + cfg.indirect_weight * indirect

        rows.append(
            {
                "co": co,
                "cie_student_target_pct": _r(cie_threshold),
                "cie_students_assessed": n,
                "cie_students_attained": att,
                "cie_pct_students_attained": _r(share),
                "cie_level": cie_level,
                "see_student_target_pct": _r(see_threshold),
                "see_students_assessed": see_n,
                "see_students_attained": see_att,
                "see_pct_students_attained": _r(see_share),
                "see_level": see_level,
                "direct_attainment": _r(direct),
                "survey_responses": survey_n,
                "indirect_attainment": _r(indirect),
                "final_attainment": _r(final),
                "target": cfg.target_attainment_level,
                "target_met": bool(final is not None and final >= cfg.target_attainment_level),
                "gap_to_target": _r(cfg.target_attainment_level - final) if final is not None and final < cfg.target_attainment_level else 0.0,
                "notes": " ".join(notes),
            }
        )

    finals = [r["final_attainment"] for r in rows if r["final_attainment"] is not None]
    return {
        "course_code": course.course_code,
        "config_used": cfg.to_dict(),
        "co_attainment": rows,
        "summary": {
            "cos_total": len(rows),
            "cos_meeting_target": sum(1 for r in rows if r["target_met"]),
            "cos_below_target": [r["co"] for r in rows if not r["target_met"]],
            "mean_final_attainment": _r(sum(finals) / len(finals)) if finals else None,
            "students_in_cie": int(len(course.cie_marks)),
            "students_with_see_result": see_n,
        },
        "_student_co_pct": co_pct,
        "_student_see_pct": see_pct,
    }


def compute_po_attainment(course: CourseData, co_result: dict[str, Any]) -> dict[str, Any]:
    finals = {r["co"]: r["final_attainment"] for r in co_result["co_attainment"]}
    matrix = course.co_po_matrix.set_index("co")
    outcomes = course.outcome_columns
    values: dict[str, float | None] = {}
    contributing: dict[str, list[str]] = {}
    for po in outcomes:
        num = 0.0
        den = 0.0
        used = []
        for co, strength in matrix[po].items():
            if strength and finals.get(co) is not None:
                num += strength * finals[co]
                den += strength
                used.append(co)
        values[po] = _r(num / den) if den else None
        contributing[po] = used
    return {
        "course_code": course.course_code,
        "po_attainment": values,
        "contributing_cos": contributing,
        "co_po_matrix": {
            co: {po: int(v) for po, v in row.items()} for co, row in matrix[outcomes].iterrows()
        },
    }


def program_po_attainment(
    course_po_results: list[dict[str, Any]],
    indirect: dict[str, float] | None = None,
    direct_weight: float = 0.8,
    indirect_weight: float = 0.2,
    target: float | None = None,
) -> dict[str, Any]:
    """Direct = mean over courses addressing each PO (NBA SAR Table 3.8.1).

    ``indirect`` (PO -> 0-3 value, from exit/alumni/employer surveys) is
    combined as direct_weight * direct + indirect_weight * indirect
    (Table 3.8.3). POs with no survey value keep overall = direct.
    """
    outcomes: list[str] = []
    for res in course_po_results:
        for po in res["po_attainment"]:
            if po not in outcomes:
                outcomes.append(po)
    direct: dict[str, float | None] = {}
    counts: dict[str, int] = {}
    for po in outcomes:
        vals = [r["po_attainment"].get(po) for r in course_po_results if r["po_attainment"].get(po) is not None]
        direct[po] = _r(sum(vals) / len(vals)) if vals else None
        counts[po] = len(vals)

    overall: dict[str, float | None] = {}
    for po in outcomes:
        d = direct[po]
        i = (indirect or {}).get(po)
        if d is None:
            overall[po] = None
        elif i is None:
            overall[po] = d
        else:
            overall[po] = _r(direct_weight * d + indirect_weight * i)

    result: dict[str, Any] = {
        "direct_po_attainment": direct,
        "indirect_po_attainment": {po: _r((indirect or {}).get(po)) for po in outcomes} if indirect else None,
        "overall_po_attainment": overall,
        "courses_contributing": counts,
        "unaddressed_outcomes": [po for po, v in direct.items() if v is None],
    }
    if target is not None:
        result["target"] = target
        result["below_target"] = [po for po, v in overall.items() if v is not None and v < target]
    return result
