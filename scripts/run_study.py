"""Run the phase 1 study, or show what is left to run.

    uv run python scripts/run_study.py --run-dir results/phase1 --dry-run
    uv run python scripts/run_study.py --run-dir results/phase1 --machine configs/machine.local.yaml

Arm A runs through RoboDojo's own evaluator (`planner_study.executors.model_alone`), arms B and
C through the uni-robot-agent fork (`planner_study.executors.planner`). The machine file says
where things are on the GPU machine (`configs/machine.example.yaml`). Every attempt is logged in
<run-dir>/episodes.jsonl; a setup error stops the run (decision D47).
"""

from __future__ import annotations

import argparse
import signal
from pathlib import Path

import yaml

from planner_study.executors.machine import Machine
from planner_study.layouts import is_sealed
from planner_study.runner import Executor, Job, pending, plan_jobs, read_log, run

ROOT = Path(__file__).resolve().parents[1]


class Dispatch:
    """Send each job to its arm's executor, created on first use; close() stops them all."""

    def __init__(self, cfg: dict, sealed: dict, machine: Machine, run_dir: Path):
        self.cfg, self.sealed, self.machine, self.run_dir = cfg, sealed, machine, run_dir
        self.arms = {c["id"]: c["arm"] for c in cfg["conditions"]}
        self.made: dict[str, Executor] = {}

    def __call__(self, job: Job) -> dict:
        from planner_study.executors.model_alone import make_model_alone_executor
        from planner_study.executors.planner import make_planner_executor

        kind = "model_alone" if self.arms[job.condition] == "model_alone" else "planner"
        if kind not in self.made:
            make = make_model_alone_executor if kind == "model_alone" else make_planner_executor
            self.made[kind] = make(self.cfg, self.sealed, self.machine, self.run_dir)
        return self.made[kind](job)

    def close(self) -> None:
        for executor in self.made.values():
            if close := getattr(executor, "close", None):
                close()


STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def stop_on_signals() -> None:
    """Ctrl-C, SIGTERM and SIGHUP stop the run once; later signals are ignored, so a second
    Ctrl-C cannot cut short the executors stopping their processes."""

    def interrupt(signum, frame):
        for sig in STOP_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)
        raise KeyboardInterrupt

    for sig in STOP_SIGNALS:
        signal.signal(sig, interrupt)


def check_run_dir(run_dir: Path, sealed_path: Path, machine: Machine | None) -> None:
    """Sealed layouts run only into the study's results/, with the study's limits; checks
    (other layouts, or a day1_check machine file) never run sealed layouts or write there."""
    study_results = (ROOT / "results").resolve()
    inside = run_dir.resolve().is_relative_to(study_results)
    sealed = sealed_path.resolve() == SEALED_FILE.resolve()
    day1 = bool(getattr(machine, "day1_check", False))
    if sealed and day1:
        raise SystemExit("day1_check is for check layouts only: use --sealed with another file")
    if sealed and not inside:
        raise SystemExit(f"sealed layouts run only into {study_results}: use a run dir there")
    if not sealed and inside:
        raise SystemExit(f"a check run cannot write into {study_results}: use another --run-dir")


SEALED_FILE = ROOT / "configs/sealed_layouts.yaml"
START_CHECK_FILE = ROOT / "configs/start_check.yaml"


def check_start_check(tasks: list[str], sealed_path: Path, record: dict) -> None:
    """Analysis plan A17: a sealed task with layouts that can fail RoboDojo's start-up check runs
    only after the final sealed set has passed that check."""
    waiting = [t for t in tasks if t in record["rejected"]]
    if (
        sealed_path.resolve() == SEALED_FILE.resolve()
        and waiting
        and record["sealed_set_passed"] is not True
    ):
        raise SystemExit(f"{waiting}: run scripts/start_check.py on the sealed layouts first (A17)")


def run_tasks(cfg: dict, layouts: dict, layout_path: Path, wanted: list[str] | None) -> list[str]:
    """The study runs its 8 tasks on the sealed list. Any other layout file (day-1 checks, the
    pilot) runs the tasks it names, so the pilot can use tasks outside the 8 (D64); it may not
    name a sealed layout."""
    if layout_path.resolve() == SEALED_FILE.resolve():
        names = list(cfg["tasks"])
    else:
        sealed = yaml.safe_load(SEALED_FILE.read_text())["layouts"]
        hits = [
            f"{task} {lid}"
            for task, ids in layouts.items()
            for lid in ids
            if is_sealed(task, lid, sealed)
        ]
        if hits:
            raise SystemExit(f"{layout_path} names sealed layouts: {hits}")
        names = list(layouts)
    return pick("--tasks", names, wanted)


def pick(option: str, names: list[str], wanted: list[str] | None) -> list[str]:
    """The names asked for, in the study's order. A name that doesn't exist is an error, so a typo
    can't look like a finished run."""
    unknown = sorted(set(wanted or ()) - set(names))
    if unknown:
        raise SystemExit(f"{option}: unknown {unknown}; choose from {names}")
    return [n for n in names if not wanted or n in wanted]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=ROOT / "configs/study.yaml", type=Path)
    p.add_argument(
        "--sealed",
        default=ROOT / "configs/sealed_layouts.yaml",
        type=Path,
        help="layout list; day-1 checks use configs/check_layouts.yaml (unsealed layouts)",
    )
    p.add_argument("--run-dir", required=True, type=Path)
    p.add_argument("--conditions", nargs="*", help="subset of condition ids")
    p.add_argument("--tasks", nargs="*", help="subset of tasks")
    p.add_argument("--machine", type=Path, help="machine file (see configs/machine.example.yaml)")
    p.add_argument("--dry-run", action="store_true", help="list pending jobs and exit")
    args = p.parse_args()

    cfg = yaml.safe_load(args.config.read_text())
    if not args.sealed.exists():
        raise SystemExit(f"{args.sealed} missing: write it with scripts/seal_layouts.py first")
    sealed = yaml.safe_load(args.sealed.read_text())
    conds = cfg.get("run_order") or [c["id"] for c in cfg["conditions"]]
    conds = pick("--conditions", conds, args.conditions)
    tasks = run_tasks(cfg, sealed["layouts"], args.sealed, args.tasks)
    jobs = plan_jobs(conds, tasks, sealed["layouts"])

    todo = list(pending(jobs, read_log(args.run_dir / "episodes.jsonl")))
    print(f"{len(jobs)} jobs, {len(todo)} pending")
    if args.dry_run:
        for job in todo:
            print(job.key)
        return
    if args.machine is None:
        raise SystemExit("--machine is required to run episodes")
    machine = Machine.load(args.machine)
    check_run_dir(args.run_dir, args.sealed, machine)
    check_start_check(tasks, args.sealed, yaml.safe_load(START_CHECK_FILE.read_text()))
    stop_on_signals()
    execute = Dispatch(cfg, sealed, machine, args.run_dir)
    try:
        run(jobs, args.run_dir, execute)
    finally:
        execute.close()


if __name__ == "__main__":
    main()
