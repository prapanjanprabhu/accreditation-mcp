"""What-if projections and the smallest changes that would close CO attainment gaps.

Everything here is hypothetical planning help: it answers "what would the result be if
N students had reached the target?" and never changes marks or files.

The dashboard (what_if.html) repeats ``evaluate`` in JavaScript so sliders respond at
once. tests/test_what_if.py checks that both give identical results.
"""

from __future__ import annotations

from typing import Any

from .attainment import (
    combine_levels,
    direct_from_levels,
    round_value,
    see_percentages,
    student_co_percentages,
    survey_indirect,
    weighted_po,
)
from .config import AttainmentConfig
from .loaders import CourseData

MAX_CLOSEST = 10


def build_model(course: CourseData, cfg: AttainmentConfig, co_result: dict[str, Any]) -> dict[str, Any]:
    """The counts and settings needed to recompute attainment without the marks."""
    rows = co_result["co_attainment"]
    matrix = course.co_po_matrix.set_index("co")
    return {
        "course_code": course.course_code,
        "settings": {
            "level_pcts": [cfg.level1_pct, cfg.level2_pct, cfg.level3_pct],
            "cie_weight": cfg.cie_weight,
            "see_weight": cfg.see_weight,
            "direct_weight": cfg.direct_weight,
            "indirect_weight": cfg.indirect_weight,
            "target": cfg.target_attainment_level,
            "student_target": f"{cfg.student_target_pct:g}%"
            if cfg.student_target_mode == "fixed"
            else "above the class average",
        },
        "see": {"assessed": rows[0]["see_students_assessed"], "attained": rows[0]["see_students_attained"]}
        if rows
        else {"assessed": 0, "attained": 0},
        "cos": [
            {
                "co": r["co"],
                "assessed": r["cie_students_assessed"],
                "attained": r["cie_students_attained"],
                "indirect": survey_indirect(course, r["co"], cfg),
            }
            for r in rows
        ],
        "outcomes": course.outcome_columns,
        "matrix": {co: {po: int(v) for po, v in row.items()} for co, row in matrix[course.outcome_columns].iterrows()},
    }


def _level(cfg: AttainmentConfig, attained: int, assessed: int) -> int | None:
    return cfg.level_for(attained / assessed * 100.0) if assessed else None


def _final(cfg: AttainmentConfig, cie_level: int | None, see_level: int | None, indirect: float | None) -> float | None:
    return round_value(combine_levels(cfg, direct_from_levels(cfg, cie_level, see_level), indirect))


def _check_count(value: Any, assessed: int, what: str) -> int:
    if not assessed:
        raise ValueError(f"{what}: there are no results to change.")
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= assessed:
        raise ValueError(f"{what}: students attaining must be a whole number from 0 to {assessed} (got {value!r}).")
    return value


def evaluate(
    model: dict[str, Any],
    cfg: AttainmentConfig,
    see_attained: int | None = None,
    cie_attained: dict[str, int] | None = None,
) -> dict[str, Any]:
    """CO and PO attainment if these many students reached the target (default: the actual counts)."""
    cie_attained = cie_attained or {}
    unknown = sorted(set(cie_attained) - {c["co"] for c in model["cos"]})
    if unknown:
        raise ValueError(f"Unknown CO(s): {', '.join(unknown)}. This course has {', '.join(c['co'] for c in model['cos'])}.")

    see = model["see"]
    see_count = see["attained"] if see_attained is None else _check_count(see_attained, see["assessed"], "SEE")
    see_level = _level(cfg, see_count, see["assessed"])
    cos = []
    for c in model["cos"]:
        count = c["attained"]
        if c["co"] in cie_attained:
            count = _check_count(cie_attained[c["co"]], c["assessed"], f"{c['co']} CIE")
        level = _level(cfg, count, c["assessed"])
        final = _final(cfg, level, see_level, c["indirect"])
        met = final is not None and final >= cfg.target_attainment_level
        cos.append({"co": c["co"], "cie_students_attained": count, "cie_level": level, "final_attainment": final, "target_met": met})
    finals = {c["co"]: c["final_attainment"] for c in cos}
    return {
        "see_students_attained": see_count,
        "see_level": see_level,
        "co_attainment": cos,
        "cos_meeting_target": sum(c["target_met"] for c in cos),
        "po_attainment": {
            po: weighted_po({co: row[po] for co, row in model["matrix"].items()}, finals) for po in model["outcomes"]
        },
    }


