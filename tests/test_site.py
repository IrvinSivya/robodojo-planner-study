"""The results site: its data is complete and the words that repeat a result agree with it."""

import json
import re
from pathlib import Path

import pytest

SITE = Path(__file__).resolve().parents[1] / "site"
WORDS = (SITE / "content.js").read_text()
RUNS = {r["id"]: r for r in json.loads((SITE / "data" / "site.json").read_text())["runs"]}
PLANNED = [r for r in RUNS.values() if r["planner"]]


def test_every_run_has_a_reason():
    block = WORDS.split("const WHY = {")[1].split("};")[0]
    assert sorted(re.findall(r"^  '([\w-]+)':", block, re.M)) == sorted(RUNS)


def test_thinking_tokens_in_the_limitations():
    text = WORDS.split("const LIMITATIONS = [")[1].split("];")[0]
    for who, run in (("GPT-6.3 Astra (max)", "astra"), ("Opus 5.5 (medium)", "opus")):
        said = re.search(re.escape(who) + r" used about ([\d,]+)", text)[1]
        assert int(said.replace(",", "")) == round(RUNS[run]["thinking_tokens"], -2)


def test_results_the_words_rely_on():
    """If one of these changes, the sentences in content.js and README.md need another look."""
    assert len(RUNS) == 13 and len(PLANNED) == 12
    scored = {k: r["score"] for k, r in RUNS.items() if r["score"]}
    assert scored == {"astra": 75, "astra-robot": 75, "opus56": 75, "opus56-robot": 50}
    assert not any(r["success"] for r in RUNS.values())
    assert sorted(r["id"] for r in PLANNED if r["claimed"]) == [
        "astra",
        "astra-robot",
        "luna-robot",
        "opus56",
    ]
    assert {r["id"] for r in PLANNED if not r["arms_back"]} == {"opus", "haiku-robot"}
    used = {r["id"] for r in PLANNED if r["robot_calls"]}
    assert used == {"luna-robot", "opus-robot", "sonnet-robot", "haiku-robot"}


@pytest.mark.parametrize("run", PLANNED, ids=lambda r: r["id"])
def test_run_detail_matches_its_row(run):
    detail = json.loads((SITE / "data" / "runs" / f"{run['id']}.json").read_text())
    times = detail["times"]
    assert len(times) == run["steps"] + 1 and times == sorted(times)
    for arm in ("left", "right"):
        assert len(detail[f"{arm}_height_cm"]) == len(detail[f"{arm}_open_cm"]) == len(times)
    segments = detail["segments"]
    assert segments[0]["from"] == 0 and segments[-1]["to"] == run["steps"]
    assert all(a["to"] == b["from"] for a, b in zip(segments, segments[1:], strict=False))
    robot = sum(s["to"] - s["from"] for s in segments if s["who"] == "robot")
    assert robot == run["robot_steps"]
    assert all(0 <= n["step"] <= run["steps"] for n in detail["notes"])


def test_map_is_the_public_version():
    page = (SITE / "map.html").read_text()
    data = re.search(r'id="whybox-data">(.*?)</script>', page, re.S)[1]
    model = json.loads(data)["model"]
    assert model["nodes"] and model["edges"]
    assert "whybox contributors" in page  # its licence asks for the notice
    assert "day1_gpu_2026" not in page and "/Users/" not in page
    assert set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", data)) <= {"127.0.0.1"}
