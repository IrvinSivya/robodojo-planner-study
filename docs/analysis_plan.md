# Analysis plan

Written 2026-12-10, before any episode was run. Changes after this date go in the change log at
the end, with the date and the reason. Nothing here is changed after seeing results without a
change-log entry that says so.

## 1. Question

Under RoboDojo's current Agent Track rules, does a general AI planner help or hurt a strong open
robot model on long tasks, and does the answer depend on which planner is used?

Phase 2 asks a second question: if the planner + robot model's successful episodes are used as
training data, does the robot model alone get better on layouts it never saw during collection?

## 2. Arms and conditions

| Arm | What runs | Harness |
|---|---|---|
| A. Robot model alone | WALL-OSS-1.0-lite, full task instruction | RoboDojo evaluator + XPolicyLab `policy/WallX` |
| B. Planner alone | Planner moves the arm with the harness's basic motion tools | uni-robot-agent, Direct mode |
| C. Planner + robot model | Planner sends step instructions to WALL-OSS-1.0-lite (`actor_act`) and may also use the basic tools | uni-robot-agent, Hybrid mode |

Planners (one fixed model per provider):

- P1: Claude Sonnet 5.5, through Claude Code / the Claude Agent SDK on a Claude plan login.
  uni-robot-agent blocks plan logins, so P1 runs with a 2-line patch that only passes the
  login token through (`patches/uni-robot-agent/`). Every P1 result is reported with that note.
- P2: GPT-6.2 Sol, through Codex on a ChatGPT plan login. Fallback: GPT-6 Luna, used only if
  P2 cannot complete the pilot (section 8). If the fallback is used, the condition is renamed and
  the switch is reported.

Conditions: A, B-P1, B-P2, C-P1, C-P2. That is 5 conditions x 80 episodes = 400 episodes.

Rules for all arms: no memory across episodes, no task-specific prompts, harness used unchanged
(default prompts, tools, step and time limits), no tuning on the 8 test tasks, one seed for agent
runs. Any setting that must be chosen (for example reasoning effort) is fixed during the pilot on
tasks outside the 8 and then frozen.

## 3. Tasks and sealed layouts

Tasks: the 8 tasks in RoboDojo's Long-Horizon suite, as listed in RoboDojo at the commit pinned
in THIRD_PARTY.md. The exact names go in `configs/sealed_layouts.yaml`.

Layouts: 10 per task, the same 10 in every condition. They are chosen by this rule, which does
not depend on any result:

1. Layout set: RoboDojo evaluation seed 0 (`--seed 0`), the default. RoboDojo's evaluator loads
   the files `Assets/Eval_Layout/RoboDojo/<config>/0/<task>_<N>.json`, sorts them by N, and
   numbers them 0, 1, 2, ... (`env/seed_manager/seed_manager.py`, `init_eval`). That number is
   the layout id. Candidates are all layout ids for the task (50 expected for each Long-Horizon
   task, `eval_nums: 50`; the real count is read from the Assets folder and written down).
2. Each candidate gets the key `SHA-256("robodojo-planner-study-2026-12-10:<task>:<layout_id>")`.
3. The 10 candidates with the smallest keys (as hex strings) are sealed.

Layout sets for seeds 1 and 2 are not used in phase 1.

The rule is implemented in `src/planner_study/layouts.py` and tested. The resulting list is
committed to `configs/sealed_layouts.yaml` before the first main run. Sealed layouts are never
used for training, prompt design, pilot runs or debugging.

## 4. What is recorded per episode

