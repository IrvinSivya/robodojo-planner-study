"""Run the phase 1 study, or show what is left to run.

    uv run python scripts/run_study.py --run-dir results/phase1 --dry-run

The real executors (RoboDojo evaluator for arm A, uni-robot-agent for arms B and C) are not
written yet; see docs/integration_notes.md. Until then only --dry-run works.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml

from planner_study.runner import Job, pending, plan_jobs, read_log, run

ROOT = Path(__file__).resolve().parents[1]


def not_ready(job: Job) -> dict:
    raise NotImplementedError(f"no executor for condition {job.condition} yet")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=ROOT / "configs/study.yaml", type=Path)
    p.add_argument("--sealed", default=ROOT / "configs/sealed_layouts.yaml", type=Path)
    p.add_argument("--run-dir", required=True, type=Path)
    p.add_argument("--conditions", nargs="*", help="subset of condition ids")
    p.add_argument("--dry-run", action="store_true", help="list pending jobs and exit")
    args = p.parse_args()

    cfg = yaml.safe_load(args.config.read_text())
    if not args.sealed.exists():
        raise SystemExit(f"{args.sealed} missing: compute it with planner_study.layouts first")
    sealed = yaml.safe_load(args.sealed.read_text())["layouts"]
    conds = cfg.get("run_order") or [c["id"] for c in cfg["conditions"]]
    if args.conditions:
        conds = [c for c in conds if c in args.conditions]
    jobs = plan_jobs(conds, cfg["tasks"], sealed)

    todo = list(pending(jobs, read_log(args.run_dir / "episodes.jsonl")))
    print(f"{len(jobs)} jobs, {len(todo)} pending")
    if args.dry_run:
        for job in todo:
            print(job.key)
        return
    run(jobs, args.run_dir, not_ready)


if __name__ == "__main__":
    main()
