"""Run the pre-registered phase 1 analysis on a run's episode log.

    uv run python scripts/analyze.py --run-dir results/phase1
    uv run python scripts/analyze.py --run-dir results/phase1 --out /some/other/folder

Reads <run-dir>/episodes.jsonl (every attempt, as the runner wrote it) and configs/study.yaml,
and writes analysis.json and analysis.md into <run-dir>, or into --out if given. The methods
are those of docs/analysis_plan.md sections 6 and 8 and amendments A6, A10 and A12
(`planner_study.analysis`). Conditions that have not run yet are marked, not skipped.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from planner_study.analysis import build_report, render_markdown
from planner_study.runner import read_log

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--run-dir", required=True, type=Path, help="folder with episodes.jsonl")
    p.add_argument("--config", default=ROOT / "configs/study.yaml", type=Path)
    p.add_argument("--out", type=Path, help="output folder (default: the run dir)")
    args = p.parse_args()

    log = args.run_dir / "episodes.jsonl"
    if not log.is_file():
        raise SystemExit(f"no episode log at {log}: is --run-dir the folder run_study.py used?")
    rows = read_log(log)
    if not rows:
        raise SystemExit(f"{log} has no readable rows")
    cfg = yaml.safe_load(args.config.read_text())

    try:
        report = build_report(rows, cfg)
    except ValueError as error:
        raise SystemExit(f"{args.config}: {error}") from error
    out = args.out or args.run_dir
    out.mkdir(parents=True, exist_ok=True)
    (out / "analysis.json").write_text(json.dumps(report, indent=2) + "\n")
    (out / "analysis.md").write_text(render_markdown(report))
    print(f"{len(rows)} log rows -> {out / 'analysis.json'}, {out / 'analysis.md'}")


if __name__ == "__main__":
    main()
