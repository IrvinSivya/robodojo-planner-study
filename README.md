# Can GPT-6.3 Astra and Opus 5.6 help a robot pack a toolbox?

A study of whether an AI planner (Claude or GPT) helps a robot model finish long tasks. Everything
runs in simulation: [RoboDojo](https://github.com/RoboDojo-Benchmark/RoboDojo), a robot benchmark
built on NVIDIA Isaac Sim 5.1, with two ARX X5 arms.

![The last picture of all 13 pilot runs](docs/pilot_runs.jpg)

**[See the results site](https://robodojo-planner-study.vercel.app)**, with the video, numbers, and charts of every run.

**Status:** the pilot is done (13 runs of one task). The main study and the data flywheel have not
started.

## Pilot results

The task, `store_tools_in_toolbox`: put four tools in their matching slots, then move both arms back
to the start. Each setup has one result, from the same starting layout, with at most 900 movement steps. Five GPT
runs are not counted and were run again: four never started, and one was cut off by a plan's usage
limit ([D67, D68](docs/decisions.md)).

| Planner (thinking level) | Tools placed, planner alone | Tools placed, planner + robot model |
|---|---|---|
| GPT-6.3 Astra (max) | 3+ of 4 | 3+ of 4 |
| Claude Opus 5.6 (medium) | 3+ of 4 | 2 of 4 |
| GPT-6 Luna (extra high) | 0 | 0 |
| Claude Opus 5.5 (medium) | 0 | 0 |
| Claude Sonnet 5.5 (medium) | 0 | 0 |
| Claude Haiku 5.5 (medium) | 0 | 0 |

The robot model alone (WALL-OSS, no planner) also placed 0.

- **No run fully passed.** "3+" is a RoboDojo score of 75 out of 100: at least three tools counted,
  but the final check failed ([D75, D80](docs/decisions.md)).
- **The pilot does not show that the robot model helps a planner, or the other way round.** GPT-6.3
  Astra and Opus 5.6 never used the robot model, and the four planners that did placed no tools.
- **One run per setup is too few to compare them.** On another task, the robot model alone passed 3
  of 5 runs from the same starting layout and 4 of 5 from another.

These are local results, not official RoboDojo leaderboard entries. The numbers for every run are in
[site/data/](site/data/).

## The three arms

A robot model turns camera pictures and one instruction into arm movements. A planner is a general
agent that splits the task into steps. All arms get the same tasks and starting layouts.

| Arm | What runs | Tool |
|---|---|---|
| A. Robot model alone | WALL-OSS-1.0-lite gets the full task instruction | XPolicyLab `policy/WallX` adapter |
| B. Planner alone | The planner moves the arms with basic motion tools | uni-robot-agent, Direct mode |
| C. Planner + robot model | The planner can also send step instructions to the robot model | uni-robot-agent, Hybrid mode |

## Future implementations

None of this has run yet.

1. **Repeat the toolbox task.** Run each setup several times to see which gaps hold up.
2. **Run the full study.** Compare the three arms on RoboDojo's 8 Long-Horizon tasks, 10 layouts
   each, with five planners: Claude Opus 5.5, Sonnet 5.5, and Haiku 5.5, GPT-6.3 Astra, and GPT-6 Luna
   (11 conditions, 880 episodes). At the pilot's pace that is about 32 days on one GPU, so it needs to
   be smaller or use more machines.
3. **Start the data flywheel.** Keep the planner + robot model successes from other layouts, fine-tune
   the robot model on them, and test it alone on the held-out layouts. The control gets the same
   number of training steps on official demos only.

Two things to build before the full study: detecting a Claude plan's usage limit, as is already done
for Codex (D68), and saving each run's software versions next to its results.

The design, metrics, and statistics are fixed in [docs/analysis_plan.md](docs/analysis_plan.md)
before the main runs. Its change log lists every amendment.

## Where things are

```
configs/   conditions, tasks, and sealed layouts
docs/      analysis plan, decisions, how the upstream code fits together, GPU machine checklist
patches/   the exact changes in the uni-robot-agent fork
results/   where the main study's results will go (empty until it runs)
scripts/   study runner, analysis, machine checks, data for the results site
site/      results site for the pilot (plain HTML, CSS, and JavaScript; no videos or pictures in git)
src/       the planner_study package: runner, arm executors, recorder, analysis
tests/     unit tests (no simulator or GPU needed)
```

[docs/decisions.md](docs/decisions.md) lists every design decision with the options, the reason, and
where it is implemented.

## Run it

Without a GPU:

```bash
uv sync
uv run pytest
python3 -m http.server 4173 --directory site   # the results site
```

With the simulator, you need an RTX-class GPU with 48 GB, Isaac Sim 5.1, and the pinned versions in
[THIRD_PARTY.md](THIRD_PARTY.md). [docs/day1_checklist.md](docs/day1_checklist.md) covers checking the
machine. Then:

```bash
cp configs/machine.example.yaml configs/machine.local.yaml   # then fill in your paths
uv run python scripts/run_study.py --run-dir results/phase1 --machine configs/machine.local.yaml
uv run python scripts/analyze.py --run-dir results/phase1
```

- **Settings:** `configs/machine.example.yaml` says what the machine file holds (paths only). The
  settings that change an episode are in `configs/study.yaml` and `configs/wallx_bridge.toml`.
- **Stopping and continuing:** `run_study.py` logs every attempt in `episodes.jsonl` and continues
  where it stopped. `--dry-run` lists what is left. It stops when less than 10 GB of disk is free.
- **Outputs:** every output is kept. `scripts/pull_outputs.sh <user@host> <remote folder>
  <local folder>` copies a run folder off the machine and checks each file's SHA-256.
- **The fork:** arms B and C run on a small
  [fork of uni-robot-agent](https://github.com/IrvinSivya/uni-robot-agent/tree/planner-study). It
  lets the Claude planner use a plan login, connects WALL-OSS, and matches RoboDojo's own evaluator
  (version, cameras, seeds, and PhysX checks). It does not change planner prompts, tools, limits, or
  scoring. `scripts/setup_uni_robot_agent.sh` installs it and checks it against `patches/`.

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

## Limits

- **One run per layout and condition**, because the rules allow one seed. Small differences will not
  be significant.
- **10 layouts per task**, set by usage limits and budget, not by a power calculation. Conclusions
  use the pooled 80 episodes per condition; per-task numbers are descriptive only.
- **Planners are hosted models that change over time.** The model name and date are recorded per
  episode, but runs cannot be repeated exactly.
- **Results are local.** The RoboDojo team has not checked them.

## Licence

Code in this repo: Apache-2.0 (see [LICENSE](LICENSE)). Apache-2.0 was chosen because it matches
the main upstream code we build on (XPolicyLab, wall-x) and the WALL-OSS weights, and because it
includes an explicit patent grant.

Third-party code and weights keep their own licences; see [THIRD_PARTY.md](THIRD_PARTY.md).
In short: RoboDojo and uni-robot-agent are MIT; XPolicyLab, wall-x and the WALL-OSS-1.0-lite
weights are Apache-2.0. None of their code or weights is copied into this repo.
