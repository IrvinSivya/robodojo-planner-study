"""Read one planner episode's output folder into a runner result (decisions D38, D39, D47).

The runner (`runner.py`) reruns an episode whose executor raises `InfraError`, up to 3 attempts
in all, and counts it as a failure labelled "other" after the third (D21). A `ConfigError`
stops the whole run (D47). This module decides, from the files uni-robot-agent writes with
`--deploy local`, whether a run was a setup error or an infrastructure fault and, if not, what
it scored:

- `supervisor.json`: the deployment supervisor's final state. Since fork commit 5c0dff8 the
  session's own deadline ends a time-limited episode and the supervisor's state is `finished`;
  `episode_timeout` means the session did not finish within the grace time after it.
- `result.json`: the harness's own verdict; `retryable` marks provider and execution faults;
  `agent_stop_reason` is `wall_time_limit` when the episode deadline stopped the agent.
- `native_outcome.json`: RoboDojo's outcome. `native_score` is 0 to 1; the study reports 0 to
  100 (analysis plan, section 5). `stop_reason` is how the episode ended.
- `environment/server_error.txt`: the environment server's traceback, if it failed. Instability
  found at reset only shows up here (`UnStableError`), because no outcome exists yet.
"""

from __future__ import annotations

import json
from pathlib import Path

from planner_study.runner import ConfigError, InfraError

# RoboDojo 1c17559's errors for an unstable scene or broken PhysX. Only the reset-time
# UnStableError is expected in this file; the others normally reach the outcome flags instead.
SIMULATOR_FAULTS = ("UnStableError", "PhysXBrokenError", "PhysXFatalError")
# Supervisor states that end a run before the system under test could finish it.
FAULT_STATES = ("deployment_failed", "environment_failed", "cancelled")
# Messages that mean the study itself passed something wrong; retrying cannot help.
SETUP_ERRORS = ("Layout SHA256 mismatch",)


def _json(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as error:
        raise InfraError(f"{path.name} is not valid JSON: {error}") from error


def planner_result(run_dir: str | Path, layout_id: int) -> dict:
    """Return the episode's result; raise InfraError to rerun it or ConfigError to stop."""
    run_dir = Path(run_dir)
    if not run_dir.is_dir():
        raise ConfigError(f"no run folder at {run_dir}: the harness did not start")
    supervisor = _json(run_dir / "supervisor.json") or {}
    result = _json(run_dir / "result.json") or {}
    outcome = _json(run_dir / "native_outcome.json")
    server_error = run_dir / "environment" / "server_error.txt"
    traceback = server_error.read_text(errors="replace") if server_error.is_file() else ""

    errors = f"{supervisor.get('error') or ''}\n{traceback}"
    for message in SETUP_ERRORS:
        if message in errors:
            raise ConfigError(message)
    if outcome and outcome.get("layout_id") not in (None, layout_id):
        raise ConfigError(f"ran layout {outcome['layout_id']}, expected {layout_id}")

    # D38: RoboDojo instability and broken PhysX are faults in every arm, whatever the cause.
    for name in SIMULATOR_FAULTS:
        if name in traceback:
            raise InfraError(f"RoboDojo raised {name}")
    if outcome and outcome.get("native_unstable"):
        raise InfraError("RoboDojo marked the episode unstable")
    if outcome and outcome.get("native_physx_broken"):
        raise InfraError("RoboDojo's PhysX monitor marked the episode broken")

    # D39: the time limit belongs to the system's budget, so reaching it is not a fault. The
    # supervisor's own timeout (D45's backstop) also counts; such runs are reported (D47).
    state = supervisor.get("state")
    time_limit = (
        state == "episode_timeout"
        or result.get("agent_stop_reason") == "wall_time_limit"
        or result.get("failure_category") == "wall_time_limit"
        or (outcome or {}).get("stop_reason") == "wall_time_limit"
    )

    # Faults are faults even when the time limit was also reached (D21, D47). One exception: a
    # robot or tool call that the deadline cut off leaves the execution "uncertain"; that is the
    # time limit itself, not a fault.
    if state in FAULT_STATES:
        raise InfraError(f"run ended with supervisor state {state}")
    cut_off = time_limit and result.get("failure_category") == "execution_uncertain"
    if result.get("retryable") and not cut_off:
        raise InfraError(f"harness error: {result.get('failure_category') or 'retryable'}")

    outcome_lost = outcome is None or "native_score" not in outcome
    if not time_limit:
        if not result or outcome_lost:
            raise InfraError("run ended without result.json or a complete native_outcome.json")
        if result.get("error"):
            raise InfraError(f"harness error: {str(result['error'])[:200]}")

    return {
        "success": bool(
            not outcome_lost and outcome.get("complete") and outcome.get("task_success") is True
        ),
        "score": 0.0 if outcome_lost else 100 * float(outcome["native_score"]),
        "time_limit": time_limit,
        "outcome_lost": outcome_lost,
        "steps": None if outcome is None else outcome.get("steps"),
    }
