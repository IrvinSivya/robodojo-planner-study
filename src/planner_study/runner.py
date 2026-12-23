"""Loop over conditions x tasks x sealed layouts, resuming after interruption.

Every attempt is appended as one JSON line to <run_dir>/episodes.jsonl and flushed to disk
before the next one starts, so a crash or a stopped machine loses at most the episode that
was running. On restart, finished jobs are skipped.

Retry rule (docs/analysis_plan.md, section 8): an infrastructure failure is retried from the
start, up to 3 attempts in all. After the third, the episode counts as a failure labelled
"other". A usage-limit pause is logged and the episode is restarted without using an attempt
(detected for the Codex planners only so far; how a Claude limit appears is not known, D68).
A setup error (a wrong setting or file, decision D47) stops the whole run: retrying cannot fix
it, and counting it would turn one mistake into many failures. For the same reason the run stops
when MAX_FAULTS_IN_A_ROW first attempts in a row, from different sources, end in an
infrastructure fault (decision D51): that pattern points at the machine, not at the episodes.
Each fault is logged and counts as an attempt; restarting the run continues where it stopped.
Only one process may run a run directory at a time (a lock file next to the log).
Before each attempt the disk of the run directory must have MIN_FREE_GB free, or the run stops
as a setup error with nothing logged (decision D54): a disk that fills during an episode would
turn into infrastructure faults. Copy finished episode folders off, delete them, and restart;
resuming reads only episodes.jsonl.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

MAX_ATTEMPTS = 3
MAX_FAULTS_IN_A_ROW = 3
MIN_FREE_GB = 10  # D54: above one untrimmed planner episode (about 1.5 GB) with wide headroom


def disk_free_gb(path: Path) -> float:
    """Free space on the disk that holds `path`, in GiB as `df -h` counts."""
    return shutil.disk_usage(path).free / 1024**3


class InfraError(Exception):
    """Simulator, harness, login or network fault: not the system's failure.

    `source` names what failed when one event can fault several jobs (for example one arm A
    launch that ran several layouts); the stop rule (D51) counts it once. Default: the job."""

    def __init__(self, message: str = "", *, source: str | None = None):
        super().__init__(message)
        self.source = source


class UsageLimitPause(Exception):
    """The planner's plan hit its usage limit: not a failure and not an attempt (section 8).

    The executor raises it after waiting for the limit to reset."""


class ConfigError(Exception):
    """A setup error made by the study, such as a wrong option or layout file. Stops the run."""


class RepeatedFaults(Exception):
    """Several first attempts in a row ended in faults: stop and check the machine."""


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


def _private(text: str) -> str:
    """Error text without the home folder, since the log is committed."""
    home = str(Path.home())
    return text.replace(home, "~") if home not in ("", "/") else text


def _append(path: Path, row: dict) -> None:
    # A line cut short by a crash must not swallow the next row: start on a fresh line.
    cut = path.exists() and path.stat().st_size and path.read_bytes()[-1:] != b"\n"
    with open(path, "a") as f:
        if cut:
            f.write("\n")
        f.write(json.dumps(row) + "\n")
        f.flush()
        os.fsync(f.fileno())


def run(jobs: Sequence[Job], run_dir: str | Path, execute: Executor) -> list[dict]:
    """Run every unfinished job once per pass until all are finished. Returns the log."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    log = run_dir / "episodes.jsonl"
    lock = open(run_dir / "episodes.lock", "w")  # noqa: SIM115 (held until the run ends)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise ConfigError(f"another run is using {log.name} in this run directory") from None
    try:
        return _run(jobs, log, execute)
    finally:
        lock.close()


def _run(jobs: Sequence[Job], log: Path, execute: Executor) -> list[dict]:
    faulty: set[str] = set()  # sources of first-attempt faults since the last result
    while True:
        rows = read_log(log)
        todo = list(pending(jobs, rows))
        if not todo:
            return rows
        attempts = {k: v["attempts"] for k, v in job_state(rows).items()}
        for job in todo:
            free = disk_free_gb(log.parent)
            if free < MIN_FREE_GB:
                raise ConfigError(
                    f"only {free:.1f} GB free on the run directory's disk (needs {MIN_FREE_GB}): "
                    "copy finished episode folders off, delete them, and restart"
                )
            attempt = attempts.get(job.key, 0) + 1
            started = datetime.now(UTC).isoformat()
            row = {"key": job.key, **asdict(job), "attempt": attempt, "started": started}
            try:
                result = execute(job)
                if clash := row.keys() & result.keys():
                    raise ValueError(f"executor result overwrites job fields: {sorted(clash)}")
                row |= {"status": "done", **result}
            except UsageLimitPause as e:
                row |= {"status": "usage_pause", "error": _private(str(e))[:500]}
                attempt -= 1
            except InfraError as e:
                row |= {"status": "infra_error", "error": _private(str(e))[:500]}
                if attempt >= MAX_ATTEMPTS:
                    row |= {"success": False, "score": 0.0, "failure_label": "other"}
                if attempt == 1:  # retries of a known-bad layout say nothing about the machine
                    faulty.add(e.source or job.key)
            row["ended"] = datetime.now(UTC).isoformat()
            _append(log, row)
            attempts[job.key] = attempt
            if row["status"] == "done":
                faulty = set()
            if len(faulty) >= MAX_FAULTS_IN_A_ROW:
                raise RepeatedFaults(
                    f"first attempts of {len(faulty)} jobs in a row ended in infrastructure "
                    f"faults; the last: {row['error']}"
                )


def final_results(rows: list[dict]) -> dict[str, dict]:
    """The last row of each finished job: the one used in the analysis."""
    state = job_state(rows)
    out = {}
    for r in rows:
        if state[r["key"]]["finished"]:
            out[r["key"]] = r
    return out
