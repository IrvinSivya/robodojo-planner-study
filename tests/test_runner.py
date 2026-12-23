import json
from pathlib import Path

import pytest

from planner_study import runner as runner_module
from planner_study.runner import (
    MAX_ATTEMPTS,
    MAX_FAULTS_IN_A_ROW,
    MIN_FREE_GB,
    ConfigError,
    InfraError,
    Job,
    RepeatedFaults,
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
    assert final["score"] == 0.0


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


def test_faults_on_several_jobs_in_a_row_stop_the_run(tmp_path):
    jobs = plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13, 27, 28, 35]})
    calls = []

    def machine_down(job):
        calls.append(job.key)
        raise InfraError("environment server did not start")

    with pytest.raises(RepeatedFaults, match="environment server"):
        run(jobs, tmp_path, machine_down)
    rows = read_log(tmp_path / "episodes.jsonl")
    assert len(rows) == len(calls) == MAX_FAULTS_IN_A_ROW
    assert all(r["status"] == "infra_error" for r in rows)
    # Restarting continues: each job keeps its remaining attempts.
    ok = run(jobs, tmp_path, lambda job: {"success": True, "score": 100.0})
    assert len(final_results(ok)) == 4


def test_a_result_between_faults_resets_the_count(tmp_path):
    jobs = plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13, 27, 28, 35, 43]})
    outcomes = iter(["fault", "fault", "done", "fault", "fault"] + ["done"] * 10)

    def execute(job):
        if next(outcomes) == "fault":
            raise InfraError("network drop")
        return {"success": False, "score": 0.0}

    rows = run(jobs, tmp_path, execute)
    assert len(final_results(rows)) == 5


def test_retries_of_bad_layouts_do_not_stop_the_run(tmp_path):
    # Three layouts that fault every time sit next to each other in the retry passes.
    jobs = plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13, 27, 28, 35, 43, 50]})
    bad = {13, 28, 43}

    def execute(job):
        if job.layout_id in bad:
            raise InfraError("unstable")
        return {"success": True, "score": 100.0}

    rows = run(jobs, tmp_path, execute)
    final = final_results(rows)
    assert len(final) == 6
    assert sum(r["failure_label"] == "other" for r in final.values() if not r["success"]) == 3


def test_one_source_counts_once(tmp_path):
    jobs = plan_jobs(["A"], ["make_kong"], {"make_kong": [13, 27, 28, 35]})

    def execute(job):
        if job.layout_id != 35:
            raise InfraError("no record", source="model_alone/make_kong/launch-1")
        return {"success": True, "score": 100.0}

    rows = run(jobs, tmp_path, execute)
    assert len(final_results(rows)) == 4


def test_a_second_runner_on_the_same_directory_is_refused(tmp_path):
    jobs = plan_jobs(["A"], ["make_kong"], {"make_kong": [13]})

    def nested(job):
        run(jobs, tmp_path, lambda j: {"success": True, "score": 1.0})
        return {"success": True, "score": 1.0}

    with pytest.raises(ConfigError, match="another run"):
        run(jobs, tmp_path, nested)


def test_a_cut_line_does_not_swallow_the_next_row(tmp_path):
    (tmp_path / "episodes.jsonl").write_text('{"key": "A/make_kong/13", "sta')
    jobs = plan_jobs(["A"], ["make_kong"], {"make_kong": [13]})
    rows = run(jobs, tmp_path, lambda job: {"success": True, "score": 50.0})
    assert [r["status"] for r in rows] == ["done"]


def test_error_text_leaves_out_the_home_folder(tmp_path):
    jobs = plan_jobs(["A"], ["make_kong"], {"make_kong": [13]})
    home = str(Path.home())

    def execute(job):
        raise InfraError(f"crash in {home}/runs/x.py")

    rows = run(jobs, tmp_path, execute)
    assert all(home not in r["error"] and "~/runs/x.py" in r["error"] for r in rows)


def test_a_nearly_full_disk_stops_the_run_before_the_attempt(tmp_path, monkeypatch):
    jobs = plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13, 27]})
    free = iter([50.0, MIN_FREE_GB - 0.5])
    monkeypatch.setattr(runner_module, "disk_free_gb", lambda path: next(free))
    started = []

    def execute(job):
        started.append(job.key)
        return {"success": True, "score": 1.0}

    with pytest.raises(ConfigError, match="GB free on the run directory's disk"):
        run(jobs, tmp_path, execute)
    assert started == ["B-P1/make_kong/13"]  # the second attempt never started
    assert [r["key"] for r in read_log(tmp_path / "episodes.jsonl")] == ["B-P1/make_kong/13"]


def test_the_floor_reads_the_run_directory_disk(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(runner_module, "disk_free_gb", lambda path: seen.append(path) or 50.0)
    run(plan_jobs(["B-P1"], ["make_kong"], {"make_kong": [13]}), tmp_path / "r", lambda j: {})
    assert seen == [tmp_path / "r"]


def test_disk_free_gb_measures_a_real_folder(tmp_path, real_disk_free_gb):
    import shutil

    assert real_disk_free_gb(tmp_path) == pytest.approx(
        shutil.disk_usage(tmp_path).free / 1024**3, rel=0.01
    )
