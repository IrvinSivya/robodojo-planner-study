"""Loop over conditions x tasks x sealed layouts, resuming after interruption.

Every attempt is appended as one JSON line to <run_dir>/episodes.jsonl and flushed to disk
before the next one starts, so a crash or a stopped machine loses at most the episode that
was running. On restart, finished jobs are skipped.

Retry rule (docs/analysis_plan.md, section 8): an infrastructure failure is retried from the
start, up to 3 attempts in all. After the third, the episode counts as a failure labelled
"other". A usage-limit pause is logged and the episode is restarted without using an attempt.
A setup error (a wrong setting or file, decision D47) stops the whole run: retrying cannot fix
it, and counting it would turn one mistake into many failures.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

MAX_ATTEMPTS = 3


class InfraError(Exception):
    """Simulator, harness, login or network fault: not the system's failure."""


class UsageLimitPause(Exception):
    """The planner's plan hit its usage limit: not a failure and not an attempt (section 8).

    The executor raises it after waiting for the limit to reset."""


class ConfigError(Exception):
    """A setup error made by the study, such as a wrong option or layout file. Stops the run."""


@dataclass(frozen=True)
class Job:
    condition: str
    task: str
    layout_id: int

    @property
    def key(self) -> str:
        return f"{self.condition}/{self.task}/{self.layout_id}"


# An executor runs one episode and returns at least {"success": bool, "score": float}.
Executor = Callable[[Job], dict]


def plan_jobs(
    conditions: Sequence[str], tasks: Sequence[str], sealed: Mapping[str, Sequence[int]]
) -> list[Job]:
    """All jobs, condition by condition, then task, then layout."""
    missing = [t for t in tasks if t not in sealed]
    if missing:
        raise ValueError(f"no sealed layouts for: {missing}")
    return [Job(c, t, int(lid)) for c in conditions for t in tasks for lid in sealed[t]]


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    pass  # a line cut short by a crash; the attempt is simply rerun
    return rows


def job_state(rows: list[dict]) -> dict[str, dict]:
    """Per job key: attempts so far and whether the job is finished."""
    state: dict[str, dict] = {}
    for r in rows:
        s = state.setdefault(r["key"], {"attempts": 0, "finished": False})
        if r["status"] == "usage_pause":
            continue
        s["attempts"] += 1
        if r["status"] == "done" or s["attempts"] >= MAX_ATTEMPTS:
            s["finished"] = True
    return state


def pending(jobs: Sequence[Job], rows: list[dict]) -> Iterator[Job]:
    state = job_state(rows)
    for job in jobs:
        if not state.get(job.key, {}).get("finished", False):
            yield job


def _append(path: Path, row: dict) -> None:
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())


def run(jobs: Sequence[Job], run_dir: str | Path, execute: Executor) -> list[dict]:
    """Run every unfinished job once per pass until all are finished. Returns the log."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    log = run_dir / "episodes.jsonl"
    while True:
        rows = read_log(log)
        todo = list(pending(jobs, rows))
        if not todo:
            return rows
        attempts = {k: v["attempts"] for k, v in job_state(rows).items()}
        for job in todo:
            attempt = attempts.get(job.key, 0) + 1
            started = datetime.now(UTC).isoformat()
            row = {"key": job.key, **asdict(job), "attempt": attempt, "started": started}
            try:
                result = execute(job)
                if clash := row.keys() & result.keys():
                    raise ValueError(f"executor result overwrites job fields: {sorted(clash)}")
                row |= {"status": "done", **result}
            except UsageLimitPause as e:
                row |= {"status": "usage_pause", "error": str(e)[:500]}
                attempt -= 1
            except InfraError as e:
                row |= {"status": "infra_error", "error": str(e)[:500]}
                if attempt >= MAX_ATTEMPTS:
                    row |= {"success": False, "failure_label": "other"}
            row["ended"] = datetime.now(UTC).isoformat()
            _append(log, row)
            attempts[job.key] = attempt


def final_results(rows: list[dict]) -> dict[str, dict]:
    """The last row of each finished job: the one used in the analysis."""
    state = job_state(rows)
    out = {}
    for r in rows:
        if state[r["key"]]["finished"]:
            out[r["key"]] = r
    return out
