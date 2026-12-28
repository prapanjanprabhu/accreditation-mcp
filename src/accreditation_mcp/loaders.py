"""Read a course's OBE data from a folder of CSV/XLSX files or from one workbook.

Expected tables (names are case-insensitive; files may be .csv or .xlsx):

question_map   assessment, question, co, max_marks, [choice]
               One row per question. ``co`` may list several COs ("CO1,CO2");
               the question then counts fully toward each of them.
               ``choice`` marks either/or questions: give the alternatives of
               one assessment the same value (e.g. 11 for 11a and 11b). If a
               student has marks in more than one, only the best counts.

cie_marks      roll_no, [name], then one column per question named
               ``<assessment>.<question>`` (e.g. ``CIA1.Q3``).
               Blank / AB / - means "not attempted" and is left out of both
               scored and maximum marks. That handles either/or questions and
               absentees. Enter 0 for a question attempted and scored zero.

see_marks      roll_no, marks, [max_marks]   or   roll_no, grade
               University / end-semester result. Applies to every CO.
               AB = absent (see the ``see_absent`` setting); blank = no result,
               left out.

survey         (optional) one row per respondent, one column per CO, ratings
               on a 1..survey_scale_max scale (course exit survey).

co_po_matrix   co, PO1..PO11 (or PO12), PSO1.. with values 0-3 (blank or - = 0).

course_config.json (folder) or a ``config`` sheet with key/value columns
               (optional) overrides attainment settings for this course.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from .config import AttainmentConfig, read_config_file

TABLES = ("question_map", "cie_marks", "see_marks", "survey", "co_po_matrix")
REQUIRED = ("question_map", "cie_marks", "see_marks", "co_po_matrix")
BLANK_TOKENS = {"", "AB", "A", "-", "NA", "N/A", "ABSENT", "NAN", "NONE"}
ABSENT_MARKS = {"AB", "A", "ABSENT"}
ABSENT_GRADES = {"AB", "ABSENT"}  # "A" is a grade


@dataclass
class Issue:
    severity: str  # "error" | "warning"
    table: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "table": self.table, "message": self.message}


@dataclass
class CourseData:
    source: str
    course_code: str
    question_map: pd.DataFrame
    cie_marks: pd.DataFrame
    see_marks: pd.DataFrame
    co_po_matrix: pd.DataFrame
    survey: pd.DataFrame | None = None
    config_overrides: dict[str, Any] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)

    @property
    def cos(self) -> list[str]:
        """COs in the order they appear in the CO-PO matrix, then any extra from the question map."""
        ordered = list(self.co_po_matrix["co"])
        for co_list in self.question_map["co_list"]:
            for co in co_list:
                if co not in ordered:
                    ordered.append(co)
        return ordered

    @property
    def outcome_columns(self) -> list[str]:
        return [c for c in self.co_po_matrix.columns if c != "co"]


# ----------------------------------------------------------------- helpers


def normalise_co(value: Any) -> str:
    text = re.sub(r"\s+", "", str(value)).upper()
    m = re.fullmatch(r"CO\.?(\d+)", text)
    if m:
        return f"CO{int(m.group(1))}"
    if text.isdigit():
        return f"CO{int(text)}"
    return text


def normalise_outcome(value: Any) -> str:
    text = re.sub(r"\s+", "", str(value)).upper()
    m = re.fullmatch(r"(PSO|PO)\.?(\d+)", text)
    return f"{m.group(1)}{int(m.group(2))}" if m else text


def _clean_header(value: Any) -> str:
    return re.sub(r"\s+", "_", str(value).strip().lower())


def _to_number(value: Any) -> float:
    if value is None:
        return float("nan")
    text = str(value).strip()
    if text.upper() in BLANK_TOKENS:
        return float("nan")
    try:
        number = float(text)
    except ValueError:
        return float("nan")
    return number if math.isfinite(number) else float("nan")


def parse_numbers(values: pd.Series, labels: pd.Series, table: str, what: str, issues: list[Issue]) -> pd.Series:
    """Convert a column to numbers, reporting every entry that is neither a number nor blank."""
    numbers = values.apply(_to_number).astype(float)
    for value, number, label in zip(values, numbers, labels):
        if math.isnan(number) and str(value).strip().upper() not in BLANK_TOKENS:
            issues.append(Issue("error", table, f"{label}: {what} '{str(value).strip()}' is not a number."))
    return numbers


def response_labels(df: pd.DataFrame) -> pd.Series:
    return pd.Series([f"Response {i}" for i in range(1, len(df) + 1)], index=df.index, dtype=object)


def check_ratings(ratings: pd.DataFrame, scale_max: float, table: str = "survey") -> list[Issue]:
    issues = []
    labels = response_labels(ratings)
    for c in ratings.columns:
        for idx in ratings.index[(ratings[c] < 1) | (ratings[c] > scale_max)]:
            issues.append(
                Issue("error", table, f"{labels[idx]}: {c} rating {ratings.loc[idx, c]:g} is outside 1 to {scale_max:g}.")
            )
    return issues


def _roll(value: Any) -> str:
    text = str(value).strip()
    return text[:-2] if text.endswith(".0") and text[:-2].isdigit() else text


def _reject_xls(path: Path) -> None:
    if path.suffix.lower() == ".xls":
        raise ValueError(f"{path.name} is in the old .xls format. Open it in Excel and save it as .xlsx.")


def read_table(path: Path) -> pd.DataFrame:
    _reject_xls(path)
    if path.suffix.lower() == ".csv":
        return pd.read_csv(path, dtype=str, keep_default_na=False)
    return pd.read_excel(path, dtype=str, keep_default_na=False)


def _find_file(folder: Path, stem: str) -> Path | None:
    # .xls last: it is only picked (and then rejected with advice) if nothing else matches.
    for candidate in sorted(folder.iterdir(), key=lambda f: (f.suffix.lower() == ".xls", f.name)):
        if candidate.is_file() and candidate.stem.lower() == stem and candidate.suffix.lower() in (
            ".csv",
            ".xlsx",
            ".xls",
        ):
            return candidate
    return None


# ----------------------------------------------------------------- loading


def load_course(path: str | Path) -> CourseData:
    p = Path(path).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"Course path not found: {p}")

    raw: dict[str, pd.DataFrame] = {}
    config: dict[str, Any] = {}

    if p.is_dir():
        for name in TABLES:
            f = _find_file(p, name)
            if f is not None:
                raw[name] = read_table(f)
        config = read_config_file(p / "course_config.json")
        course_code = p.name
    elif p.suffix.lower() in (".xlsx", ".xlsm", ".xls"):
        _reject_xls(p)
        sheets = pd.read_excel(p, sheet_name=None, dtype=str, keep_default_na=False)
        by_lower = {k.strip().lower(): v for k, v in sheets.items()}
        for name in TABLES:
            if name in by_lower:
                raw[name] = by_lower[name]
        if "config" in by_lower:
            cfg_df = by_lower["config"]
            cfg_df.columns = [_clean_header(c) for c in cfg_df.columns]
            for _, row in cfg_df.iterrows():
                key = str(row.get("key", "")).strip()
                if key:
                    val = str(row.get("value", "")).strip()
                    try:
                        config[key] = json.loads(val)
                    except json.JSONDecodeError:
                        config[key] = val
        course_code = p.stem
    else:
        raise ValueError("Course path must be a folder of CSV/XLSX files or a single .xlsx workbook.")

    missing = [t for t in REQUIRED if t not in raw]
    if missing:
        raise ValueError(
            f"Missing required table(s): {', '.join(missing)}. "
            f"Expected files/sheets named: {', '.join(REQUIRED)} (survey optional)."
        )

    issues: list[Issue] = []
    qmap = _parse_question_map(raw["question_map"], issues)
    cie = _parse_cie(raw["cie_marks"], qmap, issues)
    see = _parse_see(raw["see_marks"], issues)
    matrix = _parse_matrix(raw["co_po_matrix"], issues)
    survey = _parse_survey(raw["survey"], issues) if "survey" in raw else None

    course = CourseData(
        source=str(p),
        course_code=str(config.pop("course_code", course_code)),
        question_map=qmap,
        cie_marks=cie,
        see_marks=see,
        co_po_matrix=matrix,
        survey=survey,
        config_overrides=config,
        issues=issues,
    )
    _cross_check(course)
    return course


def _parse_question_map(df: pd.DataFrame, issues: list[Issue]) -> pd.DataFrame:
    df = df.copy()
    df.columns = [_clean_header(c) for c in df.columns]
    needed = {"assessment", "question", "co", "max_marks"}
    if not needed.issubset(df.columns):
        raise ValueError(f"question_map needs columns {sorted(needed)}; found {list(df.columns)}")
    df = df[df["assessment"].astype(str).str.strip() != ""].copy()
    df["assessment"] = df["assessment"].astype(str).str.strip()
    df["question"] = df["question"].astype(str).str.strip()
    df["key"] = df["assessment"] + "." + df["question"]
    df["co_list"] = df["co"].astype(str).apply(
        lambda s: [normalise_co(x) for x in re.split(r"[,/;&]+", s) if x.strip()]
    )
    df["max_marks"] = df["max_marks"].apply(_to_number)

    if "choice" in df.columns:
        choice = df["choice"].astype(str).str.strip()
        df["choice"] = (df["assessment"] + "." + choice).where(choice != "", "")
    else:
        df["choice"] = ""
    sizes = df.loc[df["choice"] != "", "choice"].value_counts()
    for group in sorted(sizes.index[sizes == 1]):
        issues.append(Issue("warning", "question_map", f"Choice {group} has only one question, so there is no alternative."))

    bad_max = df[df["max_marks"].isna() | (df["max_marks"] <= 0)]
    for key in bad_max["key"]:
        issues.append(Issue("error", "question_map", f"{key}: max_marks must be a positive number."))
    no_co = df[df["co_list"].apply(len) == 0]
    for key in no_co["key"]:
        issues.append(Issue("error", "question_map", f"{key}: no CO given."))
    dupes = df[df["key"].duplicated()]["key"].unique()
    for key in dupes:
        issues.append(Issue("error", "question_map", f"{key} appears more than once."))
    return df.reset_index(drop=True)


def _parse_cie(df: pd.DataFrame, qmap: pd.DataFrame, issues: list[Issue]) -> pd.DataFrame:
    df = df.copy()
    rename = {}
    for c in df.columns:
        low = _clean_header(c)
        if low in ("roll_no", "rollno", "roll", "register_no", "reg_no", "regno", "register_number"):
            rename[c] = "roll_no"
        elif low in ("name", "student_name"):
            rename[c] = "name"
        else:
            rename[c] = str(c).strip()
    df = df.rename(columns=rename)
    if "roll_no" not in df.columns:
        raise ValueError("cie_marks needs a roll_no (or register_no) column.")
    df["roll_no"] = df["roll_no"].apply(_roll)
    df = df[df["roll_no"] != ""]

    keys = set(qmap["key"])
    mark_cols = [c for c in df.columns if c not in ("roll_no", "name")]
    unknown = [c for c in mark_cols if c not in keys]
    for c in unknown:
        issues.append(
            Issue("warning", "cie_marks", f"Column '{c}' is not in question_map and will be ignored.")
        )
    used = [c for c in mark_cols if c in keys]
    missing_cols = sorted(keys - set(used))
    for c in missing_cols:
        issues.append(Issue("warning", "cie_marks", f"Question '{c}' from question_map has no marks column."))

    out = df[["roll_no"] + used].copy()
    for c in used:
        out[c] = parse_numbers(df[c], df["roll_no"], "cie_marks", f"{c} mark", issues)
        mx = float(qmap.loc[qmap["key"] == c, "max_marks"].iloc[0])
        over = out[out[c] > mx]
        for roll in over["roll_no"]:
            issues.append(Issue("error", "cie_marks", f"{roll}: {c} mark exceeds max_marks ({mx:g})."))
        neg = out[out[c] < 0]
        for roll in neg["roll_no"]:
            issues.append(Issue("error", "cie_marks", f"{roll}: {c} mark is negative."))

    _apply_choices(out, used, qmap, issues)

    dupes = out[out["roll_no"].duplicated()]["roll_no"].unique()
    for r in dupes:
        issues.append(Issue("error", "cie_marks", f"Roll number {r} appears more than once."))
    return out.reset_index(drop=True)


def _apply_choices(marks: pd.DataFrame, used: list[str], qmap: pd.DataFrame, issues: list[Issue]) -> None:
    """Keep only the best answer in each either/or choice; warn about likely undeclared ones."""
    questions = qmap.drop_duplicates("key").set_index("key").loc[used]
    questions = questions[questions["max_marks"] > 0]

    for group, members in questions[questions["choice"] != ""].groupby("choice", sort=False):
        keys = list(members.index)
        answered = marks[keys].notna()
        for idx in marks.index[answered.sum(axis=1) > 1]:
            best = (marks.loc[idx, keys].astype(float) / members["max_marks"]).idxmax()
            extra = [k for k in keys if answered.loc[idx, k] and k != best]
            marks.loc[idx, extra] = float("nan")
            issues.append(
                Issue(
                    "warning",
                    "cie_marks",
                    f"{marks.loc[idx, 'roll_no']}: marks in more than one option of choice {group}; "
                    f"counted {best}, ignored {', '.join(extra)}.",
                )
            )

    # Without a choice value, "11a"/"11b" may be alternatives or sub-parts. If most
    # students answered just one, they are probably alternatives.
    open_questions = questions[questions["choice"] == ""]
    for key in open_questions.index:
        if not re.search(r"\da$", key, re.IGNORECASE):
            continue
        other = next((k for k in open_questions.index if k.lower() == key[:-1].lower() + "b"), None)
        if other is None or questions.loc[key, "max_marks"] != questions.loc[other, "max_marks"]:
            continue
        a, b = marks[key].notna(), marks[other].notna()
        both, one = int((a & b).sum()), int((a ^ b).sum())
        if both and one > both:
            issues.append(
                Issue(
                    "warning",
                    "cie_marks",
                    f"{key} and {other} look like an either/or choice, but {both} student(s) have marks in both and "
                    "both were counted. If they are alternatives, give them the same value in a 'choice' column "
                    "of question_map.",
                )
            )


def _parse_see(df: pd.DataFrame, issues: list[Issue]) -> pd.DataFrame:
    df = df.copy()
    df.columns = [_clean_header(c) for c in df.columns]
    for alias in ("rollno", "roll", "register_no", "reg_no", "regno", "register_number"):
        if alias in df.columns and "roll_no" not in df.columns:
            df = df.rename(columns={alias: "roll_no"})
    if "roll_no" not in df.columns:
        raise ValueError("see_marks needs a roll_no (or register_no) column.")
    if "marks" not in df.columns and "grade" not in df.columns:
        raise ValueError("see_marks needs either a 'marks' or a 'grade' column.")
    df["roll_no"] = df["roll_no"].apply(_roll)
    df = df[df["roll_no"] != ""].copy()
    absent = pd.Series(False, index=df.index)
    if "marks" in df.columns:
        absent |= df["marks"].astype(str).str.strip().str.upper().isin(ABSENT_MARKS)
        df["marks"] = parse_numbers(df["marks"], df["roll_no"], "see_marks", "mark", issues)
        for roll in df.loc[df["marks"] < 0, "roll_no"]:
            issues.append(Issue("error", "see_marks", f"{roll}: mark is negative."))
    if "max_marks" in df.columns:
        df["max_marks"] = parse_numbers(df["max_marks"], df["roll_no"], "see_marks", "max_marks", issues)
        for roll in df.loc[df["max_marks"] <= 0, "roll_no"]:
            issues.append(Issue("error", "see_marks", f"{roll}: max_marks must be a positive number."))
    if "grade" in df.columns:
        df["grade"] = df["grade"].astype(str).str.strip().str.upper()
        no_mark = df["marks"].isna() if "marks" in df.columns else True
        absent |= df["grade"].isin(ABSENT_GRADES) & no_mark
    df["absent"] = absent
    dupes = df[df["roll_no"].duplicated()]["roll_no"].unique()
    for r in dupes:
        issues.append(Issue("error", "see_marks", f"Roll number {r} appears more than once."))
    return df.reset_index(drop=True)


def _parse_matrix(df: pd.DataFrame, issues: list[Issue]) -> pd.DataFrame:
    df = df.copy()
    first = df.columns[0]
    df = df.rename(columns={first: "co"})
    df.columns = ["co"] + [normalise_outcome(c) for c in df.columns[1:]]
    df = df[df["co"].astype(str).str.strip() != ""].copy()
    df["co"] = df["co"].apply(normalise_co)
    for c in df.columns[1:]:
        vals = parse_numbers(df[c], df["co"] + " x " + c, "co_po_matrix", "value", issues).fillna(0.0)
        bad = df.loc[~vals.isin([0.0, 1.0, 2.0, 3.0]), "co"]
        for co in bad:
            issues.append(Issue("error", "co_po_matrix", f"{co} x {c}: value must be 0, 1, 2, 3 or blank."))
        df[c] = vals
    dupes = df[df["co"].duplicated()]["co"].unique()
    for co in dupes:
        issues.append(Issue("error", "co_po_matrix", f"{co} appears more than once."))
    return df.reset_index(drop=True)


def _parse_survey(df: pd.DataFrame, issues: list[Issue]) -> pd.DataFrame:
    df = df.copy()
    keep = {}
    for c in df.columns:
        norm = normalise_co(c)
        if re.fullmatch(r"CO\d+", norm):
            keep[c] = norm
    if not keep:
        issues.append(Issue("warning", "survey", "No CO columns (CO1, CO2, ...) found; survey ignored."))
        return pd.DataFrame()
    out = df[list(keep)].rename(columns=keep)
    for c in out.columns:
        out[c] = parse_numbers(out[c], response_labels(out), "survey", f"{c} rating", issues)
    return out.reset_index(drop=True)


def check_against_config(course: CourseData, cfg: AttainmentConfig) -> list[Issue]:
    """Checks that depend on the settings in force: SEE maximum, grades and survey scale."""
    issues: list[Issue] = []
    see = course.see_marks
    if "marks" in see.columns:
        maxes = see_maximums(see, cfg)
        for idx in see.index[(see["marks"] > maxes) & (maxes > 0)]:
            issues.append(
                Issue("error", "see_marks", f"{see.loc[idx, 'roll_no']}: mark {see.loc[idx, 'marks']:g} exceeds max_marks ({maxes[idx]:g}).")
            )
    if "grade" in see.columns:
        known = {str(g).upper() for g in cfg.grade_points} | {"", "NAN"}
        unused = see["absent"] | (see["marks"].notna() if "marks" in see.columns else False)
        for idx in see.index[~see["grade"].isin(known) & ~unused]:
            issues.append(
                Issue("warning", "see_marks", f"{see.loc[idx, 'roll_no']}: unknown grade '{see.loc[idx, 'grade']}', left out.")
            )
    if course.survey is not None and not course.survey.empty:
        issues += check_ratings(course.survey, cfg.survey_scale_max)
    return issues


def see_maximums(see: pd.DataFrame, cfg: AttainmentConfig) -> pd.Series:
    """Each student's SEE maximum; the see_max_marks setting fills any gap."""
    if "max_marks" in see.columns:
        return see["max_marks"].fillna(cfg.see_max_marks)
    return pd.Series(float(cfg.see_max_marks), index=see.index)


