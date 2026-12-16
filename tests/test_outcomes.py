import json

import pytest

from planner_study.outcomes import planner_result
from planner_study.runner import ConfigError, InfraError

# The fields the uni-robot-agent fork writes; values from the 2026-12-16 smoke test.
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


def run(tmp_path, outcome=OUTCOME, result=RESULT, state="finished", server_error=None, error=None):
    files = {"supervisor.json": {"state": state, "error": error}, "result.json": result}
    if outcome is not None:
        files["native_outcome.json"] = outcome
    for name, value in files.items():
        if value is not None:
            (tmp_path / name).write_text(json.dumps(value))
    if server_error is not None:
        (tmp_path / "environment").mkdir()
        (tmp_path / "environment/server_error.txt").write_text(server_error)
    return tmp_path


def result_of(run_dir, layout_id=0):
    return planner_result(run_dir, layout_id)


def test_finished_episode_scores_out_of_100(tmp_path):
    r = result_of(run(tmp_path))
    assert r["success"] is True and r["score"] == 100.0
    assert not r["time_limit"] and not r["outcome_lost"] and r["steps"] == 288
    assert "layout_id" not in r  # the job's own layout id is never overwritten


def test_failed_episode_keeps_its_partial_score(tmp_path):
    outcome = {**OUTCOME, "task_success": False, "native_score": 0.25}
    r = result_of(run(tmp_path, outcome))
    assert r["success"] is False and r["score"] == 25.0


def test_incomplete_outcome_is_not_a_success(tmp_path):
    outcome = {**OUTCOME, "task_success": None, "complete": False, "native_score": 0.5}
    assert result_of(run(tmp_path, outcome))["success"] is False


@pytest.mark.parametrize(
    "flags",
    [{"native_unstable": True}, {"native_physx_broken": True}],
)
def test_unstable_or_physx_broken_episode_is_rerun(tmp_path, flags):
    with pytest.raises(InfraError):
        result_of(run(tmp_path, {**OUTCOME, **flags}))


@pytest.mark.parametrize("error", ["UnStableError", "PhysXBrokenError", "PhysXFatalError"])
def test_simulator_fault_without_outcome_is_rerun(tmp_path, error):
    trace = f"Traceback (most recent call last):\n  ...\nsrc.x.{error}: All scene Unstable Error!\n"
    with pytest.raises(InfraError, match=error):
        result_of(run(tmp_path, None, None, "environment_failed", trace))


@pytest.mark.parametrize("state", ["deployment_failed", "environment_failed", "cancelled"])
def test_supervisor_faults_are_rerun(tmp_path, state):
    with pytest.raises(InfraError, match=state):
        result_of(run(tmp_path, state=state))


def test_provider_fault_and_harness_error_are_rerun(tmp_path):
    with pytest.raises(InfraError, match="provider_transport"):
        retry = {**RESULT, "retryable": True, "failure_category": "provider_transport"}
        result_of(run(tmp_path, result=retry))
    with pytest.raises(InfraError, match="Agent crashed"):
        result_of(run(tmp_path, result={**RESULT, "error": "Agent crashed: ValueError"}))


def test_missing_outcome_before_the_time_limit_is_rerun(tmp_path):
    with pytest.raises(InfraError, match="without"):
        result_of(run(tmp_path, outcome=None))


def test_time_limit_with_an_outcome_uses_robodojos_verdict(tmp_path):
    # Since fork 5c0dff8 and d511726: the session's own deadline ends the episode, the final
    # check runs and the supervisor finishes normally.
    outcome = {**OUTCOME, "task_success": False, "native_score": 0.4}
    outcome["stop_reason"] = "wall_time_limit"
    result = {**RESULT, "failure_category": "wall_time_limit"}
    result["agent_stop_reason"] = "wall_time_limit"
    r = result_of(run(tmp_path, outcome, result))
    assert r == {**r, "success": False, "score": 40.0, "time_limit": True, "outcome_lost": False}


def test_success_found_by_the_final_check_at_the_time_limit_counts(tmp_path):
    outcome = {**OUTCOME, "stop_reason": "wall_time_limit"}
    r = result_of(run(tmp_path, outcome))
    assert r["success"] is True and r["time_limit"] is True


@pytest.mark.parametrize(
    ("state", "result"),
    [
        ("episode_timeout", {**RESULT, "retryable": True, "failure_category": "provider"}),
        ("environment_failed", {**RESULT, "failure_category": "wall_time_limit"}),
        ("finished", {**RESULT, "retryable": True, "failure_category": "execution"}),
    ],
)
def test_faults_are_rerun_even_at_the_time_limit(tmp_path, state, result):
    with pytest.raises(InfraError):
        result_of(run(tmp_path, result=result, state=state))


def test_empty_or_broken_outcome_is_not_a_result(tmp_path):
    with pytest.raises(InfraError, match="without"):
        result_of(run(tmp_path, outcome={}))
    (tmp_path / "native_outcome.json").write_text('{"task_success": tr')
    with pytest.raises(InfraError, match="not valid JSON"):
        result_of(tmp_path)


def test_setup_errors_stop_the_run(tmp_path):
    with pytest.raises(ConfigError, match="no run folder"):
        result_of(tmp_path / "missing")
    with pytest.raises(ConfigError, match="expected 13"):
        result_of(run(tmp_path), layout_id=13)
    with pytest.raises(ConfigError, match="SHA256"):
        result_of(run(tmp_path, None, None, "deployment_failed", error="Layout SHA256 mismatch"))


def test_time_limit_during_a_robot_model_call_counts_as_the_time_limit(tmp_path):
    # What the pinned fork writes when the deadline stops Claude during an actor_act call: the
    # tools cannot close within 15 s, so the harness marks the execution uncertain and retryable,
    # and the environment ends with reason agent_error after the final check.
    outcome = {**OUTCOME, "task_success": False, "native_score": 0.6, "stop_reason": "agent_error"}
    result = {
        "accepted": False,
        "retryable": True,
        "failure_category": "execution_uncertain",
        "agent_stop_reason": "wall_time_limit",
        "error": "Claude tool execution is still active during cleanup",
    }
    r = result_of(run(tmp_path, outcome, result))
    assert r == {**r, "success": False, "score": 60.0, "time_limit": True, "outcome_lost": False}


def test_provider_fault_at_the_time_limit_is_still_rerun(tmp_path):
    result = {**RESULT, "retryable": True, "failure_category": "provider_transport"}
    result["agent_stop_reason"] = "wall_time_limit"
    with pytest.raises(InfraError, match="provider_transport"):
        result_of(run(tmp_path, result=result))


def test_supervisor_backstop_without_files_loses_the_outcome(tmp_path):
    # The session did not finish within D45's grace after the deadline (the smoke test's case
    # before fork 5c0dff8): no result.json and no native_outcome.json.
    r = result_of(run(tmp_path, outcome=None, result=None, state="episode_timeout"))
    assert r["success"] is False and r["score"] == 0.0
    assert r["time_limit"] and r["outcome_lost"]
