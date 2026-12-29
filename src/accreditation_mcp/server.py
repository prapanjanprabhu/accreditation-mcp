"""MCP server: NBA/NAAC outcome-based-education helper for Indian colleges.

Run locally (Claude Desktop / Claude Code):   accreditation-mcp
Run over HTTP (shared on a college network):  accreditation-mcp --http --port 8765

Set ACCREDITATION_MCP_ROOT to a folder to stop the server reading or writing
anything outside it (required for HTTP mode unless --no-root is given).
"""

from __future__ import annotations

import argparse
import functools
import os
import re
from pathlib import Path
from typing import Any

import pandas as pd

try:  # mcp >= 2.0
    from mcp.server.mcpserver import MCPServer as _Server
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore
    from mcp.server.fastmcp.exceptions import ToolError  # type: ignore

from mcp.types import ToolAnnotations

from . import __version__
from . import attainment as attainment_module
from .attainment import compute_co_attainment, compute_po_attainment, program_po_attainment
from .config import AttainmentConfig, build_config
from .evidence import get_framework, list_frameworks, map_evidence
from .loaders import (
    REQUIRED,
    TABLES,
    CourseData,
    check_against_config,
    check_ratings,
    load_course,
    normalise_outcome,
    parse_numbers,
    read_table,
    response_labels,
)
from .what_if import build_model, evaluate, find_gaps
from .report import _style_sheet, export_workbook, neutralise_formulas

INSTRUCTIONS = """\
Tools for NBA (SAR) and NAAC accreditation work in Indian colleges.

Typical flow for a course:
1. describe_input_format, or create_course_template to give faculty a blank workbook.
2. validate_course_data on the filled workbook/folder; fix every "error".
   Attainment is not computed while a course has errors.
3. compute_course_attainment for CO and course-level PO/PSO attainment
   (pass export_path to save an Excel evidence file for SAR criterion 3).
4. If COs miss the target, find_attainment_gaps gives the smallest change that would reach
   it, and show_what_if_dashboard lets the user explore changes interactively. Both are for
   planning teaching support; never suggest altering marks or ratings to match them.
5. compute_program_attainment over all courses for programme PO/PSO attainment.

For evidence: list_frameworks, get_criteria, then map_evidence_folder to see which
criteria have supporting files and which have none.

Attainment targets, level thresholds and weights differ between colleges. Ask the
user for their department's OBE policy values if they have not been given, and
pass them as overrides. Present results as computed; do not invent numbers.
"""

import inspect as _inspect

_kwargs: dict[str, Any] = {"name": "accreditation-mcp", "instructions": INSTRUCTIONS}
if "version" in _inspect.signature(_Server.__init__).parameters:
    _kwargs["version"] = __version__

# Interactive dashboard (MCP Apps). Clients or mcp versions without it get the same tool as text.
WHAT_IF_URI = "ui://accreditation/what-if.html"
try:
    from mcp.server.apps import APP_MIME_TYPE, Apps
except ImportError:  # mcp 1.x
    Apps = None  # type: ignore
if Apps is not None:
    _kwargs["extensions"] = [Apps()]
mcp = _Server(**_kwargs)
if Apps is not None:
    from mcp.server.mcpserver.resources import TextResource

    mcp.add_resource(
        TextResource(
            uri=WHAT_IF_URI,
            name="what-if-dashboard",
            title="Attainment what-if dashboard",
            mime_type=APP_MIME_TYPE,
            meta={"ui": {"prefersBorder": True}},
            text=Path(__file__).with_name("what_if.html").read_text(encoding="utf-8"),
        )
    )


# ----------------------------------------------------------------- helpers


