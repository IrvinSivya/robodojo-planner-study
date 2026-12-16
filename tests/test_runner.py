import json

import pytest

from planner_study.runner import (
    MAX_ATTEMPTS,
    ConfigError,
    InfraError,
    Job,
    UsageLimitPause,
    final_results,
    plan_jobs,
    read_log,
    run,
)

SEALED = {"t1": [3, 7], "t2": [1]}


def test_plan_order_and_missing_task():
    jobs = plan_jobs(["A", "B"], ["t1", "t2"], SEALED)
    assert [j.key for j in jobs] == ["A/t1/3", "A/t1/7", "A/t2/1", "B/t1/3", "B/t1/7", "B/t2/1"]
    with pytest.raises(ValueError):
        plan_jobs(["A"], ["t3"], SEALED)


def test_resume_after_interruption(tmp_path):
    jobs = plan_jobs(["A"], ["t1", "t2"], SEALED)
    calls = []

    def crashy(job: Job) -> dict:
        if len(calls) == 1:
            calls.append("crash")
            raise KeyboardInterrupt
        calls.append(job.key)
        return {"success": True, "score": 1.0}

    with pytest.raises(KeyboardInterrupt):
        run(jobs, tmp_path, crashy)
    assert [r["key"] for r in read_log(tmp_path / "episodes.jsonl")] == ["A/t1/3"]

    rows = run(jobs, tmp_path, crashy)
    assert calls == ["A/t1/3", "crash", "A/t1/7", "A/t2/1"]
    assert len(final_results(rows)) == 3


def test_infra_errors_retry_then_count_as_failure(tmp_path):
    jobs = plan_jobs(["A"], ["t2"], SEALED)

    def broken(job: Job) -> dict:
        raise InfraError("sim crashed")

    rows = run(jobs, tmp_path, broken)
    assert len(rows) == MAX_ATTEMPTS
    final = final_results(rows)["A/t2/1"]
    assert final["success"] is False and final["failure_label"] == "other"


def test_retry_succeeds_on_second_attempt(tmp_path):
    jobs = plan_jobs(["A"], ["t2"], SEALED)
    state = {"n": 0}

    def flaky(job: Job) -> dict:
        state["n"] += 1
        if state["n"] == 1:
            raise InfraError("login expired")
        return {"success": False, "score": 0.3}

    rows = run(jobs, tmp_path, flaky)
    assert [r["attempt"] for r in rows] == [1, 2]
    assert final_results(rows)["A/t2/1"]["score"] == 0.3


def test_truncated_line_is_ignored(tmp_path):
    log = tmp_path / "episodes.jsonl"
    row = {"key": "A/t2/1", "status": "done", "success": True}
    log.write_text(json.dumps(row) + "\n" + '{"key": "A/t1')
    assert len(read_log(log)) == 1


def test_usage_limit_pause_does_not_use_an_attempt(tmp_path):
    jobs = plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13]})
    calls = []

    def execute(job):
        calls.append(job)
        if len(calls) <= MAX_ATTEMPTS:
            raise UsageLimitPause("plan limit; waited for the reset")
        return {"success": True, "score": 100.0}

    rows = run(jobs, tmp_path, execute)
    assert [r["status"] for r in rows] == ["usage_pause"] * MAX_ATTEMPTS + ["done"]
    assert final_results(rows)["B-P1/make_kong/13"]["success"] is True


def test_setup_error_stops_the_run_without_logging_an_attempt(tmp_path):
    jobs = plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13, 27]})

    def execute(job):
        raise ConfigError("Layout SHA256 mismatch")

    with pytest.raises(ConfigError):
        run(jobs, tmp_path, execute)
    assert read_log(tmp_path / "episodes.jsonl") == []


def test_executor_result_cannot_overwrite_the_job(tmp_path):
    jobs = plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13]})
    with pytest.raises(ValueError, match="layout_id"):
        run(jobs, tmp_path, lambda job: {"success": False, "score": 0.0, "layout_id": None})