def _cross_check(course: CourseData) -> None:
    issues = course.issues
    matrix_cos = set(course.co_po_matrix["co"])
    map_cos = {co for cos in course.question_map["co_list"] for co in cos}
    for co in sorted(map_cos - matrix_cos):
        issues.append(Issue("error", "co_po_matrix", f"{co} is assessed in question_map but has no row in the matrix."))
    for co in sorted(matrix_cos - map_cos):
        issues.append(
            Issue("warning", "question_map", f"{co} has no questions mapped to it, so its CIE attainment cannot be measured.")
        )
    cie_rolls = set(course.cie_marks["roll_no"])
    see_rolls = set(course.see_marks["roll_no"])
    only_cie = cie_rolls - see_rolls
    only_see = see_rolls - cie_rolls
    if only_cie:
        issues.append(Issue("warning", "see_marks", f"{len(only_cie)} student(s) have CIE marks but no SEE result: {', '.join(sorted(only_cie)[:10])}"))
    if only_see:
        issues.append(Issue("warning", "cie_marks", f"{len(only_see)} student(s) have an SEE result but no CIE marks: {', '.join(sorted(only_see)[:10])}"))
    if course.survey is not None and not course.survey.empty:
        for co in sorted(set(course.survey.columns) - matrix_cos):
            issues.append(Issue("warning", "survey", f"Survey column {co} is not a CO in the matrix."))