def tool(title: str, *, read_only: bool, ui: str | None = None):
    """Register a tool; expected failures reach the client with their message.

    Tools that can write are labelled destructive because overwrite=true replaces a file.
    """
    hints = {"title": title, "readOnlyHint": read_only, "destructiveHint": not read_only, "openWorldHint": False}
    options: dict[str, Any] = {"title": title, "annotations": ToolAnnotations.model_validate(hints)}
    if ui and Apps is not None:
        options["meta"] = {"ui": {"resourceUri": ui}}

    def register(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (FileNotFoundError, ValueError, KeyError, PermissionError) as exc:
                raise ToolError(str(exc)) from exc

        return mcp.tool(**options)(wrapper)

    return register


def _root() -> Path | None:
    root = os.environ.get("ACCREDITATION_MCP_ROOT")
    return Path(root).expanduser().resolve() if root else None


def _safe_path(path: str) -> Path:
    p = Path(path).expanduser()
    root = _root()
    if root is not None:
        if not p.is_absolute():
            p = root / p
        resolved = p.resolve()
        if resolved != root and root not in resolved.parents:
            raise ValueError(f"Path {path} is outside the allowed folder {root}.")
        return resolved
    return p.resolve()


def _output_path(path: str, overwrite: bool, sources: list[Path] | None = None) -> Path:
    """Resolve where to write a workbook, refusing to destroy existing files.

    An input file is never replaced, even with overwrite=True.
    """
    out = _safe_path(path)
    if out.suffix.lower() != ".xlsx":
        out = out.with_suffix(".xlsx")
    if not out.exists():
        return out
    for src in sources or []:
        is_table = src.is_dir() and out.stem.lower() in TABLES and out.parent.samefile(src)
        if is_table or out.samefile(src):
            raise ValueError(f"{out} is an input file for this calculation. Choose a different output path.")
    if not overwrite:
        raise ValueError(f"{out} already exists. Choose another path, or pass overwrite=true to replace it.")
    return out


def _require_valid(course: CourseData) -> None:
    errors = [f"{i.table}: {i.message}" for i in course.issues if i.severity == "error"]
    if errors:
        more = f" ... and {len(errors) - 10} more." if len(errors) > 10 else ""
        raise ValueError(
            f"{course.course_code}: attainment not computed because the data has {len(errors)} error(s). "
            f"Fix these first (validate_course_data lists them all): {' '.join(errors[:10])}{more}"
        )


def _read_program_survey(path: Path, scale_max: float) -> dict[str, float]:
    """Mean PO/PSO ratings rescaled to 0-3."""
    df = read_table(path)
    df.columns = [normalise_outcome(c) for c in df.columns]
    ratings = df[[c for c in df.columns if re.fullmatch(r"(PO|PSO)\d+", c)]].copy()
    issues = []
    for c in ratings.columns:
        ratings[c] = parse_numbers(ratings[c], response_labels(ratings), "program survey", f"{c} rating", issues)
    issues += check_ratings(ratings, scale_max, "program survey")
    if issues:
        more = f" ... and {len(issues) - 10} more." if len(issues) > 10 else ""
        raise ValueError(f"Program survey has {len(issues)} error(s): {' '.join(i.message for i in issues[:10])}{more}")
    return {c: float(ratings[c].mean() / scale_max * 3.0) for c in ratings.columns if ratings[c].notna().any()}


def _public(result: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in result.items() if not k.startswith("_")}


def _is_course(p: Path) -> bool:
    if p.is_file():
        return p.suffix.lower() in (".xlsx", ".xlsm", ".xls")  # .xls is reported, not skipped
    names = {f.stem.lower() for f in p.iterdir() if f.is_file()}
    return all(t in names for t in REQUIRED)


def _expand_courses(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for raw in paths:
        p = _safe_path(raw)
        if not p.exists():
            raise FileNotFoundError(f"Not found: {raw}")
        if p.is_dir() and not _is_course(p):
            children = sorted(c for c in p.iterdir() if not c.name.startswith(("~", ".")))
            found = [c for c in children if (c.is_dir() and _is_course(c)) or (c.is_file() and _is_course(c))]
            if not found:
                raise ValueError(f"{raw} is neither a course nor a folder of courses.")
            out.extend(found)
        else:
            out.append(p)
    return list(dict.fromkeys(out))  # a course listed twice counts once


def _require_distinct_courses(sources: list[tuple[str, Path]]) -> None:
    seen: dict[str, Path] = {}
    for code, path in sources:
        key = code.strip().upper()
        if key in seen:
            raise ValueError(
                f"Course code {code} is used by both {seen[key]} and {path}, so it would count twice in the "
                "programme average. Leave one out, or if they are different courses or sections give each its "
                "own course_code in its config."
            )
        seen[key] = path


def _run_course(path: Path, overrides: dict[str, Any] | None):
    course = load_course(path)
    cfg = build_config(course.config_overrides, overrides)
    course.issues += check_against_config(course, cfg)
    _require_valid(course)
    co = compute_co_attainment(course, cfg)
    po = compute_po_attainment(course, co)
    return course, cfg, co, po


# ----------------------------------------------------------------- tools


@tool("Explain the input format", read_only=True)
def describe_input_format() -> dict[str, Any]:
    """Explain the course data layout the attainment tools expect and list every
    configurable setting with its default value."""
    return {
        "layout": "Either one .xlsx workbook with sheets named as below, or a folder with one CSV/XLSX file per table.",
        "tables": {
            "question_map (required)": "assessment, question, co, max_marks [, choice]. One row per question. co may be 'CO1,CO2'. "
            "For either/or questions give the alternatives the same choice value (e.g. 11 for 11a and 11b); "
            "if a student has marks in both, only the best counts.",
            "cie_marks (required)": "roll_no, [name], then one column per question named <assessment>.<question>, e.g. CIA1.Q3. "
            "Leave a cell blank (or AB / -) when a question was not attempted (either/or choice, absent). Enter 0 for attempted-but-zero.",
            "see_marks (required)": "roll_no and marks [, max_marks], or roll_no and grade (O, A+, A, B+, B, C, U). "
            "AB = absent, handled by the see_absent setting; blank = no result, left out.",
            "survey (optional)": "Course exit survey: one row per respondent, one column per CO (CO1, CO2, ...), ratings 1..survey_scale_max.",
            "co_po_matrix (required)": "First column co, then PO1..PO11 (GAPC 4.0) or PO1..PO12 (earlier format), PSO1.. with 0/1/2/3 (blank or - = 0).",
            "config (optional)": "Sheet with key, value columns (or course_config.json in a folder) to set this course's settings.",
        },
        "settings_with_defaults": AttainmentConfig().to_dict(),
        "method": attainment_module.__doc__,
    }


@tool("Create a course template", read_only=False)
def create_course_template(
    output_path: str,
    course_code: str = "COURSE",
    co_count: int = 5,
    assessments: list[str] | None = None,
    questions_per_assessment: int = 10,
    po_count: int = 11,
    pso_count: int = 3,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Write a blank course workbook (.xlsx) for faculty to fill in.

    Args:
        output_path: where to save the workbook.
        course_code: course code written into the config sheet.
        co_count: number of course outcomes.
        assessments: CIE components, default ["CIA1", "CIA2", "Assignment"].
        questions_per_assessment: question rows to pre-create per assessment.
        po_count: number of POs: 11 for NBA GAPC 4.0 (default), 12 for curricula written
            to the earlier NBA format. Ask the user if unsure.
        pso_count: number of PSOs.
        overwrite: replace output_path if it already exists (default: refuse). Ask the user first.
    """
    assessments = assessments or ["CIA1", "CIA2", "Assignment"]
    out = _output_path(output_path, overwrite)
    out.parent.mkdir(parents=True, exist_ok=True)

    cos = [f"CO{i}" for i in range(1, co_count + 1)]
    qrows = [
        {"assessment": a, "question": f"Q{q}", "co": "", "max_marks": "", "choice": ""}
        for a in assessments
        for q in range(1, questions_per_assessment + 1)
    ]
    qmap = pd.DataFrame(qrows)
    cie = pd.DataFrame(columns=["roll_no", "name"] + [f"{r['assessment']}.{r['question']}" for r in qrows])
    see = pd.DataFrame(columns=["roll_no", "marks", "max_marks"])
    survey = pd.DataFrame(columns=cos)
    outcomes = [f"PO{i}" for i in range(1, po_count + 1)] + [f"PSO{i}" for i in range(1, pso_count + 1)]
    matrix = pd.DataFrame([{"co": co, **{o: "" for o in outcomes}} for co in cos])
    defaults = AttainmentConfig().to_dict()
    defaults.pop("grade_points")
    config = pd.DataFrame(
        [{"key": "course_code", "value": course_code}] + [{"key": k, "value": v} for k, v in defaults.items()]
    )
    readme = pd.DataFrame(
        {
            "How to fill this workbook": [
                "question_map: set the CO and max marks for every question; delete unused rows.",
                "question_map: for either/or questions, give the alternatives the same choice value (e.g. 11 for 11a and 11b). Otherwise leave choice blank.",
                "cie_marks: one row per student; column names must stay as <assessment>.<question>.",
                "Leave a mark blank if the question was not attempted (either/or choice or absent). Enter 0 if attempted and scored zero.",
                "see_marks: university / end-semester marks out of max_marks, or replace both columns with a 'grade' column. Enter AB for absent.",
                "survey: optional course exit survey, ratings 1-5 per CO, one row per student.",
                "co_po_matrix: 3 = high, 2 = medium, 1 = low correlation; leave blank for none.",
                "config: change values to match your department's OBE policy.",
            ]
        }
    )
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        readme.to_excel(xw, sheet_name="README", index=False)
        qmap.to_excel(xw, sheet_name="question_map", index=False)
        cie.to_excel(xw, sheet_name="cie_marks", index=False)
        see.to_excel(xw, sheet_name="see_marks", index=False)
        survey.to_excel(xw, sheet_name="survey", index=False)
        matrix.to_excel(xw, sheet_name="co_po_matrix", index=False)
        config.to_excel(xw, sheet_name="config", index=False)
        neutralise_formulas(xw.book)
        xw.book["README"].column_dimensions["A"].width = 120
    return {"template_path": str(out), "sheets": ["README", "question_map", "cie_marks", "see_marks", "survey", "co_po_matrix", "config"]}


@tool("Validate course data", read_only=True)
def validate_course_data(course_path: str) -> dict[str, Any]:
    """Check a course workbook or folder for problems before computing attainment:
    missing tables, entries that are not numbers, marks above maximum, survey ratings
    outside the scale, duplicate roll numbers, COs missing from the
    CO-PO matrix, invalid matrix values, students missing from CIE or SEE."""
    course = load_course(_safe_path(course_path))
    try:
        course.issues += check_against_config(course, build_config(course.config_overrides))
        config_ok = True
        config_error = None
    except ValueError as exc:
        config_ok = False
        config_error = str(exc)
    errors = [i.to_dict() for i in course.issues if i.severity == "error"]
    warnings = [i.to_dict() for i in course.issues if i.severity == "warning"]
    return {
        "course_code": course.course_code,
        "ready": not errors and config_ok,
        "cos": course.cos,
        "outcomes": course.outcome_columns,
        "assessments": sorted(course.question_map["assessment"].unique().tolist()),
        "questions": int(len(course.question_map)),
        "students_cie": int(len(course.cie_marks)),
        "students_see": int(len(course.see_marks)),
        "survey_responses": int(len(course.survey)) if course.survey is not None else 0,
        "config_overrides": course.config_overrides,
        "config_error": config_error,
        "errors": errors,
        "warnings": warnings,
    }


@tool("Compute course attainment", read_only=False)
def compute_course_attainment(
    course_path: str,
    overrides: dict[str, Any] | None = None,
    export_path: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Compute CO attainment (CIE, SEE, direct, indirect, final, target met) and the
    course's PO/PSO attainment from the CO-PO matrix. Refuses if the data has errors.

    Args:
        course_path: course workbook (.xlsx) or folder of CSV/XLSX tables.
        overrides: settings to change for this run, e.g.
            {"student_target_pct": 50, "cie_weight": 0.2, "see_weight": 0.8}.
            Call describe_input_format to see every setting.
        export_path: if given, also save a formatted Excel report there.
        overwrite: replace export_path if it already exists (default: refuse). Ask the user first.
    """
    source = _safe_path(course_path)
    out = _output_path(export_path, overwrite, [source]) if export_path else None
    course, cfg, co, po = _run_course(source, overrides)
    result = {**_public(co), **po}
    result["data_warnings"] = [i.to_dict() for i in course.issues]
    if out:
        result["exported_to"] = export_workbook(co, po, out)
    return result


@tool("Find attainment gaps", read_only=True)
def find_attainment_gaps(course_path: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """For each CO below target, find the smallest change that would have reached it: how
    many more students would need to reach the student target in CIE, in SEE, or both.
    Also shows which COs each improvement in the SEE level would bring to target, and how
    close the nearest students were (scores only, no roll numbers).

    Use it to plan teaching support. Never suggest altering marks to match it.

    Args:
        course_path: course workbook (.xlsx) or folder of CSV/XLSX tables.
        overrides: settings to change for this run, as in compute_course_attainment.
    """
    course, cfg, co, _ = _run_course(_safe_path(course_path), overrides)
    return {"course_code": course.course_code, **find_gaps(course, cfg, co, build_model(course, cfg, co))}


@tool("Show what-if dashboard", read_only=True, ui=WHAT_IF_URI)
def show_what_if_dashboard(
    course_path: str,
    see_students_attained: int | None = None,
    cie_students_attained: dict[str, int] | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project CO and PO attainment if different numbers of students had reached the target.
    In apps that support it, opens an interactive dashboard with sliders; otherwise the
    same figures come back as text. Nothing is saved and no marks change.

    Args:
        course_path: course workbook (.xlsx) or folder of CSV/XLSX tables.
        see_students_attained: total students reaching the target in the university exam
            (not the extra number). Default: the actual count.
        cie_students_attained: total students reaching the target per CO, e.g. {"CO1": 45}.
        overrides: settings to change for this run, as in compute_course_attainment.
    """
    course, cfg, co, _ = _run_course(_safe_path(course_path), overrides)
    model = build_model(course, cfg, co)
    return {
        "course_code": course.course_code,
        "actual": evaluate(model, cfg),
        "what_if": evaluate(model, cfg, see_students_attained, cie_students_attained),
        "gaps": find_gaps(course, cfg, co, model),
        "model": model,
        "note": "Hypothetical projection for planning. It does not change any marks.",
    }


@tool("Compute programme attainment", read_only=False)
def compute_program_attainment(
    course_paths: list[str],
    program_survey_path: str | None = None,
    overrides: dict[str, Any] | None = None,
    target_po_level: float | None = None,
    export_path: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Programme-level PO/PSO attainment (NBA SAR 3.8): direct = average of course
    PO attainment over every course addressing that PO; optionally combined with
    indirect attainment from exit/alumni/employer surveys. Courses whose data has
    errors are left out of the average and listed in failed_courses. Two different
    files with the same course code are refused, since the course would count twice.
    Each course lists its data_warnings; tell the user about them.

    Args:
        course_paths: course workbooks/folders, or a folder containing many courses.
        program_survey_path: optional CSV/XLSX, one row per respondent, one column per
            PO/PSO (PO1, PSO1, ...), ratings 1..survey_scale_max.
        overrides: settings applied to every course (and survey scale / weights).
        target_po_level: optional target to flag POs falling short.
        export_path: optional .xlsx path for a course x PO table and programme summary.
        overwrite: replace export_path if it already exists (default: refuse). Ask the user first.
    """
    paths = _expand_courses(course_paths)
    survey_path = _safe_path(program_survey_path) if program_survey_path else None
    out = _output_path(export_path, overwrite, paths + ([survey_path] if survey_path else [])) if export_path else None
    per_course = []
    failures = []
    course_po = []
    sources = []
    cfg_for_program: AttainmentConfig = build_config(overrides)
    for p in paths:
        try:
            course, cfg, co, po = _run_course(p, overrides)
        except Exception as exc:  # keep going; report which course failed
            failures.append({"course": str(p), "error": str(exc)})
            continue
        course_po.append(po)
        sources.append((course.course_code, p))
        per_course.append(
            {
                "course_code": course.course_code,
                "mean_co_attainment": co["summary"]["mean_final_attainment"],
                "cos_below_target": co["summary"]["cos_below_target"],
                "po_attainment": po["po_attainment"],
                "data_warnings": [f"{i.table}: {i.message}" for i in course.issues],
            }
        )

    _require_distinct_courses(sources)

    indirect = _read_program_survey(survey_path, cfg_for_program.survey_scale_max) if survey_path else None

    program = program_po_attainment(
        course_po,
        indirect=indirect,
        direct_weight=cfg_for_program.direct_weight,
        indirect_weight=cfg_for_program.indirect_weight,
        target=target_po_level,
    )
    result = {"courses": per_course, "failed_courses": failures, **program}

    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        table = pd.DataFrame({c["course_code"]: c["po_attainment"] for c in per_course}).T
        table.index.name = "Course"
        summary_rows = {"Direct (average of courses)": program["direct_po_attainment"]}
        if indirect:
            summary_rows["Indirect (surveys)"] = program["indirect_po_attainment"]
        summary_rows["Overall"] = program["overall_po_attainment"]
        summary = pd.DataFrame(summary_rows).T
        with pd.ExcelWriter(out, engine="openpyxl") as xw:
            table.to_excel(xw, sheet_name="Course PO attainment")
            summary.to_excel(xw, sheet_name="Programme PO attainment")
            neutralise_formulas(xw.book)
            for name in xw.book.sheetnames:
                _style_sheet(xw.book[name])
        result["exported_to"] = str(out)
    return result


@tool("List accreditation frameworks", read_only=True)
def list_criteria_frameworks() -> dict[str, str]:
    """List the accreditation frameworks available for evidence mapping
    (current NBA GAPC 4.0, NAAC binary framework, and legacy formats)."""
    return list_frameworks()


@tool("Get framework criteria", read_only=True)
def get_criteria(framework: str) -> dict[str, Any]:
    """Return the criteria (names, marks where published, keywords used for
    evidence matching) for one framework, e.g. 'nba_ug_gapc4' or 'naac_baf'."""
    return get_framework(framework)


@tool("Map evidence to criteria", read_only=True)
def map_evidence_folder(folder: str, framework: str, read_contents: bool = False) -> dict[str, Any]:
    """Scan a folder of accreditation evidence (PDFs, Word, Excel, photos...) and
    report which criteria each file looks relevant to, which criteria have no
    evidence at all, and which files matched nothing.

    Args:
        folder: evidence folder to scan (searched recursively).
        framework: framework key from list_criteria_frameworks.
        read_contents: also read the first part of .txt/.md/.csv/.docx/.pdf files
            (slower, finds more). Documents that could not be read are listed in
            unread_files with the reason; tell the user about them.
    """
    return map_evidence(_safe_path(folder), framework, read_contents=read_contents)


# ----------------------------------------------------------------- entry point


_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _security(allowed_hosts: list[str]):
    """Host-header allow-list (DNS-rebinding protection) that also admits the public name(s)."""
    if not allowed_hosts:
        return None
    from mcp.server.transport_security import TransportSecuritySettings

    hosts = ["127.0.0.1:*", "localhost:*"]
    for h in allowed_hosts:
        hosts += [h, f"{h}:*"]
    return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts)


def build_http_app(host: str, api_key: str | None, allowed_hosts: list[str] | None = None):
    """The streamable-HTTP ASGI app, wrapped in API-key login when a key is set."""
    security = _security(allowed_hosts or [])
    try:
        app = mcp.streamable_http_app(host=host, transport_security=security)  # mcp >= 2.0
    except TypeError:  # mcp 1.x reads host/security from settings
        mcp.settings.host = host
        if security is not None:
            mcp.settings.transport_security = security
        app = mcp.streamable_http_app()
    if api_key:
        from .auth import ApiKeyMiddleware

        app = ApiKeyMiddleware(app, api_key)
    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="NBA/NAAC accreditation MCP server")
    parser.add_argument("--http", action="store_true", help="serve over streamable HTTP instead of stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--no-auth",
        action="store_true",
        help="allow HTTP on a non-local address without an API key (trusted network only)",
    )
    parser.add_argument(
        "--no-root",
        action="store_true",
        help="allow HTTP without ACCREDITATION_MCP_ROOT, giving clients every file this account can access",
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="NAME",
        help="public host name clients use, e.g. nba.example.edu (repeatable; also "
        "ACCREDITATION_MCP_ALLOWED_HOSTS, comma-separated)",
    )
    args = parser.parse_args()
    if not args.http:
        mcp.run()
        return

    from .auth import load_api_key

    try:
        api_key = load_api_key()
    except (ValueError, OSError) as exc:
        raise SystemExit(f"accreditation-mcp: {exc}")
    if api_key is None and args.host not in _LOCAL_HOSTS and not args.no_auth:
        raise SystemExit(
            f"accreditation-mcp: refusing to listen on {args.host} without a login. Set "
            "ACCREDITATION_MCP_API_KEY (see docs/DEPLOYMENT.md), or pass --no-auth on a trusted network."
        )
    root = _root()
    if root is None and not args.no_root:
        raise SystemExit(
            "accreditation-mcp: refusing to serve HTTP without a data folder, because clients could read and write "
            "any file this account can access. Set ACCREDITATION_MCP_ROOT to the folder holding the course data, "
            "or pass --no-root to allow it."
        )
    if root is not None and not root.is_dir():
        raise SystemExit(f"accreditation-mcp: ACCREDITATION_MCP_ROOT is not a folder: {root}")
    import uvicorn

    allowed = args.allowed_host + [h.strip() for h in os.environ.get("ACCREDITATION_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    uvicorn.run(build_http_app(args.host, api_key, allowed), host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