def _levels_up(cfg: AttainmentConfig, attained: int, assessed: int) -> list[tuple[int | None, int]]:
    """(level, extra students needed) for the current level and each higher one that can be reached."""
    if not assessed:
        return [(None, 0)]
    current = _level(cfg, attained, assessed)
    steps = [(current, 0)]
    for count in range(attained + 1, assessed + 1):
        level = _level(cfg, count, assessed)
        if level > steps[-1][0]:
            steps.append((level, count - attained))
    return steps


def _closest(percentages, threshold: float | None, needed: int) -> list[float]:
    """Scores of the students nearest below the target, best first. No roll numbers."""
    if threshold is None or not needed:
        return []
    below = percentages.dropna()
    below = below[below < threshold] if len(below) else below
    return [round(float(v), 1) for v in below.sort_values(ascending=False).head(min(needed, MAX_CLOSEST))]


def find_gaps(course: CourseData, cfg: AttainmentConfig, co_result: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    """For each CO below target, the fewest extra students who would have to reach the student target."""
    target = cfg.target_attainment_level
    see_steps = _levels_up(cfg, model["see"]["attained"], model["see"]["assessed"])
    rows = {r["co"]: r for r in co_result["co_attainment"]}
    co_pct = student_co_percentages(course)
    see_pct = see_percentages(course, cfg)

    gaps = []
    for c in model["cos"]:
        row = rows[c["co"]]
        if row["target_met"]:
            continue
        options = []
        for cie_level, extra_cie in _levels_up(cfg, c["attained"], c["assessed"]):
            for see_level, extra_see in see_steps:
                final = _final(cfg, cie_level, see_level, c["indirect"])
                if final is not None and final >= target:
                    options.append(
                        {
                            "extra_cie_students": extra_cie,
                            "extra_see_students": extra_see,
                            "cie_level": cie_level,
                            "see_level": see_level,
                            "final_attainment": final,
                        }
                    )

        def cheapest(choices):
            return min(choices, key=lambda o: (o["extra_cie_students"] + o["extra_see_students"], o["extra_see_students"]), default=None)

        best = cheapest(options)
        entry = {
            "co": c["co"],
            "final_attainment": row["final_attainment"],
            "gap_to_target": row["gap_to_target"] if row["final_attainment"] is not None else None,
            "smallest_change": best,
            "through_cie_only": cheapest([o for o in options if not o["extra_see_students"]]),
            "through_see_only": cheapest([o for o in options if not o["extra_cie_students"]]),
        }
        if best:
            entry["closest_cie_scores_pct"] = _closest(co_pct[c["co"]], row["cie_student_target_pct"], best["extra_cie_students"])
        elif row["final_attainment"] is None:
            entry["reason"] = "There are no CIE or SEE results for this CO."
        else:
            entry["reason"] = "Not reachable even if every student attains, because of the survey rating and weights."
        gaps.append(entry)

    see_options = []
    for level, extra in see_steps[1:]:
        result = evaluate(model, cfg, see_attained=model["see"]["attained"] + extra)
        see_options.append(
            {
                "extra_students": extra,
                "see_level": level,
                "cos_meeting_target": [c["co"] for c in result["co_attainment"] if c["target_met"]],
                "closest_see_scores_pct": _closest(see_pct, rows[model["cos"][0]["co"]]["see_student_target_pct"], extra),
            }
        )
    gaps.sort(key=lambda g: (g["smallest_change"] is None, sum(
        (g["smallest_change"] or {}).get(k, 0) for k in ("extra_cie_students", "extra_see_students"))))
    return {
        "target": target,
        "cos_total": len(model["cos"]),
        "cos_meeting_target": sum(r["target_met"] for r in rows.values()),
        "gaps": gaps,
        "see_improvements": see_options,
    }
