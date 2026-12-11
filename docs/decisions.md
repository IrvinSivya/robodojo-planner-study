# Decisions

Every design decision of the study, in one place. Each entry gives the date, what was decided,
the options considered, the reason, where it is implemented, and its status.

**Rule:** a new decision, or a change to one, gets an entry here in the same commit that
implements it. Entries are not rewritten after the fact: a later change gets a new entry that
names the one it replaces. Decisions about the analysis also go in `docs/analysis_plan.md` as a
dated amendment.

Status values:

- **decided**: fixed, nothing left to check.
- **decided, unverified on GPU**: fixed, but it has not run on the simulator yet. The checks are
  in `docs/day1_checklist.md`.
- **decided, settled in the pilot**: the rule is fixed, the value is chosen in the pilot on tasks
  outside the 8 and then frozen.

"Brief" means the project brief, version 3 (2026-12-10), which is not in the repo. Its sources are
cited in the analysis plan and README where they matter.
"Reason not recorded" means no written reason was found; those are listed under open questions.
"Author's choice" marks a detail chosen while writing the analysis plan, with the reason as the
author gave it, not taken from a source.

## Scope and design

### D1. Question and three arms (2026-12-10, decided)
- **Decision:** compare three setups on the same tasks and layouts: A robot model alone, B planner
  alone, C planner calling the robot model.
- **Reason:** model-alone and planner-alone results exist separately, but not all three arms in
  one public harness with a current open robot model, several planners, no memory and no tuning on
  the test tasks (brief, section 3). The one rule-following planner + model leaderboard entry
  lowered the average but raised the Long-Horizon score, so the answer is not obvious.
- **Implemented:** `docs/analysis_plan.md` sections 1-2 (`587f1b2`); `configs/study.yaml`.

### D2. Five conditions, 400 episodes (2026-12-10, decided)
- **Decision:** conditions A, B-P1, B-P2, C-P1, C-P2; 80 episodes each, 400 in all. A third
  planner would add two conditions (560 episodes).
- **Options:** 2 or 3 planners.
- **Reason:** start with two planners because plan usage limits make planner runs slow (brief,
  section 7). The third is optional (D6).
- **Implemented:** analysis plan section 2; `configs/study.yaml`.

### D3. Tasks: the 8 Long-Horizon tasks (2026-12-10, decided)
- **Decision:** `fill_pen_holder`, `classify_objects`, `put_bottles_into_dustbin`,
  `play_tic_tac_toe`, `fill_egg_holder`, `organize_table`, `make_kong`, `play_stacking_toy`.
- **Reason:** the question is about long tasks (brief, section 1). The only rule-following
  planner + model entry lowered its average but raised its Long-Horizon score (section 3).
- **Implemented:** `configs/study.yaml`; names checked against RoboDojo
  `scripts/internal/task_inventory.py` (integration notes, section d).

### D4. 10 sealed layouts per task, chosen by a hash (2026-12-10, decided)
- **Decision:** layout set of evaluation seed 0; each candidate layout id gets the key
  `SHA-256("robodojo-planner-study-2026-12-10:<task>:<layout_id>")`; the 10 smallest keys are
  sealed. Same layouts in every condition. Sealed layouts are never used for training, prompt
  design, pilot runs or debugging.
- **Options:** random draw with a seeded generator; first 10 ids; hash rule.
- **Reason:** the rule does not depend on any result, and a hash gives the same list with any
  library or version, unlike a random generator. Seed 0 only because uni-robot-agent refuses
  other seeds (`deployment.py:14-15`). Why 10 per task: 8 tasks x 10 gives 80 paired episodes per
  condition, 400 in all for two planners, which was the most that fits the plan-login usage limits
  and the GPU budget (design discussion, 2026-12-10). The number was not chosen from a power
  calculation. The sensitivity estimate in analysis plan section 6 was computed afterwards and
  shows only large effects are likely to be detected.
- **Limit:** 10 episodes per task is a small sample. Conclusions are drawn on the pooled 80
  episodes per condition; per-task numbers are descriptive only.
