"""Read one planner episode's output folder into a runner result (decisions D38, D39).

The runner (`runner.py`) reruns an episode whose executor raises `InfraError`, up to 3 attempts
in all, and counts it as a failure labelled "other" after the third (D21). This module decides,
from the files uni-robot-agent writes with `--deploy local`, whether a run was an
infrastructure fault and, if not, what it scored:

- `supervisor.json`: the deployment supervisor's final state; `episode_timeout` when the
  episode time limit ended the run.
- `result.json`: the harness's own verdict; `retryable` marks provider transport faults.
- `native_outcome.json`: RoboDojo's outcome. `native_score` is 0 to 1; the study reports 0 to
  100 (analysis plan, section 5).
- `environment/server_error.txt`: the environment server's traceback, if it failed. Instability
  found at reset only shows up here (`UnStableError`), because no outcome exists yet.
"""

from __future__ import annotations

import json
from pathlib import Path

from planner_study.runner import InfraError

# Raised by RoboDojo 1c17559 when it finds the scene unstable or PhysX broken.
SIMULATOR_FAULTS = ("UnStableError", "PhysXBrokenError", "PhysXFatalError")
# Supervisor states that end a run before the system under test could finish it.
FAULT_STATES = ("deployment_failed", "environment_failed", "cancelled")


def _json(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.is_file() else None


def planner_result(run_dir: str | Path) -> dict:
    """Return the episode's result, or raise InfraError if the run should be repeated."""
    run_dir = Path(run_dir)
    supervisor = _json(run_dir / "supervisor.json") or {}
    result = _json(run_dir / "result.json") or {}
    outcome = _json(run_dir / "native_outcome.json")
    server_error = run_dir / "environment" / "server_error.txt"
    traceback = server_error.read_text(errors="replace") if server_error.is_file() else ""

    # D38: RoboDojo instability and broken PhysX are faults in every arm, whatever the cause.
    for name in SIMULATOR_FAULTS:
        if name in traceback:
            raise InfraError(f"RoboDojo raised {name}")
    if outcome and outcome.get("native_unstable"):
        raise InfraError("RoboDojo marked the episode unstable")
    if outcome and outcome.get("native_physx_broken"):
        raise InfraError("RoboDojo's PhysX monitor marked the episode broken")

    # D39: the time limit belongs to the system's budget, so reaching it is not a fault.
    time_limit = (
        supervisor.get("state") == "episode_timeout"
        or result.get("failure_category") == "wall_time_limit"
    )
    if not time_limit:
        state = supervisor.get("state")
        if state in FAULT_STATES:
            raise InfraError(f"run ended with supervisor state {state}")
        if not result or outcome is None:
            raise InfraError("run ended without result.json or native_outcome.json")
        if result.get("retryable") or result.get("error"):
            reason = result.get("failure_category") or str(result.get("error"))[:200]
            raise InfraError(f"harness error: {reason}")

    return {
        "success": bool(
            outcome and outcome.get("complete") and outcome.get("task_success") is True
        ),
        "score": 100 * float(outcome["native_score"]) if outcome else 0.0,
        "time_limit": time_limit,
        "outcome_lost": outcome is None,
        "steps": outcome.get("steps") if outcome else None,
        "layout_id": outcome.get("layout_id") if outcome else None,
    }
