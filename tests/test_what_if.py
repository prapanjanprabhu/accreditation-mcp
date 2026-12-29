"""What-if projections, the gap finder and the dashboard page."""

import itertools
import json
import re
import shutil
import subprocess
from pathlib import Path

import asyncio
import pytest

from accreditation_mcp import server
from accreditation_mcp.config import build_config
from accreditation_mcp.what_if import evaluate

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
SMALL = str(SAMPLES / "CS3401_small")
PROGRAM = SAMPLES / "program_CSE"
COURSES = [SMALL, *(str(PROGRAM / f"{c}.xlsx") for c in ("CS3452", "CS3491", "CS3551"))]
HTML = Path(server.__file__).with_name("what_if.html").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def no_root(monkeypatch):
    monkeypatch.delenv("ACCREDITATION_MCP_ROOT", raising=False)


@pytest.fixture
def course(tmp_path):
    folder = tmp_path / "course"
    shutil.copytree(SMALL, folder)
    return folder


def finals(result):
    return {c["co"]: c["final_attainment"] for c in result["co_attainment"]}


# ---- projections


@pytest.mark.parametrize("path", COURSES)
@pytest.mark.parametrize("overrides", [None, {"student_target_mode": "class_average"}, {"cie_weight": 0.3, "see_weight": 0.7}])
def test_unchanged_projection_equals_computed_attainment(path, overrides):
    computed = server.compute_course_attainment(path, overrides)
    shown = server.show_what_if_dashboard(path, overrides=overrides)
    assert shown["actual"] == shown["what_if"]
    assert finals(shown["actual"]) == finals(computed)
    assert shown["actual"]["po_attainment"] == computed["po_attainment"]


def test_projection_matches_really_changed_marks(course):
    # S06 scored 59 in the SEE; the projection for 4 students must equal a course where S06 has 60
    projected = server.show_what_if_dashboard(SMALL, see_students_attained=4)["what_if"]
    assert finals(projected) == {"CO1": 2.08, "CO2": 2.11, "CO3": 1.7}
    f = course / "see_marks.csv"
    f.write_text(f.read_text().replace("S06,59", "S06,60"))
    real = server.compute_course_attainment(str(course))
    assert finals(real) == finals(projected) and real["po_attainment"] == projected["po_attainment"]


@pytest.mark.parametrize(
    "change, message",
    [
        ({"see_students_attained": 7}, "from 0 to 6"),
        ({"see_students_attained": -1}, "from 0 to 6"),
        ({"cie_students_attained": {"CO1": 2.5}}, "whole number"),
        ({"cie_students_attained": {"CO9": 1}}, "Unknown CO"),
    ],
)
def test_impossible_changes_are_refused(change, message):
    with pytest.raises(server.ToolError, match=message):
        server.show_what_if_dashboard(SMALL, **change)


def test_missing_results(course):
    (course / "see_marks.csv").write_text("roll_no,marks\n")
    shown = server.show_what_if_dashboard(str(course))
    assert shown["actual"]["see_level"] is None
    assert shown["gaps"]["see_improvements"] == []
    with pytest.raises(server.ToolError, match="SEE: there are no results"):
        server.show_what_if_dashboard(str(course), see_students_attained=1)


def test_source_files_are_not_touched(course):
    before = {f.name: f.read_bytes() for f in course.iterdir()}
    server.show_what_if_dashboard(str(course), see_students_attained=6)
    server.find_attainment_gaps(str(course))
    assert {f.name: f.read_bytes() for f in course.iterdir()} == before


# ---- gap finder


@pytest.mark.parametrize("path", COURSES)
@pytest.mark.parametrize("target", [1.5, 2.0, 2.6, 3.0])
def test_smallest_change_is_really_the_smallest(path, target):
    """Try every possible pair of counts and compare."""
    overrides = {"target_attainment_level": target}
    gaps = server.find_attainment_gaps(path, overrides)
    shown = server.show_what_if_dashboard(path, overrides=overrides)
    model, cfg = shown["model"], build_config(overrides)
    levels = {}  # SEE count -> finals for every CIE count, evaluated once per distinct SEE level
    see = model["see"]
    for g in gaps["gaps"]:
        c = next(c for c in model["cos"] if c["co"] == g["co"])
        best = None
        for s in range(see["attained"], see["assessed"] + 1):
            level = cfg.level_for(s / see["assessed"] * 100)
            if (level, g["co"]) in levels:
                continue  # a larger count at the same level cannot be cheaper
            levels[level, g["co"]] = True
            for k in range(c["attained"], c["assessed"] + 1):
                if finals(evaluate(model, cfg, s, {g["co"]: k}))[g["co"]] >= target:
                    cost = (s - see["attained"]) + (k - c["attained"])
                    best = cost if best is None else min(best, cost)
                    break
        change = g["smallest_change"]
        assert best == (change and change["extra_cie_students"] + change["extra_see_students"])
        if change:
            assert change["final_attainment"] >= target
        else:
            assert "Not reachable" in g["reason"]
    below = {c["co"] for c in shown["actual"]["co_attainment"] if not c["target_met"]}
    assert {g["co"] for g in gaps["gaps"]} == below