- **Implemented:** analysis plan section 3; `src/planner_study/layouts.py` (`5c55499`);
  `configs/sealed_layouts.yaml` is written once the Assets folder is read (day 1).
- **Status:** decided; the layout count per task is unverified on GPU.

### D5. Agent Track rules followed (2026-12-10, decided)
- **Decision:** no memory across episodes, no task-specific prompts, harness defaults for
  prompts, tools, step and time limits (changes: D9, D14, D17), no tuning on the 8 test tasks, one
  seed for agent runs. All results are labelled local, not official.
- **Reason:** the question is asked under RoboDojo's current Agent Track rules (brief, section 4).
- **Implemented:** analysis plan section 2; D17 enforces "no task-specific prompts" in code.

## Models and harness

### D6. Planners: one fixed model per provider (2026-12-10, decided; model strings settled in the pilot)
- **Decision:** P1 Claude Sonnet 5.5 (Claude Code / Agent SDK); P2 GPT-6.2 Sol (Codex). Fallback
  for P2: GPT-6 Luna, only if P2 cannot finish the pilot; the condition is then renamed and the
  switch reported. Optional third: a GLM model through the Z.ai plan, not tested with
  uni-robot-agent.
- **Options:** top-tier models; several models per provider with per-subtask routing; low-cost
  planners.
- **Reason:** low-cost planners are dropped because they score near zero alone on the
  leaderboard (brief, section 2). Each chosen model is a strong current model from its provider
  that can finish the episode count inside subscription usage limits; top-tier models would hit
  the limits after a few episodes (estimate for GPT-6.2 Sol: about 8 to 10 episodes per 5 hours,
  unverified). One fixed model per provider, rather than routing subtasks to different models,
  so that each condition is one clearly named planner (design discussion, 2026-12-10).
- **Implemented:** analysis plan section 2; `configs/study.yaml` (`planners`, model strings
  `null` until the pilot).

### D7. Plan logins, not API keys (2026-12-10, decided, unverified on GPU)
- **Decision:** both planners run on subscription plan logins (`claude setup-token`,
  `codex login --device-auth`). Tokens are secrets and never enter the repo.
- **Options:** API keys; plan logins.
- **Reason:** at API prices a strong planner can cost several dollars per episode (the
  uni-robot-agent paper reports $1.09 to $21.29). The cost of plan logins is waiting when a usage
  limit is hit. Plan terms do not mention benchmark runs, so long unattended runs are a grey area;
  this is stated as a limit.
- **Implemented:** D9 (Claude); Codex needs no change. Checks: `scripts/check_claude_plan_login.py`,
  day-1 checklist section 1.

### D8. Harness: uni-robot-agent (2026-12-10, decided)
- **Decision:** arms B and C run on uni-robot-agent (Direct mode for B, Hybrid mode for C). RPent
  is a reference only. A small planner loop on the official evaluator is the fallback.
- **Options:** uni-robot-agent; RPent; own loop on the official evaluator, starting from the
  official baseline.
- **Reason:** uni-robot-agent is public (MIT) and has both modes the study needs (brief, section 4).
  Fallback triggers from the brief, section 7: uni-robot-agent cannot use a plan login, or
  connecting WALL-OSS takes more than two days. The official planner-alone baseline cannot use a
  plan login and adds task-specific recipes, so it is a reference number only (integration notes,
  "Other facts").