- Condition, task, layout id, simulator seed, start and end time (UTC).
- Success (RoboDojo's own success check) and the RoboDojo score for the episode.
- Planner: provider, exact model string as reported by the CLI, CLI and SDK versions, reasoning
  setting, login type (plan), and whether a usage limit paused the episode.
- Upstream commits (RoboDojo, XPolicyLab, uni-robot-agent), checkpoint id and revision.
- Number of planner turns, robot model calls, wall-clock minutes, GPU memory peak.
- For arms B and C: the planner transcript (kept out of git if it contains anything private).
- Video of every episode (kept out of git; published on the results site).

Raw per-episode rows go in `results/` as JSON lines and are committed.

## 5. Metrics

Primary: success rate (share of the 80 episodes that RoboDojo marks successful).

Secondary: mean RoboDojo score (the benchmark's partial-progress score, 0 to 100).

Also reported, not tested: minutes per episode, planner turns, robot model calls, and usage-limit
pauses.

## 6. Comparisons and statistics

All comparisons are paired: the same task and layout in both conditions.

Primary family (success rate, 4 tests):

1. C-P1 vs A, 2. C-P2 vs A (does the planner help the robot model?)
3. C-P1 vs B-P1, 4. C-P2 vs B-P2 (does the robot model help the planner?)

Secondary family (success rate, 2 tests): C-P1 vs C-P2, B-P1 vs B-P2.

Score family: the same 6 comparisons on the RoboDojo score.

Tests and intervals:

- Success: exact two-sided McNemar test on the discordant pairs. Difference in success rate with a
  95% confidence interval from a paired bootstrap that resamples layouts within each task
  (10,000 resamples, seed 20261210).
- Score: mean paired difference, 95% CI from the same bootstrap, and a two-sided paired sign-flip
  permutation test (100,000 random flips, seed 20261210).
- Multiple tests: Holm-Bonferroni at alpha = 0.05 within each family. Adjusted p-values are
  reported for every test, significant or not.
- Per-task results are shown for description only (10 episodes per task is too few to test).

Expected sensitivity (estimate, my own simulation, not from a source): with 80 pairs, a baseline
success of 32%, and Holm at alpha/4, a true gain of 25 points is detected about 80% of the time,
15 points about 30% of the time, and 10 points about 10% of the time. So a null result on a
small effect is not evidence of no effect, and it will be reported that way.

## 7. Failure labels

Every failed episode gets one label:

- **planner**: the planner gave a wrong, impossible or badly ordered step, stopped early, or
  claimed success when the task was not done.
- **robot model**: the planner gave a correct, doable step and the robot model did not carry it
  out (arm C), or the model failed on its own (arm A).
- **other**: simulator or harness fault, physics glitch, or a time limit hit for reasons outside
  both parts.

Arm A failures can only be robot model or other; arm B failures can only be planner or other.

Blinding: the labeller sees the video and the planner's step list with the planner name,
condition and episode id replaced by a random code. Episodes are shown in random order (seed
20261210). The key is kept in `notes/` until labelling is finished. Planner identity can sometimes
be guessed from writing style; this is a known limit.

Check on consistency: a random 20% of labelled episodes (seed 20261210) are labelled a second time
at least 7 days later, without seeing the first label. Agreement (Cohen's kappa) is reported. If a
second person is available, they label the same 20% instead.

## 8. Sanity checks and stopping rules

Checks (before main runs):

- Arm A vs the leaderboard: WALL-OSS-1.0-lite's Long-Horizon entry is 49.94 score and 32.25%
  success (leaderboard read 2026-12-10). After arm A's 80 episodes, if 32.25% lies outside the
  95% Wilson interval of our success rate, we stop and find the cause before running B and C.
  The cause and fix are reported. Note: the leaderboard figure probably covers all three layout
  sets (summaries expect seeds 0, 1, 2), ours covers 10 seed-0 layouts per task, so only a
  large gap is a warning sign.
- Arm B vs published planner-alone numbers (official leaderboard GPT-6 Astra Long-Horizon 21.45;
  uni-robot-agent paper). These are different planners, so this is a plausibility check only:
  a planner-alone result near zero on every task points to a setup fault and is investigated.

Pilot (on tasks outside the 8; never on sealed layouts): about 10 episodes to measure time,
memory and usage-limit use, and to fix any free settings. After the pilot, all versions and
settings are frozen and recorded in `configs/`.

Stopping rules:

- No early stopping for good or bad results. Each condition runs all 80 episodes.
- Infrastructure failures (simulator crash, harness error, login expiry, network error before the
  episode ends) are rerun from the start, up to 2 times. Every attempt is logged. If the third
  attempt also fails for infrastructure reasons, the episode counts as a failure labelled other.
- Usage-limit pauses are not failures. The run waits and continues the same episode if the harness
  allows it; otherwise the episode is restarted and the restart is logged.
- If a planner model is retired or changed by the provider during a run, that condition stops.
  The finished episodes are reported as a partial condition and are not merged with a new model.

## 9. Phase 2: data flywheel

Goal: test whether planner + robot model successes improve the robot model alone.

Sealed test set: the phase 1 sealed layouts (section 3). Nothing from them is used for training.
`src/planner_study/layouts.py` is used by the collector to refuse sealed layouts.

Collection:

- Condition: arm C with the planner that had the higher arm C success rate in phase 1 (ties: the
  one with fewer minutes per episode). Same harness and settings as phase 1.
- Layouts: the 40 unsealed seed-0 layouts of each chosen task, in order of the same SHA-256 key
  after the sealed ones. If more are needed, the seed-1 and seed-2 layout sets follow. Before any
  layout file is used for collection, its content hash is compared with the sealed layout files;
  a match is skipped and logged.
- Tasks: start with the 3 Long-Horizon tasks with the highest arm C success in phase 1 (ties broken
  by task name), as a proof; extend to all 8 if the proof shows any gain and budget allows.
- Recording: every step, in the official dataset's LeRobot v3.0 layout (section c of the
  integration notes).

Filters (fixed now):

- Success only: keep episodes RoboDojo marks successful.
- Idle frames: a frame is idle if, against the previous frame, the commanded end-effector position
  changes by less than 1 mm, the rotation by less than 0.01 rad, and the gripper command by less
  than 0.01 (normalised). Runs of more than 10 idle frames (0.4 s at 25 fps) are cut to their
  first frame. Thresholds may be checked on the official demos (they should remove almost
  nothing there) but not tuned on collected data.

Training runs (wall-x training code, same hyperparameters, same number of extra steps N from the
released RoboDojo checkpoint):

1. Flywheel: official demos of the chosen tasks + filtered planner successes.
2. Control: official demos of the chosen tasks only.
3. Optional: official demos + unfiltered planner episodes (successes and failures, no idle
   filter), to show what filtering does.

N is fixed after the training dry run and before any collected data is used: N = steps for 3
passes over the filtered flywheel data, rounded up to the next 500. Training seeds: 1, 2, 3 if the
budget allows; otherwise seed 1 only, and that is stated.

Test: each fine-tuned model alone (arm A setup) on the sealed layouts of the chosen tasks.

- Primary: run 1 vs run 2, success rate, paired by layout (McNemar + paired bootstrap, as in
  section 6). With several training seeds, the per-layout success is averaged over seeds and the
  paired bootstrap is used; the McNemar test is then run on seed 1 only.
- Secondary: run 1 vs the original model (the arm A results), run 3 vs run 1. Holm within the
  phase 2 family.

Labels: phase 2 trains on RoboDojo rollouts, which the rules forbid for official entries. All
phase 2 results are labelled local study only.

## 10. Reporting

- All conditions, all tests, all adjusted p-values, including null results.
- Raw per-episode rows committed in `results/`.
- Limits stated next to the results: one seed, hosted models that change, local results only,
  and the measured run-to-run variation of arm A (A15).

## Amendments

Dated changes decided after the first version and before any run. Where an amendment and the
text above disagree, the amendment wins.

**A1 (2026-12-10, replaced by A8): one RoboDojo version for all arms.** uni-robot-agent only runs on RoboDojo
`ee67a1468510da7624a089164402359f2afc72c8` (2026-08-31). Arm A runs on the same commit, with
the WallX adapter from XPolicyLab `6baccd57ff958570d0db1588370289ee36c8bb70` (the XPolicyLab
version uni-robot-agent's robot-model bridge is pinned to). So all arms share the task code,
rewards and scoring. The leaderboard was probably scored on a newer RoboDojo, so the arm A
sanity check (section 8) stays a rough check; a gap is reported with this reason in mind.

**A2 (2026-12-10): forked harness.** Arms B and C run on a public fork of uni-robot-agent
(github.com/IrvinSivya/uni-robot-agent, branch `planner-study`, based on upstream
`5e97206af530228bfcb5678a59800fefe3f4a55c`) with two documented changes, listed with their exact
diffs in `patches/`:
1. Claude plan login: the token is passed to Claude Code instead of being blanked (P1 only).
2. End-effector robot-model connector for WALL-OSS-1.0-lite (arm C only): an X5 end-effector
   action profile, and forwarding of the model's within-episode memory fields between chunks.
   No planner prompt, tool, step limit or scoring code changes. Memory never crosses episodes.
Every B and C result is reported with this note.

**A3 (2026-12-10): flywheel training mix confirmed.** The flywheel run trains on official demos
plus filtered planner successes, and is compared with official demos alone for the same number
of training steps (section 9, runs 1 and 2). This replaces the project brief's "planner
successes alone". Reason: it measures what the planner data adds on top of the demos the model
already learned from, and avoids comparing against a model that may forget its demos.

**A4 (2026-12-10): per-task hints off.** uni-robot-agent adds a short hint per task to the
planner prompt by default (`--include-extra-task-requirements`, from its
`resources/prompts/robodojo/instruction_supplements.json`; 7 of the 8 Long-Horizon tasks have
one). That is a task-specific prompt, which section 2 rules out, and arm A gets no such text.
Every planner condition (B and C) runs with the existing option
`--no-include-extra-task-requirements`; no code change. The setting is fixed in
`configs/study.yaml` (`planner_run`) and `src/planner_study/ura.py` refuses to build a planner
command without it. This is the one harness default the study changes; every B and C result is
reported with this note.

**A5 (2026-12-10): planner run settings.** Every planner condition (B and C) runs with:
uni-robot-agent's packaged general skill library on and skill writing off
(`--no-skill-writing`; the frozen file list and hashes are in `configs/skills_manifest.yaml`);
no SAM3 segmentation service (`--no-sam3`); RGB only, no depth (`--no-depth`, camera calibration
kept). Every arm gets RoboDojo's native task instruction at `ee67a146`, listed per task in
`configs/instructions.yaml`. Reasons: RoboDojo's Agent Track rules list RGB images,
proprioception and camera intrinsics and extrinsics as permitted observations, not depth, and
allow a general skill library; the SAM3 weights are gated and not openly licensed; the official
Detail Description the current rules name was added to RoboDojo on 2026-11-15, after the pinned
commit (A1). Limits, reported with the results: planner perception may be weaker than the
harness default, and the short instruction may under-specify some tasks for the planner arms.
A5 changes two more harness defaults (depth, and the SAM3 choice), so A4's "the one harness
default the study changes" no longer holds. Details and sources: `docs/decisions.md`.

**A6 (2026-12-10): five planner models.** Replaces "one fixed model per provider" (section 2).
The planner conditions are, with B and C for each:

| Id | Planner | Provider plan |
|---|---|---|
| P1 | Claude Sonnet 5.5 | Claude |
| P2 | GPT-6.2 Sol | ChatGPT (Codex) |
| P3 | Claude Opus 5.5 | Claude |
| P4 | Claude Haiku 5.5 | Claude |
| P5 | GPT-6 Luna | ChatGPT (Codex) |

That is 11 conditions and 880 episodes. The list is fixed now. Every condition runs all 80
episodes whatever the results of the others; there is no rule for dropping one, and GPT-6 Luna is
no longer a fallback for P2. Run order (fixed, not result-dependent): arm A, then P3, then P1
and P2, then P4 and P5. Exact model strings are read from each plan login in the pilot, on
tasks outside the 8, and recorded before the first sealed episode.

Statistics. The section 6 families stay as written for P1 and P2. A third family, the model
family, covers the added planners: for each of P3, P4 and P5, C vs A and C vs B (6 tests), plus
arm C within each provider: P3 vs P1, P1 vs P4, P2 vs P5 (3 tests); Holm-Bonferroni at
alpha = 0.05 over these 9 tests, with the same methods as section 6. The same 9 comparisons are
repeated on the RoboDojo score as their own family. More tests per family lower the power for
each one (section 6 sensitivity). Phase 2 (section 9) picks its collection planner among all
five by the same rule.

**A7 (2026-12-11): GPT-6.3 Astra replaces GPT-6.2 Sol as P2.** OpenAI released GPT-6.3 Astra on
2026-12-11 in ChatGPT, Codex and the API (API identifier `gpt-6.3-astra`). P2 is now GPT-6.3
Astra, through Codex on the ChatGPT plan login; conditions B-P2 and C-P2 keep their ids, place in
the run order (week 1) and statistics (section 6 and A6). Codex's Persistent mode, which lets
Astra work on one request for hours, stays off: each episode has the harness's own time budget
and planner loop. The model string the plan login exposes, and that Astra is available on the
plan, are checked in the pilot before the first sealed episode. Decided before any run.

**A8 (2026-12-15): all arms move to RoboDojo 1c17559 (RoboDojo Verified).** Replaces A1. Every
arm runs RoboDojo `1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e` (main on 2026-12-13, 34 commits
after `ee67a146`) with its own submodules: XPolicyLab `e17e8b0934d193374a1aa16d90c9f0c64ca46d2e`,
IsaacLab and cuRobo unchanged. Every arm uses the Hugging Face assets `RoboDojo-Benchmark/RoboDojo`
at `7289160159f99f9a65d3dc56921b053e14676326` (ASSET_VERSION 2026.12.01). Arm A uses the WallX
adapter from that XPolicyLab; its code is the same as at `6baccd57`. Arms B and C get a third
fork commit (A2; `patches/uni-robot-agent/0003-*`): the new version pins; the zero-delay camera
settings and headless viewport that RoboDojo's own evaluator uses; RoboDojo's random seed set to
the episode's layout id, as arm A's evaluator does (uni-robot-agent used 0 for every episode);
a missing video folder; and flags in the outcome for episodes RoboDojo marks unstable or PhysX
broken. No planner prompt, tool, step limit or scoring change. A5's instruction commit becomes
`1c17559`; A5's reason that the Detail Description came after the pinned commit no longer holds
(D34). Which instruction every arm gets, and whether the sealed candidates are all layout ids or
only 0-49, are pending owner decision (`docs/decisions.md`, open questions 4 and 7) and are fixed
here before the first sealed run. Until then every arm keeps RoboDojo's short native instruction,
read at `1c17559`; only `organize_table` changed (`configs/instructions.yaml`). Seed-0 `arx_x5`
layout counts: fill_pen_holder 55, classify_objects 55, put_bottles_into_dustbin 55,
play_tic_tac_toe 75, fill_egg_holder 65, organize_table 55, make_kong 65, play_stacking_toy 55.
Section 9's "40 unsealed" layouts become the candidate count minus 10.

Reasons: one current version for every arm. It has the camera fix (upstream `6e3190f`,
2026-09-12): on the old version each camera frame was one render behind the physics. It has the
task and scoring fixes of RoboDojo Verified (2026-12-01). It is easier to defend. The old pin's
asset revision no longer exists on Hugging Face. The owner also aimed to be closer to the
leaderboard; this holds for RoboDojo's current code, not for the WallX leaderboard entry
(2026-10-28), which predates Verified. On 2026-10-28 RoboDojo main was `f57e163` (2026-10-21):
12 files changed from `ee67a146`, against 95 files in `task/`, `env/` and `src/` from `f57e163` to
`1c17559`, and the camera fix is already in `f57e163`. Which commit the entry used is unverified.
Day-1 setup check (old version, unsealed make_kong layouts 0-4, not study data): WALL-OSS solved
0 of 5 in two runs without the camera settings and 2 of 5 with them added by hand.

Changes reported with the results:
- Every arm launches Isaac with RoboDojo's zero-delay camera settings, so frames match the
  physics. (Without them RoboDojo `1c17559` adds a render pass per capture instead.)
- Every arm seeds RoboDojo with the layout id. Task code re-seeds from it before random choices
  (make_kong's discarded tile, every tic-tac-toe opponent move), so all arms face the same
  episode on the same layout. Upstream uni-robot-agent used seed 0 for every episode.
- Task and reward code changed for all 8 tasks, so scores are not comparable with `ee67a146`.
- RoboDojo now ends an episode it marks unstable, with success false (make_kong and
  play_tic_tac_toe can do this). Arm A's evaluator leaves such episodes out of its own count.
  Every arm records them, together with PhysX-broken episodes and instability found at reset,
  and one rule for all arms is fixed before the first sealed run.
- PhysX checks differ between arms (also true before A8): arm A turns them on only for tasks with
  an articulation (of the 8, only fill_egg_holder); uni-robot-agent turns them on for every task.
- Arm A and arm C each use their own WallX server.
- Scores use RoboDojo's native reward only; its new VLM rubric is not used.

Limit: the leaderboard's WALL-OSS entry (2026-10-28) predates RoboDojo Verified and was likely
produced on code much nearer `ee67a146` plus the camera fix (unverified), so the arm A check
(section 8) is weaker under A8, not stronger. Upstream says Verified has minimal impact on
results; this is not checked. Sealed layouts are kept out of debugging only by id: at
`7289160`, play_tic_tac_toe layout files 0-54 are byte-identical (also in the older asset copy
`35ab585` that was checked), so the day-1 setup run on ids 1-5 used the same layout file as 9 of
the 10 sealed ids under section 3 (all but 62); such episodes differ only in the random seed.
How to handle this is open question 8 in `docs/decisions.md`, settled before sealing. The day-1 runs on the old version are
setup checks, not study results.

**A9 (2026-12-16): three more fork commits.** Arms B and C run fork commit
`fa7e3b89a720535b08cae69d96a197ec3fde165b`, three commits after A8's (A2;
`patches/uni-robot-agent/0004-*` to `0006-*`):
1. A robot-model call (`actor_act`) that names only one arm now runs; the other arm holds its
   measured pose. Before, such a call failed before any step (GPU smoke test, 2026-12-16).
2. The WALL-OSS bridge logs every keyframe memory start with its reason. Section 4's record for
   arm C adds the number of memory restarts per episode: logged starts minus one, or 0 if the
   model was never called (D15).
3. RoboDojo's PhysX log monitor follows RoboDojo's own rule in every arm: on only for tasks whose
   config declares an articulation (of the 8, `fill_egg_holder`). This replaces A8's note that
   PhysX checks differ between arms.
No planner prompt, tool, step limit or scoring change. Every B and C result is reported with this
note. Decided before any sealed run (`docs/decisions.md` D35-D37).

**A10 (2026-12-16): episodes that end abnormally.** One rule for every arm (`docs/decisions.md`
D38, D39), fixed before any sealed run:
- RoboDojo instability and broken PhysX are infrastructure failures (section 8: rerun from the
  start, at most 3 attempts in all, then a failure labelled other). This covers an episode
  RoboDojo marks unstable, during the episode or at reset, and one its PhysX monitor flags as
  broken or fatal (checked for the same tasks in every arm, A9). RoboDojo's own evaluator leaves
  such layouts out or replaces them with spare layouts; the study reruns the same layout instead,
  because every condition must use the same layouts. Every rerun is logged and the counts are
  reported per condition.
- Planner episodes keep the harness's default time limit, 10,800 s, and no turn limit; every arm
  keeps RoboDojo's step limits. A planner episode that reaches the time limit is a finished
  episode, not an infrastructure failure: the time budget is part of the system being tested.
  Success and score come from RoboDojo's outcome if the harness wrote one. If it wrote none (in
  the GPU smoke test of 2026-12-16 this happened when the limit ended during a robot-model call),
  the episode is a failure with score 0. Such episodes are counted per condition, and the score
  comparisons are repeated without the pairs that contain one, as a sensitivity check.
- The native score (0 to 1 in RoboDojo's outputs) is reported multiplied by 100, the scale of
  section 5.
The planner-arm rule is implemented in `src/planner_study/outcomes.py`.

**A11 (2026-12-16): the choices A8 left open, and the sealed list.** Fixed before any sealed run
(`docs/decisions.md` D40-D42):
- Instruction: every arm keeps RoboDojo's short native instruction at `1c17559`
  (`configs/instructions.yaml`). The longer Detail Description is not used in any arm.
- Sealed candidates: every seed-0 layout id of the task, 0 to count-1, as section 3 says (55 to
  75 per task at assets `7289160`), not only ids 0-49. RoboDojo's own evaluator also uses the ids
  after 49, as spares for unstable layouts. The 80 sealed layouts and each file's SHA-256 are in
  `configs/sealed_layouts.yaml`, written by `scripts/seal_layouts.py` from the Hugging Face file
  list of that revision. The planner arms pass each hash as `--layout-sha256`, which the harness
  checks against the file; the arm A executor checks it before a run. Arm A runs exact
  ids through RoboDojo's resume manifest, with every other id marked abandoned, which keeps each
  layout's own id and seed (`env/seed_manager/seed_manager.py:41-58` at `1c17559`); this is
  checked on the GPU before the first sealed run (day-1 checklist).
- play_tic_tac_toe: kept as the rule chooses. 9 of its 10 sealed ids (6, 7, 10, 18, 19, 20, 21,
  36, 43) use one layout file and differ only in the random seed, which picks every opponent
  move; id 62 uses the task's other file. RoboDojo's own layout set has the same structure. The
  per-task description of this task says so.

**A12 (2026-12-16): robot-model use in arm C.** Arm C stays as section 2 defines it: the planner
may send step instructions to WALL-OSS and may also use the basic motion tools. Nothing is added
to the prompt or removed from the tools to make it call the robot model. In the GPU smoke test
(2026-12-16, a task outside the 8) Claude Opus 5.5 finished a Hybrid episode without calling it.
So the C comparisons measure what access to the robot model changes for the system, not the robot
model's skill under a planner. Reported for every arm C condition, descriptive only: the share of
episodes with no robot-model call, robot-model calls and chunks per episode (section 4), and
memory restarts (A9). No test is run on the subset of episodes that called the model, because
that choice is made by the planner during the episode. The pilot records the same numbers and
they are not used to change arm C. Decided before any sealed run (`docs/decisions.md` D43).

**A13 (2026-12-16): three fork fixes found in review.** An independent review of A8-A12 found
these by reading the code, before any sealed run (`docs/decisions.md` D45, D46):
- Arms B and C run fork commit `d5117260213d374c27bec4d3d2cba20facc52926`, three commits after
  A9's (`patches/uni-robot-agent/0007-*` to `0009-*`):
  1. RoboDojo's PhysX log monitor starts before Isaac Sim, as RoboDojo's eval client does
     (`src/eval_client/main.py:118-128`), so Kit's PhysX warnings pass through it. A9 item 3
     picked the right tasks but started the monitor after Isaac Sim.
  2. A planner episode that reaches the time limit ends through the session's own deadline; the
     supervisor's deadline is 300 s later, as a backstop (D45). Before, the supervisor always
     fired first and the episode ended as cancelled, without RoboDojo's final check.
  3. Every end of a stable planner episode runs RoboDojo's final check, as arm A's evaluator
     does whenever a policy returns (D46). The score code is unchanged; with the check, the
     partial score is computed as in arm A.
- A9's "no tool change" means the planner's tools and what it is told about them; patch 0004
  changes how a one-arm robot-model call is carried out.

**A14 (2026-12-16): how planner runs are started and classified.** From the same review, before
any sealed run (`docs/decisions.md` D47, D48):
- Every planner run uses `--deploy local`, and a machine may add only the harness's location and
  start-up options (D48).
- A run's end is classified in this order (D47): a setup error made by the study stops the whole
  run; a usage-limit pause is logged and rerun without using one of the 3 attempts (section 8;
  its detection is built with the planner executor, after the pilot shows how it appears); a
  simulator, harness, login or network fault is rerun even if the time limit was also reached,
  except a robot or tool call that the deadline itself cut off; otherwise the episode counts,
  with the time limit as part of the system's budget (A10).

**A15 (2026-12-16): one run per layout; run-to-run variation measured and reported.** Before any
sealed run (`docs/decisions.md` D58): each sealed layout still runs once per condition. In the
pilot, arm A runs the 2 check layouts (`configs/check_layouts.yaml`, make_kong 0 and 50, never
sealed) 5 times with the same code and settings; the result per layout and run is reported, with
the share of layouts whose outcome changed between runs, as a stated limit next to the results
(section 10). The analysis treats every episode as one random draw; no test, family or decision
rule changes. These repeats use make_kong, one of the 8 tasks, on its two check layouts (never
sealed), like the day-1 checks; section 8's "tasks outside the 8" applies to the planner pilot
episodes. Each repeat runs into its own run folder.

**A16 (2026-12-17): the Codex runtime moves to openai-codex 0.177.1.** Before any sealed run
(`docs/decisions.md` D62): arms B and C run fork commit
`9212a438aa8c63e10305d41a33d79219fc920873`, one commit after A13's
(`patches/uni-robot-agent/0010-*`). It changes only the `openai-codex` pin (0.147.0 to 0.177.1,
with its CLI 0.177.1) and the SDK version the Codex event source accepts. Reason: with Irvin's
ChatGPT plan login, Codex 0.147.0 refuses GPT-6.3 Astra (P2, A7) as "not supported when using
Codex with a ChatGPT account"; 0.177.1 lists it and ran it with the same login (2026-12-17, on
the GPU VM). P2's model string is `gpt-6.3-astra`. The Claude planners do not use Codex and are
unaffected. No prompt, tool, limit or score changes.

**A17 (2026-12-20): egg-holder layouts that fail the start-up check are replaced.** Before any
sealed run and before any sealed layout was loaded (`docs/decisions.md` D71, D72). RoboDojo can
reject a fill_egg_holder layout as unstable before the episode starts, and the verdict can differ
between arm A (10 scenes loaded) and arms B and C (1 scene). Rule:
1. The start-up check alone (`scripts/start_check.py`: no policy, no planner, no score) runs on the
   10 sealed fill_egg_holder layouts twice: one at a time, and all 10 together as arm A loads them.
2. A layout rejected in either goes into `configs/start_check.yaml` and leaves the sealed set. Its
   place goes to the layout with the next smallest key of section 3's rule.
3. Both checks run again on the whole new set, until neither rejects a layout. No layout in
   `configs/start_check.yaml` comes back. After 5 rounds without a clean one, stop and report.
4. The final set is used in every condition. The replaced ids and all check outputs are reported.

The other 7 tasks keep their layouts: none of their 345 unsealed layouts was rejected either way.
A layout that still fails at the start during the study is handled by A10, as before.

## Change log

- 2026-12-10: first version.
- 2026-12-10: P1 (Claude) runs on uni-robot-agent with a login-only patch
  (`patches/uni-robot-agent/0001-keep-claude-plan-login.patch`). Reason: the shipped runtime
  blanks `CLAUDE_CODE_OAUTH_TOKEN` and accepts only API keys. Prompts, tools, limits and the
  model gateway are unchanged. Decided before any run.
- 2026-12-10: amendments A1, A2 and A3 added.
- 2026-12-10: amendment A4 added. The login patch file named above is now
  `patches/uni-robot-agent/0001-Keep-a-Claude-plan-login-for-the-Claude-Code-runtime.patch`
  (amendment A2); its content is unchanged.
- 2026-12-10: amendments A5 (run settings) and A6 (five planner models) added, before any run.
- 2026-12-11: amendment A7 (P2 is GPT-6.3 Astra) added, before any run.
- 2026-12-15: amendment A8 (RoboDojo 1c17559, XPolicyLab e17e8b0, assets 7289160, fork commit 3)
  added, before any sealed run. A1 is marked as replaced.
- 2026-12-16: amendment A9 (fork commits 4-6) added, before any sealed run.
- 2026-12-16: amendment A10 (episodes that end abnormally) added, before any sealed run.
- 2026-12-16: amendment A11 (instruction, sealed candidates, tic-tac-toe) added and the
  sealed list committed, before any sealed run.
- 2026-12-16: amendment A12 (robot-model use in arm C) added, before any sealed run.
- 2026-12-16: amendment A13 (three fork fixes found in review) added, before any sealed run.
- 2026-12-16: amendment A14 (how planner runs are started and classified) added, before any
  sealed run.
- 2026-12-16: the analysis code (`src/planner_study/analysis.py`) written and tested on
  synthetic data, before any sealed run. It fixes details section 6 leaves open, such as how
  Holm treats a family with a test that cannot run yet (decisions.md D52); the methods are
  unchanged.
- 2026-12-16: amendment A15 (one run per layout; run-to-run variation measured) added, before
  any sealed run.
- 2026-12-17: amendment A16 (Codex runtime on openai-codex 0.177.1, fork commit 10) added,
  before any sealed run.
- 2026-12-19: A15 says which layouts its repeats use against section 8's pilot rule, and that
  each repeat has its own run folder (found in an independent review); no change to what runs.
- 2026-12-20: A14's "setup error" now includes an episode whose planner never answered (0 turns,
  0 tool calls, before the time limit); found in the pilot (decisions.md D67), before any sealed
  run. No change to what a planner runs with.
- 2026-12-20: A14's usage-limit check now works for the Codex planners; found when the pilot's
  C-P2 episode was cut off by the plan limit (decisions.md D68), before any sealed run. The rule
  (pause, then run the episode again) is unchanged.
- 2026-12-20: each row now records the thinking level the planner's requests asked for. The pilot
  ran Claude planners at `medium` and GPT planners at `max`, their harness defaults (decisions.md
  D69). The study's levels are still to be fixed before the first sealed run.
- 2026-12-20: thinking levels fixed in the pilot: Claude planners `medium`, GPT-6.3 Astra `max`,
  GPT-6 Luna `xhigh`, matched by measured thinking tokens (decisions.md D70), before any sealed run.
- 2026-12-20: found that an egg-holder layout can be rejected at the start in one arm only, because
  arm A loads 10 scenes and the planner arms 1 (decisions.md D71). No rule changed yet; to be
  settled before the first sealed run.
- 2026-12-20: amendment A17 (egg-holder layouts that fail the start-up check are replaced by a
  fixed rule) added, before any sealed layout was loaded.
- 2026-12-20: A17 carried out: sealed fill_egg_holder layout 11 replaced by 9; the new set passed
  the start-up check with 1 and with 10 scenes (decisions.md D72).
- 2026-12-23: section 6's sensitivity estimate leaves out an assumption: it only holds if two arms'
  outcomes on the same layout are moderately correlated (about 0.2). With independent outcomes the
  three figures are about 70%, 23%, and 9% (40,000 simulated studies each). No rule changed.
