# Planner study on RoboDojo

Does a general AI planner help a strong open robot model on long tasks? And can the planner's
successful episodes be used to train that robot model?

Status: **pilot done, main study not started.** The pilot ran each of the 11 conditions once on one
toolbox task (`store_tools_in_toolbox`, not one of the study's tasks), plus Claude Opus 5.6 alone
and with the robot model. GPT-6.3 Astra placed at least three of the four tools in both of its runs. Opus 5.6
placed at least three alone and two with the robot model available. RoboDojo counted none in the
other runs, and no run was a full success. Neither GPT-6.3 Astra nor
Opus 5.6 ever used the robot model. One try each is too few to compare models or arms. `site/` shows every run with its video. Every number in this repo is a local result, not an
official RoboDojo leaderboard entry.

## Question

A robot system can have two parts: a robot model that turns one instruction into arm movements,
and a planner (a general agent such as Claude or GPT) that splits a task into steps. We compare,
on the same tasks and the same layouts:

| Arm | What runs | Tool |
|---|---|---|
| A. Robot model alone | WALL-OSS-1.0-lite gets the full task instruction | XPolicyLab `policy/WallX` adapter |
| B. Planner alone | The planner moves the arm with basic motion tools | uni-robot-agent, Direct mode |
| C. Planner + robot model | The planner sends step instructions to the robot model | uni-robot-agent, Hybrid mode |

Phase 1 runs these arms on RoboDojo's 8 Long-Horizon tasks, 10 layouts each, with five planner
models: Claude Opus 5.5, Sonnet 5.5 and Haiku 5.5, GPT-6.3 Astra and GPT-6 Luna (11 conditions,
880 episodes). Phase 2 is a data flywheel: keep the planner + robot model
successes on other layouts, fine-tune the robot model on them, and test it alone on the held-out
layouts against an equal-steps control trained on official demos only.

The full design, metrics and statistics are fixed in [docs/analysis_plan.md](docs/analysis_plan.md)
before any run. How the upstream code fits together is in
[docs/integration_notes.md](docs/integration_notes.md).

Every design decision, with the options considered, the reason and where it is implemented, is
listed in [docs/decisions.md](docs/decisions.md). A new decision gets an entry there in the same
commit that implements it.

## Rules followed

RoboDojo Agent Track rules (in force since 2026-11-14): no memory across episodes, no
task-specific prompts, no tuning on the test tasks, one seed for agent runs. Planners see RGB
images only, with no depth and no segmentation service. The harness runs with its defaults
except these documented changes: the Claude plan login, the WALL-OSS connector, per-task prompt
hints off, no SAM3 and no depth ([decisions](docs/decisions.md) D9, D14, D17, D28, D29). Every
arm runs the same RoboDojo version, `1c17559` (RoboDojo Verified, D34). All arms get RoboDojo's
short native instruction, the text WALL-OSS reads in arm A, so every arm sees the same task text;
the longer official task description is not used (D30, D40). The
flywheel trains on RoboDojo rollouts, which the rules forbid for official entries, so phase 2 is
a local study only.

## Layout

```
configs/   run configs (conditions, tasks, sealed layouts)
docs/      analysis plan, decisions, integration notes, day-1 checklist
results/   per-episode results (committed), summary tables
scripts/   study runner, analysis, setup checks, data for the results site
site/      results site for the pilot (plain HTML, CSS and JavaScript; its videos are not in git)
src/       planner_study package (layout selection, recorder, stats)
tests/     unit tests (no simulator needed)
```

## Reproduce

Code in this repo runs without a GPU:

```bash
uv sync
uv run pytest
```

Arms B and C run on a small public fork of uni-robot-agent
([IrvinSivya/uni-robot-agent](https://github.com/IrvinSivya/uni-robot-agent/tree/planner-study)).
It lets the Claude planner use a plan login, connects WALL-OSS as the robot model (and logs its
memory restarts), and pins the RoboDojo connector to RoboDojo `1c17559` (RoboDojo Verified) with
the same camera settings, per-layout random seed and PhysX checks as RoboDojo's own evaluator; it
does not change planner prompts, tools, limits or scoring. The exact diffs are in
[patches/](patches/).
`scripts/setup_uni_robot_agent.sh` installs the fork, checks it against those diffs, and
`tests/fork/` tests it without a simulator.

Running the simulator needs an RTX-class GPU with 48 GB, Isaac Sim 5.1 and the pinned upstream
repos in [THIRD_PARTY.md](THIRD_PARTY.md). Step-by-step instructions will be added once the
setup has been run end to end. The study runs and is analysed with:

```bash
uv run python scripts/run_study.py --run-dir results/phase1 --machine configs/machine.local.yaml
uv run python scripts/analyze.py --run-dir results/phase1
```

`configs/machine.example.yaml` says what the machine file holds (paths only; every setting that
changes an episode is in `configs/study.yaml`). `run_study.py` logs every attempt in
`results/phase1/episodes.jsonl` and continues where it stopped; `--dry-run` lists what is left.
It stops before an episode when the run directory's disk has less than 10 GB free: copy the
finished episode folders off the machine, delete them there, and start it again (D54).
Every output is kept, videos included; `scripts/pull_outputs.sh <user@host> <remote folder>
<local folder>` copies a run folder off the machine and checks each file's SHA-256 (D59).
`analyze.py` writes the pre-registered tests and tables (analysis plan section 6) next to it.

## Limits

- One seed per agent condition, as the rules require. Small differences will not be significant.
- 10 layouts per task, set by usage limits and budget, not by a power calculation. Conclusions
  use the pooled 80 episodes per condition; per-task numbers are descriptive only.
- Planners are hosted models that change over time. The model name and date are recorded per
  episode, but runs cannot be repeated exactly.
- Results are local. They have not been checked by the RoboDojo team.

## Licence

Code in this repo: Apache-2.0 (see [LICENSE](LICENSE)). Apache-2.0 was chosen because it matches
the main upstream code we build on (XPolicyLab, wall-x) and the WALL-OSS weights, and because it
includes an explicit patent grant.

Third-party code and weights keep their own licences; see [THIRD_PARTY.md](THIRD_PARTY.md).
In short: RoboDojo and uni-robot-agent are MIT; XPolicyLab, wall-x and the WALL-OSS-1.0-lite
weights are Apache-2.0. None of their code or weights is copied into this repo.