- **Why not RPent** (design discussion, 2026-12-10; sources in the brief's source list): on
  RoboDojo it supports only VPP2 and Awomo-0.5 as robot models; its memory cannot be turned off
  in tools mode, which conflicts with the no-memory-across-episodes rule (D5); the Awomo weights
  are licensed to authorised evaluators only (D10); its headline number is self-reported, with
  one seed and memory on; and the download is about 252 GB.
- **Implemented:** `THIRD_PARTY.md`; `scripts/setup_uni_robot_agent.sh`.

### D9. Claude login: change only the login lines (2026-12-10, decided, unverified on GPU)
- **Decision:** pass `CLAUDE_CODE_OAUTH_TOKEN` through to Claude Code instead of blanking it
  (2 lines); still blank it when an API key is given.
- **Options:** change the login lines; use an API key for Claude; write an own loop.
- **Reason:** the shipped runtime blanks the token and accepts only API keys. Changing these lines
  keeps prompts, tools, limits and the model gateway unchanged and keeps D7.
- **Implemented:** fork commit `a04d81b`; `patches/uni-robot-agent/0001-*`; plan change log
  (`5751a01`, `521c2d4`); offline check passes, live check pending.

### D10. Robot model: WALL-OSS-1.0-lite; Era0 as a possible second (2026-12-10, decided)
- **Decision:** WALL-OSS-1.0-lite (RoboDojo weights, Hugging Face revision `9b20e70`) in arms A
  and C. Era0 is tested later only if WALL-OSS ignores short step instructions.
- **Options:** Awomo-0.5 (used by RPent); WALL-OSS-1.0-lite; Era0.
- **Reason:** WALL-OSS-1.0-lite has Apache-2.0 weights, Long-Horizon score 49.94 on the
  leaderboard and needs about 19 GB of GPU memory. Awomo's weights are licensed only for
  authorised RoboDojo evaluators, which does not suit a public repo. Era0 scores slightly higher
  but has a non-commercial licence, which the brief lists as its caveat (sections 2 and 5).
- **Implemented:** `configs/study.yaml` (`robot_model`); `THIRD_PARTY.md`.

### D11. Hybrid reviewer off (2026-12-10, decided)
- **Decision:** run every planner condition with `--no-vla-review`.
- **Reason:** uni-robot-agent's Hybrid reviewer is on by default in Hybrid mode and needs an API
  key; the study uses plan logins only (D7).
- **Implemented:** `configs/study.yaml` (`planner_run.vla_review: false`);
  `src/planner_study/ura.py`; `tests/test_ura.py`.

### D12. One RoboDojo version for all arms, amendment A1 (2026-12-10, decided, unverified on GPU)
- **Decision:** all arms run on RoboDojo `ee67a146` (2026-08-31); arm A uses the WallX adapter
  from XPolicyLab `6baccd57`.
- **Options:** arm A on RoboDojo main, arms B and C on `ee67a146`; all on `ee67a146`.
- **Reason:** uni-robot-agent only runs on `ee67a146`, and RoboDojo main changes task code and
  rewards, including two Long-Horizon tasks. Otherwise arms would differ in task code, not only
  in the system.
- **Implemented:** analysis plan A1 (`7da1645`); `configs/study.yaml` (`upstream`);
  `THIRD_PARTY.md`. Day-1 check: WallX runs on the old RoboDojo.

### D13. Forked harness, amendment A2 (2026-12-10, decided)
- **Decision:** arms B and C run on the public fork github.com/IrvinSivya/uni-robot-agent,
  branch `planner-study`, commit `7859dfb`, based on upstream `5e97206`, with exactly two commits:
  the Claude login (D9) and the WALL-OSS connector (D14). The exact diffs are in `patches/`.
- **Options:** patch files applied at setup; a public fork.
- **Reason:** both changes are needed, and harness changes must be published and reported
  (integration notes, section b). The patch files show the exact diff, and the setup script
  checks that they reproduce the fork. A fork rather than patch files alone because the
  connector is a few hundred lines: a fork with normal commit history is easier to read and
  review than a large patch. The patch files are kept as the exact, checkable record of the
  difference from upstream (design discussion, 2026-12-10).
- **Implemented:** analysis plan A2; `THIRD_PARTY.md`; `scripts/setup_uni_robot_agent.sh`;
  `tests/test_patches.py` checks that the patches stay out of prompts, tools and scoring
  (`1c488d5`).

### D14. WALL-OSS connector design (2026-12-10, decided, unverified on GPU)
- **Decision:** a `robodojo_x5_ee` binding that sends and receives RoboDojo's native end-effector
  poses and gripper value (16 numbers), converts them to uni-robot-agent's grasp site, and runs
  them through the native pose solver; at most 16 actions per chunk; the environment keeps the
  last 17 head-camera frames; the bridge forwards WALL-OSS's within-episode keyframe memory.
- **Options:** joint-space binding (WALL-OSS outputs only poses, so not possible); no memory
  (lower arm C success for a reason unrelated to the planner); memory with restarts.
- **Reason:** WALL-OSS is end-effector only and its released checkpoint uses keyframe memory.
  The model server refuses a request whose frame jumped more than 16 steps and needs every head
  frame since the last request, so the memory restarts when the planner has moved the arm itself
  or frames are missing. Memory never crosses episodes (D5).
- **Implemented:** fork commit `7859dfb`; `patches/uni-robot-agent/0002-*`; `tests/fork/`;
  integration notes, "The fork".

### D15. Report memory restarts with arm C (2026-12-10, decided)
- **Decision:** the number of WALL-OSS memory restarts per episode is reported with arm C results.
- **Reason:** in arm C the memory restarts whenever the planner takes over, while in arm A it
  never does. This is a difference between arms that readers need to see.
- **Implemented:** integration notes, "The fork"; the memory session counts restarts
  (`MemorySession.restarts`). The count still has to be written to each episode row.

### D16. Parallel episodes (2026-12-10, decided, unverified on GPU)
- **Decision:** arm A runs batched (RoboDojo `num_envs: 10`, as WallX's adapter sets); arms B and
  C run one episode at a time (two at a time for arm B if memory allows).
- **Reason:** uni-robot-agent forces one environment per process, and each arm C episode needs
  its own WallX server (about 19 GB), so two arm C episodes do not fit on 48 GB with two
  simulators (integration notes, section e).
- **Implemented:** integration notes, section e. Measured in the pilot.

### D17. Per-task hints off, amendment A4 (2026-12-10, decided)
- **Decision:** every planner condition runs with `--no-include-extra-task-requirements`.
- **Options:** keep uni-robot-agent's default (hints on); turn them off.
- **Reason:** the default adds a per-task hint to the planner prompt (7 of the 8 tasks have one).
  That is a task-specific prompt (D5), and arm A gets no such text. An existing option turns it
  off, so no code change is needed.
- **Implemented:** analysis plan A4; `configs/study.yaml` (`planner_run`);
  `src/planner_study/ura.py` refuses to build a planner command without it; `tests/test_ura.py`.

## Running and analysis

### D18. Metrics, tests and corrections (2026-12-10, decided)
- **Decision:** primary metric success rate, secondary RoboDojo score. Paired comparisons on the
  same layouts: exact McNemar for success, paired bootstrap within task (10,000 resamples) for
  intervals, sign-flip permutation test for score, Holm-Bonferroni within each family. Seed
  20261210 for all random steps. Per-task results are descriptive only.
- **Reason:** the analysis is fixed before any run (brief, section 4), following published
  practice for policy evaluation (arXiv 2409.09491, 2503.10966).
- **Implemented:** analysis plan sections 5-6 (`587f1b2`).

### D19. Failure labels with blinding (2026-12-10, decided)
- **Decision:** each failed episode is labelled planner, robot model or other, from a blinded
  video and step list in random order; 20% are labelled again at least 7 days later and Cohen's
  kappa is reported.
- **Reason:** the brief asks for a failure label per failed episode (section 4). Blinding and the
  relabel are the author's choice: the label decides whether the planner or the robot model is
  blamed, which is the comparison the study is about, so the labeller should not know which
  planner or condition produced the episode. With one labeller there is no second opinion, so a
  delayed relabel of a random 20% measures how consistent the labels are while keeping the extra
  work small. Writing style can still give the planner away (plan section 7).
- **Implemented:** analysis plan section 7.

### D20. Arm A sanity check against the leaderboard (2026-12-10, decided, unverified on GPU)
- **Decision:** after arm A's 80 episodes, if the leaderboard's 32.25% success lies outside the
  95% Wilson interval of ours, stop and find the cause before arms B and C.
- **Reason:** catches a broken arm A setup early. It is a rough check only, because the
  leaderboard probably covers three layout sets and a newer RoboDojo (D12).
- **Implemented:** analysis plan section 8; day-1 checklist section 2.

### D21. Infrastructure retries: at most 3 attempts (2026-12-10, decided)
- **Decision:** a simulator, harness, login or network fault reruns the episode from the start,
  up to 3 attempts in all; after the third it counts as a failure labelled other. Every attempt is
  logged. Usage-limit pauses are not failures. No early stopping. If a planner model is retired
  or changed during a run, that condition stops and is reported as partial.
- **Reason:** an infrastructure fault is not a failure of the system being tested (runner
  docstring). The cap of 3 is the author's choice: two retries cover short faults such as a
  network drop or an expired login, while a fault that keeps coming back may be caused by the
  system itself (for example a planner action that crashes the harness), so it should count
  against it rather than be retried without end. The cap also bounds GPU time.
- **Implemented:** analysis plan section 8; `src/planner_study/runner.py` (`MAX_ATTEMPTS = 3`,
  `0c03c89`); `tests/test_runner.py`.

## Phase 2: data flywheel

### D22. Recorder in the official demo format (2026-12-10, decided, unverified on GPU)
- **Decision:** record every step in the official dataset's LeRobot v3.0 end-effector layout
  (16 numbers, three cameras, 25 fps); the action at frame k is the pose at frame k+1, as wall-x
  builds it.
- **Reason:** the planner data must be usable by the same training code as the official demos
  (brief, section 9). Whether the official export used the same action rule is unverified.
- **Implemented:** `src/planner_study/recorder/` (`dde0076`); a test compares the schema with the
  official `info.json`. The hook into the harness is not written yet.

### D23. Success-only data with an idle-frame filter (2026-12-10, decided)
- **Decision:** keep only episodes RoboDojo marks successful; cut runs of more than 10 idle
  frames (under 1 mm, 0.01 rad and 0.01 gripper change) to their first frame. Thresholds are not
  tuned on collected data.
- **Reason:** earlier work found raw planner episodes useless for training until cleaned
  (Agentic-Teacher, arXiv 2611.17394; brief, section 9).
- **Implemented:** analysis plan section 9; `src/planner_study/recorder/filters.py`.

### D24. Flywheel mix with a matched-steps control, amendment A3 (2026-12-10, decided)
- **Decision:** run 1 trains on official demos plus filtered planner successes; run 2 (control)
  on official demos only; same hyperparameters and the same number of extra steps N; optional
  run 3 with unfiltered episodes. Replaces the brief's "planner successes alone".
- **Reason:** measures what the planner data adds on top of the demos the model already learned
  from, and avoids comparing against a model that may forget its demos.
- **Implemented:** analysis plan section 9 and A3 (`7da1645`); `configs/study.yaml`
  (`flywheel_runs`).

### D25. Phase 2 results are labelled local only (2026-12-10, decided)
- **Decision:** every phase 2 result is labelled "local study only".
- **Reason:** RoboDojo's rules forbid training on RoboDojo rollouts for official entries.
- **Implemented:** analysis plan section 9.

## Repository

### D26. Public repo, Apache-2.0 (2026-12-10, decided)
- **Decision:** a public repository under the Apache-2.0 licence, with pinned upstream versions
  and raw per-episode results committed; layout follows vla-evaluation-harness.
- **Reason:** Apache-2.0 matches the main upstream code (XPolicyLab, wall-x) and the WALL-OSS
  weights, and has an explicit patent grant.
- **Implemented:** `LICENSE`, `CITATION.cff`, README (`8740896`).

## Open questions

Every entry above has a recorded reason (2026-12-10). Still to decide:

1. Exact planner model strings and reasoning effort (pilot, D6).
2. Whether to add the third planner (pilot, D2).
3. Whether uni-robot-agent's packaged skills count as task-specific prompts; if so, run with
   `--tool-profile clean` (read them before the pilot).
4. SAM3 perception in arms B and C: uni-robot-agent needs either a SAM3 server or `--no-sam3`.
5. Phase 2 training dry run: confirm fine-tuning starts from the released checkpoint and fix N.
