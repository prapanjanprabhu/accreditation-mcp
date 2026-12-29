"""The gap finder."""

import json
import shutil
from pathlib import Path

import pytest

from accreditation_mcp import server

SMALL = str(Path(__file__).resolve().parents[1] / "samples" / "CS3401_small")


@pytest.fixture(autouse=True)
def no_root(monkeypatch):
    monkeypatch.delenv("ACCREDITATION_MCP_ROOT", raising=False)


@pytest.fixture
def course(tmp_path):
    folder = tmp_path / "course"
    shutil.copytree(SMALL, folder)
    return folder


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