def test_gaps_for_small_course():
    res = server.find_attainment_gaps(SMALL)
    assert (res["cos_meeting_target"], res["cos_total"]) == (0, 3)
    first = res["see_improvements"][0]
    assert first == {"extra_students": 1, "see_level": 2, "cos_meeting_target": ["CO1", "CO2"], "closest_see_scores_pct": [59.0]}
    assert "S0" not in json.dumps(res)  # scores only, no roll numbers


def test_no_gaps_when_all_targets_are_met():
    assert server.find_attainment_gaps(SMALL, {"target_attainment_level": 1})["gaps"] == []


def test_co_without_any_results(course):
    (course / "see_marks.csv").write_text("roll_no,marks\n")
    q = course / "question_map.csv"
    q.write_text(q.read_text().replace("CIA1,Q3,CO3,10", "CIA1,Q3,CO1,10").replace('"CO1,CO3"', "CO1"))
    gap = next(g for g in server.find_attainment_gaps(str(course))["gaps"] if g["co"] == "CO3")
    assert gap["smallest_change"] is None and "no CIE or SEE results" in gap["reason"]


# ---- dashboard page


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_dashboard_calculates_exactly_like_python():
    """Run the page's own calculation in Node over many scenarios and settings."""
    cases, expected = [], []
    settings = [
        {},
        {"cie_weight": 0.3, "see_weight": 0.7, "direct_weight": 0.9, "indirect_weight": 0.1},
        {"cie_weight": 0.5, "see_weight": 0.5, "direct_weight": 0.75, "indirect_weight": 0.25},  # many exact ties
        {"level1_pct": 40, "level2_pct": 55, "level3_pct": 65, "target_attainment_level": 1.63},
    ]
    for path, overrides in itertools.product(COURSES, settings):
        model = server.show_what_if_dashboard(path, overrides=overrides)["model"]
        cfg = build_config(overrides)
        for i in range(0, 101, 4):
            see = round(model["see"]["assessed"] * i / 100)
            cie = {c["co"]: round(c["assessed"] * ((i * (n + 3)) % 101) / 100) for n, c in enumerate(model["cos"])}
            cases.append([model, see, cie])
            expected.append(evaluate(model, cfg, see, cie))
    ties = [n / 8 for n in range(0, 25)] + [n / 1000 for n in range(0, 3001)]
    script = re.search(r'<script id="calc">(.*?)</script>', HTML, re.S).group(1)
    script += """
    const [cases, ties] = JSON.parse(require("fs").readFileSync(0, "utf8"));
    console.log(JSON.stringify([cases.map(c => Calc.evaluate(...c)), ties.map(Calc.round2)]));"""
    done = subprocess.run(["node", "-e", script], input=json.dumps([cases, ties]), capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    results, rounded = json.loads(done.stdout)
    assert results == expected
    assert rounded == [round(t, 2) for t in ties]


def test_page_is_self_contained_and_safe():
    # hosts block outside requests by default, and course data must never be parsed as HTML
    assert not re.search(r"(src|href)\s*=|@import|url\(|https?://|fetch\(|XMLHttpRequest", HTML)
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", HTML)


def test_tools_are_labelled():
    tools = {t.name: t.model_dump(by_alias=True) for t in asyncio.run(server.mcp.list_tools())}
    for name, t in tools.items():
        writes = name in {"create_course_template", "compute_course_attainment", "compute_program_attainment"}
        assert t["title"] and t["annotations"]["title"] == t["title"]
        assert (t["annotations"]["readOnlyHint"], t["annotations"]["destructiveHint"]) == (not writes, writes)


@pytest.mark.skipif(server.Apps is None, reason="MCP Apps need mcp 2.x")
def test_dashboard_is_linked_to_its_tool():
    tools = {t.name: t.model_dump(by_alias=True) for t in asyncio.run(server.mcp.list_tools())}
    assert tools["show_what_if_dashboard"]["_meta"] == {"ui": {"resourceUri": server.WHAT_IF_URI}}
    page = asyncio.run(server.mcp.list_resources())[0].model_dump(by_alias=True)
    assert (str(page["uri"]), page["mimeType"]) == (server.WHAT_IF_URI, "text/html;profile=mcp-app")
