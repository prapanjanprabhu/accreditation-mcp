"""Attainment settings.

Every college fixes its own targets and weights in its OBE policy, so all of
these are defaults only. They can be overridden in three places, later ones
winning:

1. built-in defaults below
2. a ``course_config.json`` file inside the course folder (or a sheet named
   ``config`` with ``key``/``value`` columns inside the course workbook)
3. the ``overrides`` argument passed to a tool call
"""

from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any


# Settings that must lie between 0 and the given maximum.
_RANGES = {
    "student_target_pct": 100,
    "level3_pct": 100,
    "level2_pct": 100,
    "level1_pct": 100,
    "cie_weight": 1,
    "see_weight": 1,
    "direct_weight": 1,
    "indirect_weight": 1,
    "target_attainment_level": 3,
}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


@dataclass
class AttainmentConfig:
    # How the per-student target is set:
    #   "fixed"         a student attains a CO when they score at least
    #                   student_target_pct % on the questions mapped to it
    #   "class_average" a student attains a CO when they score above the
    #                   class average % for that CO (NBA SAR allows this form)
    student_target_mode: str = "fixed"
    student_target_pct: float = 60.0

    # Attainment level thresholds: % of students who attained the CO.
    # >= level3_pct -> 3, >= level2_pct -> 2, >= level1_pct -> 1, else 0.
    level3_pct: float = 70.0
    level2_pct: float = 60.0
    level1_pct: float = 50.0

    # Direct attainment = cie_weight * CIE level + see_weight * SEE level.
    # Defaults follow a 40 internal / 60 external split.
    cie_weight: float = 0.4
    see_weight: float = 0.6

    # Final attainment = direct_weight * direct + indirect_weight * indirect.
    # If no course-exit survey is supplied, final = direct.
    direct_weight: float = 0.8
    indirect_weight: float = 0.2

    # Course-exit survey rating scale (indirect attainment is the mean rating
    # rescaled to 0-3).
    survey_scale_max: float = 5.0

    # Target CO attainment level the department has set for the course.
    target_attainment_level: float = 2.0

    # Maximum marks for the university / end-semester exam when the SEE file
    # has no max_marks column.
    see_max_marks: float = 100.0

    # Students marked absent (AB) in the SEE file, as a mark or as a grade:
    #   "not_attained"  counted as assessed with 0 %
    #   "exclude"       left out of the SEE calculation
    # A blank mark or grade means "no result" and is always left out.
    see_absent: str = "not_attained"

    # Grade -> % mapping used when the SEE file has a ``grade`` column instead
    # of marks. Defaults are 10-point grade points x 10.
    grade_points: dict[str, float] = field(
        default_factory=lambda: {
            "O": 100.0,
            "A+": 90.0,
            "A": 80.0,
            "B+": 70.0,
            "B": 60.0,
            "C": 50.0,
            "U": 0.0,
            "RA": 0.0,
            "F": 0.0,
        }
    )

    def level_for(self, pct_students: float) -> int:
        if pct_students >= self.level3_pct:
            return 3
        if pct_students >= self.level2_pct:
            return 2
        if pct_students >= self.level1_pct:
            return 1
        return 0

    def validate(self) -> list[str]:
        problems = self._bad_values()
        if problems:  # the checks below compare numbers
            return problems
        if self.student_target_mode not in ("fixed", "class_average"):
            problems.append("student_target_mode must be 'fixed' or 'class_average'.")
        if self.see_absent not in ("not_attained", "exclude"):
            problems.append("see_absent must be 'not_attained' or 'exclude'.")
        if not (self.level1_pct <= self.level2_pct <= self.level3_pct):
            problems.append("Level thresholds must satisfy level1_pct <= level2_pct <= level3_pct.")
        if abs(self.cie_weight + self.see_weight - 1.0) > 1e-6:
            problems.append(f"cie_weight + see_weight must be 1 (got {self.cie_weight + self.see_weight}).")
        if abs(self.direct_weight + self.indirect_weight - 1.0) > 1e-6:
            problems.append(
                f"direct_weight + indirect_weight must be 1 (got {self.direct_weight + self.indirect_weight})."
            )
        return problems

    def _bad_values(self) -> list[str]:
        problems = []
        for name in ("see_max_marks", "survey_scale_max"):
            value = getattr(self, name)
            if not _is_number(value) or value <= 0:
                problems.append(f"{name} must be a positive number (got {value!r}).")
        for name, top in _RANGES.items():
            value = getattr(self, name)
            if not _is_number(value) or not 0 <= value <= top:
                problems.append(f"{name} must be a number from 0 to {top} (got {value!r}).")
        if not isinstance(self.grade_points, dict):
            problems.append("grade_points must map each grade to a percentage.")
        else:
            for grade, value in self.grade_points.items():
                if not _is_number(value) or not 0 <= value <= 100:
                    problems.append(f"grade_points['{grade}'] must be a number from 0 to 100 (got {value!r}).")
        return problems

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_FIELD_NAMES = {f.name for f in fields(AttainmentConfig)}


def build_config(*layers: dict[str, Any] | None) -> AttainmentConfig:
    merged: dict[str, Any] = {}
    for layer in layers:
        if not layer:
            continue
        unknown = set(layer) - _FIELD_NAMES
        if unknown:
            raise ValueError(f"Unknown config keys: {sorted(unknown)}. Valid keys: {sorted(_FIELD_NAMES)}")
        merged.update(layer)
    cfg = AttainmentConfig(**merged)
    problems = cfg.validate()
    if problems:
        raise ValueError(" ".join(problems))
    return cfg


def read_config_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8-sig"))  # Notepad may add a BOM
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must hold settings as {{\"name\": value}}.")
    return data
