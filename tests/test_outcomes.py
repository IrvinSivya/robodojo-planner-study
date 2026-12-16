import json

import pytest

from planner_study.outcomes import planner_result
from planner_study.runner import InfraError

# The fields uni-robot-agent fork fa7e3b8 writes; values from the 2026-12-16 smoke test.
OUTCOME = {
    "task_success": True,
    "native_score": 1.0,
    "complete": True,
    "terminated": True,
    "truncated": False,
    "steps": 288,
    "step_limit": 700,
    "stop_reason": "completion_claimed",
    "native_unstable": False,
    "native_physx_broken": False,
    "layout_id": 0,
    "video_error": None,
}
RESULT = {"accepted": True, "failure_category": None, "error": None, "retryable": False}


def run(tmp_path, outcome=OUTCOME, result=RESULT, state="finished", server_error=None):
    files = {"supervisor.json": {"state": state}, "result.json": result}
    if outcome is not None:
        files["native_outcome.json"] = outcome
    for name, value in files.items():
        if value is not None:
            (tmp_path / name).write_text(json.dumps(value))
    if server_error is not None:
        (tmp_path / "environment").mkdir()
        (tmp_path / "environment/server_error.txt").write_text(server_error)
    return tmp_path


def test_finished_episode_scores_out_of_100(tmp_path):
    r = planner_result(run(tmp_path))
    assert r["success"] is True and r["score"] == 100.0
    assert not r["time_limit"] and not r["outcome_lost"] and r["layout_id"] == 0


def test_failed_episode_keeps_its_partial_score(tmp_path):
    outcome = {**OUTCOME, "task_success": False, "native_score": 0.25}
    r = planner_result(run(tmp_path, outcome))
    assert r["success"] is False and r["score"] == 25.0


def test_incomplete_outcome_is_not_a_success(tmp_path):
    outcome = {**OUTCOME, "task_success": None, "complete": False, "native_score": 0.5}
    assert planner_result(run(tmp_path, outcome))["success"] is False


@pytest.mark.parametrize(
    "flags",
    [{"native_unstable": True}, {"native_physx_broken": True}],
)
def test_unstable_or_physx_broken_episode_is_rerun(tmp_path, flags):
    with pytest.raises(InfraError):
        planner_result(run(tmp_path, {**OUTCOME, **flags}))


@pytest.mark.parametrize("error", ["UnStableError", "PhysXBrokenError", "PhysXFatalError"])
def test_simulator_fault_without_outcome_is_rerun(tmp_path, error):
    trace = f"Traceback (most recent call last):\n  ...\nsrc.x.{error}: All scene Unstable Error!\n"
    with pytest.raises(InfraError, match=error):
        planner_result(run(tmp_path, None, None, "environment_failed", trace))


@pytest.mark.parametrize("state", ["deployment_failed", "environment_failed", "cancelled"])
def test_supervisor_faults_are_rerun(tmp_path, state):
    with pytest.raises(InfraError, match=state):
        planner_result(run(tmp_path, state=state))


def test_provider_fault_and_harness_error_are_rerun(tmp_path):
    with pytest.raises(InfraError, match="provider_transport"):
        retry = {**RESULT, "retryable": True, "failure_category": "provider_transport"}
        planner_result(run(tmp_path, result=retry))
    with pytest.raises(InfraError, match="Agent crashed"):
        planner_result(run(tmp_path, result={**RESULT, "error": "Agent crashed: ValueError"}))


def test_missing_outcome_before_the_time_limit_is_rerun(tmp_path):
    with pytest.raises(InfraError, match="without"):
        planner_result(run(tmp_path, outcome=None))


def test_time_limit_with_an_outcome_uses_robodojos_verdict(tmp_path):
    outcome = {**OUTCOME, "task_success": None, "complete": False, "native_score": 0.4}
    result = {**RESULT, "accepted": False, "failure_category": "wall_time_limit"}
    r = planner_result(run(tmp_path, outcome, result, state="episode_timeout"))
    assert r == {**r, "success": False, "score": 40.0, "time_limit": True, "outcome_lost": False}


def test_time_limit_during_a_robot_model_call_loses_the_outcome(tmp_path):
    # Found in the 2026-12-16 smoke test: no result.json and no native_outcome.json.
    r = planner_result(run(tmp_path, outcome=None, result=None, state="episode_timeout"))
    assert r["success"] is False and r["score"] == 0.0
    assert r["time_limit"] and r["outcome_lost"]
