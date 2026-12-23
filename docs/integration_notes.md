# Integration notes

How the upstream code fits our three arms and the recorder. Read from source on 2026-12-10, no
GPU, nothing run. "Not confirmed" means the code does not settle it and it must be checked on
the GPU machine.

Commits read:

| Repo | Commit | Date |
|---|---|---|
| RoboDojo-Benchmark/RoboDojo | `a2bf7a7e640eea2d9df9e8d8b967c809d079ad13` (main) | 2026-12-04 |
| RoboDojo-Benchmark/RoboDojo | `ee67a1468510da7624a089164402359f2afc72c8` (pinned by uni-robot-agent until A8) | 2026-08-31 |
| RoboDojo-Benchmark/RoboDojo | `1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e` (main, all arms since A8; read 2026-12-15) | 2026-12-13 |
| XPolicyLab/XPolicyLab | `a286899bb8abf79184fcf7648769dfda78c63462` (main) | 2026-12-09 |
| XPolicyLab/XPolicyLab | `6baccd57ff958570d0db1588370289ee36c8bb70` (pinned by uni-robot-agent until A8) | 2026-11-04 |
| XPolicyLab/XPolicyLab | `e17e8b0934d193374a1aa16d90c9f0c64ca46d2e` (RoboDojo `1c17559`'s submodule pin, all arms since A8; read 2026-12-15) | 2026-11-29 |
| Open-RUA/uni-robot-agent | `5e97206af530228bfcb5678a59800fefe3f4a55c` (main) | 2026-12-09 |
| StarrickLiu/wall-x | `b18112d879bbc524363ddce32eb7c5b18448124a` (`starrick/oss-training`) | 2026-11-02 |
| HF dataset RoboDojo-Benchmark/RoboDojo | `7289160159f99f9a65d3dc56921b053e14676326` | 2026-12-01 |
| HF model x-square-robot/wall-oss-1.0-lite-robodojo | `9b20e7051e60d9a9cf9da085a93874ea5f55f9e0` | 2026-10-24 |

Paths below are relative to each repo root. `URA` = uni-robot-agent, `XPL` = XPolicyLab.

## Biggest finding: two RoboDojo versions

**Superseded 2026-12-15 by amendment A8:** every arm now runs RoboDojo `1c17559` and the fork
pins the connector to it ("The fork", commit 3). The text below is kept as the record of the
first decision.

uni-robot-agent runs the simulator itself (it does not use RoboDojo's eval server) and refuses
to start unless RoboDojo is checked out at exactly `ee67a146` with a clean tree
(`URA uni_robot_agent/integrations/robodojo/environment/native_compat.py:3,11`;
`deployment.toml:4`). RoboDojo main is 30 commits later and changes task code and rewards:
56 files under `task/RoboDojo` and `env/reward_manager` differ, including fixes to
`organize_table`'s instruction and to the `make_kong` check, both Long-Horizon tasks
(`git log ee67a146..a2bf7a7`).

So arms B and C run on the August RoboDojo. If arm A ran on RoboDojo main, the arms would differ
in the task code, not only in the system. **Arm A must run on `ee67a146` too.** Its own
XPolicyLab submodule (`432f82b`, 2026-08-07) has no WallX, so the WallX adapter has to come
from a later XPolicyLab. Whether WallX's `deploy.py` runs against the August RoboDojo is not
confirmed. The leaderboard check (49.94 / 32.25%) was probably made on a newer RoboDojo, which is
one more reason it is only a rough check. **Decided 2026-12-10 (analysis plan amendment A1):**
all arms run on RoboDojo `ee67a146`; arm A uses the WallX adapter from XPolicyLab `6baccd57`.

## (a) Can the Claude Code and Codex runtimes run on a plan login?

**Codex: yes, without changes.** `URA agents/codex/agent.py` drives the Codex binary through the
`openai-codex==0.147.0` SDK and passes the full environment (`env = {**os.environ, ...}`, line
199). With no `--provider-url`, no gateway runs and `CODEX_HOME` is not overridden, so Codex uses
the login in `~/.codex/auth.json` from `codex login --device-auth` (lines 194, 215-219;
`session.py:795`). Rules:

- Do not pass `--provider-url`, `UNI_ROBOT_AGENT_PROVIDER_URL` or any `--provider-*` flag (with
  them, `CODEX_HOME` moves to the run folder and an API key is required; `config.py:75-79`).
- Set `--model` to the exact model id and `--reasoning-effort` explicitly (default is `max`,
  `config.py:27-28`; whether `max` is accepted on a plan is not confirmed).
- Cost: without the gateway, no `codex_responses/` trace or `train.jsonl` is written
  (`agent.py:84-86`). Planner turns must be counted from `trajectory.jsonl` instead.
- Your own `~/.codex/config.toml` is also loaded. Keep it empty on the GPU machine so it cannot
  change behaviour (which settings take effect is not confirmed).

**Claude Code: no, not as shipped.** `URA agents/claude_code/agent.py` runs Claude Code through
`claude-agent-sdk==0.2.165` and deliberately blocks a plan login:

- line 90 sets `CLAUDE_CODE_OAUTH_TOKEN` to `""`, which removes the token from
  `claude setup-token`;
- lines 111-114 point `CLAUDE_CONFIG_DIR` at the run folder, hiding any stored login;
- `config.py:38-39` requires `--provider-url` or `ANTHROPIC_BASE_URL`, and a local gateway always
  sits in between (`session.py:795-825`); the only credential path is `UNI_ROBOT_AGENT_API_KEY`
  or `ANTHROPIC_AUTH_TOKEN`, sent as a bearer token (lines 108-110).

**Decision (2026-12-10): change only the login lines, in a public fork** (see "The fork" below;
amendment A2). Commit `a04d81b` on github.com/IrvinSivya/uni-robot-agent passes
`CLAUDE_CODE_OAUTH_TOKEN` through and still blanks it when an API key is given. Run with
`--provider-url https://api.anthropic.com` and no `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or
`UNI_ROBOT_AGENT_API_KEY` set. Why this works on paper:

- The Claude Agent SDK starts the CLI with `{**os.environ, **options.env}`
  (`claude_agent_sdk/_internal/transport/subprocess_cli.py:819-823`, version 0.2.165), so the
  shipped `""` overrides any token; with the patch the token reaches the CLI.
- With the default `passthrough.messages` profile the gateway forwards the request body unchanged
  (`provider/backends/passthrough.py`) and all request headers except hop-by-hop, `host` and
  `accept-encoding` (`provider/gateway.py:177-183`), so the CLI's own login headers reach the API.

Checked: `scripts/check_claude_plan_login.py --offline` (stub SDK, no network) passes on the
patched code and fails on the original. Not yet checked: `--live`, a real one-line request
through the gateway with the plan token. Rejected options: an API key (paid per token) and our
own planner loop (more code, further from the published harness).

**Both planners, Hybrid mode:** the RoboDojo integration turns on a "reviewer" by default
(`integrations/robodojo/__init__.py:29-30`), which needs its own Responses API URL and key
(`tools/hybrid/reviewer.py:44,69`). On plan logins pass `--no-vla-review`. With the reviewer off,
chunks are auto-accepted (`reviewer.py:41-43`). This is a harness option, not a code change, but
it must be the same for both planners and recorded.

## (b) WALL-OSS-1.0-lite as the Hybrid robot model

How Hybrid works: the planner calls the `actor_act` tool with a step instruction; the harness
captures the cameras and state, asks the robot model ("actor") for an action chunk over HTTP
(`uni_robot_agent.actor.v3`, `URA services/actor/contracts.py:8`, routes in `routes.py:21-48`),
and executes it (`tools/hybrid/runner.py:56-158`; at most 6 chunks of up to 40 actions,
`adapters/arm_gripper.py:39`).

Shipped actor backends: `openpi`/`pi05`, `gr00t`, `navila`, `xpolicylab`
(`services/actor/registry.py:30-39`). The `xpolicylab` backend (runtime label `xpolicylab_ws`)
forwards each request to an XPolicyLab WebSocket model server (`backends/xpolicylab/`), one
session at a time (`config.py:64-65`), pinned to XPolicyLab `6baccd57` with source-hash checks on
the client files (`config.py:11`, `client.py:16-33`). WallX exists at `6baccd57`. Since A8 the
fork pins the bridge to `e17e8b0` instead (fork commit 3); its WallX code is the same.

What is missing:

1. **Joint vs end-effector.** The RoboDojo actor profiles are joint-only: 6 joint angles + gripper
   per arm, 14 numbers (`integrations/robodojo/actor_profiles.py:13-34`), and the binding accepts
   only `robodojo_pi05` and `robodojo_x5_joint` (`action_binding.py:14-15`). WallX outputs only
   end-effector poses: `{left,right}_ee_pose` (x, y, z, qw, qx, qy, qz) + gripper, 16 numbers, and
   raises an error for any other action type (`XPL policy/WallX/model.py:39-44,85-90`). The
   generic `ArmGripperBinding` already supports `cartesian_absolute`
   (`adapters/arm_gripper.py:48-80`), and the environment accepts pose commands, so the fix is a
   new `robodojo_x5_ee` profile + binding, not a new controller. Which frame the poses are in
   (robot link vs `x5_grasp_site`, `integrations/robodojo/environment/adapter.py:333`) must match
   the frame WallX was trained in; not confirmed.
2. **WallX keeps memory across chunks.** The released checkpoint uses keyframe memory: each
   request carries `sim_frame`, `task_id`, `kfmem_client_state_v1` and the history, and the reply
   carries memory state back (`wall-x wall_x/serving/robodojo/memory_protocol.py:119-144`;
   `XPL policy/WallX/deploy.py:100-137`). The URA bridge sends none of this and keeps only the
   actions. Without it WallX runs without memory, which may lower its success in arm C for a
   reason unrelated to the planner. This memory is within one episode, so it does not break the
   no-memory-across-episodes rule.
3. **Instruction.** WallX reads `obs["instruction"]` and refuses an empty one
   (`wall-x wall_x/serving/robodojo/policy.py:370-372`). In arm C this will be the planner's step
   instruction, which the model was never trained on (known risk from the brief).

Two more facts found while writing the fix:

4. **The shipped bridge drops the memory state even if the fields were sent.** It uses the
   protocol-level INFER message, which the XPolicyLab server answers with
   `update_obs` + `get_action` (`XPL client_server/ws/model_server.py`, `_handle_infer`);
   WallX's `get_action` returns only the actions (`XPL policy/WallX/model.py`). The memory state
   comes back only from the `infer` model method, reached with a CALL message, which is what
   WallX's own `deploy.py` uses.
5. **WALL-OSS refuses a request whose frame jumped too far.** The server rejects a request whose
   `sim_frame` advanced by more than one replanning period (16) since the previous request, and
   in dense mode it needs every executed head frame since then
   (`wall-x wall_x/serving/robodojo/memory_protocol.py:119-221`). Under a planner, the arm is
   not always driven by the model: the planner can move it with its own tools between
   `actor_act` calls, and uni-robot-agent's default chunk is 25 actions.

## The fork (amendment A2)

github.com/IrvinSivya/uni-robot-agent, branch `planner-study`, commit
`9212a438aa8c63e10305d41a33d79219fc920873`, based on upstream `5e97206`. The exact diffs are in
`patches/uni-robot-agent/`; `scripts/setup_uni_robot_agent.sh` installs the fork and checks that
the patches turn upstream into exactly that commit. Ten commits:

1. `a04d81b` Claude plan login (section a). 2 lines.
2. `7859dfb` End-effector robot-model connector, about 210 lines:
   - `robodojo_x5_ee` actor profile and binding (`integrations/robodojo/actor_profiles.py`,
     `action_binding.py`): 16 numbers per step, the native `{arm}_ee_pose` (position, quaternion
     wxyz) and native gripper value per arm, the same layout as the official dataset and WallX.
     Uni-robot-agent's own state is the registered grasp site; the binding converts with
     uni-robot-agent's existing `native_pose` / `grasp_pose` (`environment/kinematics.py`), and
     the observed gripper is the applied native value (`gripper_applied_command`). Targets run
     through the native pose solver (`PoseCommand(solver="native")` -> `plan_eef_step`, CuRobo
     IK), the same command family RoboDojo uses for EE policies. At most 16 actions per chunk,
     WallX's replanning period.
   - Head-camera history (`environment/adapter.py`, `server.py`, `deployment.py`): one frame per
     control step, last 17 kept, off unless the `robodojo_x5_ee` binding is chosen.
   - Memory forwarding (`services/actor/backends/xpolicylab/kfmem.py`, `backend.py`,
     `config.py`): uses XPolicyLab's own `KFMemClientState` (source hash-checked), sends the
     memory fields through the `infer` CALL, and keeps the returned state. Memory is kept across
     each uninterrupted run of model control and restarted (frame count back to 0) when frames
     are missing, no step ran, or more than 16 steps passed since the previous request, i.e.
     after the planner moved the arm itself. It never crosses episodes. The number of restarts
     per episode should be reported with arm C results.
   - Example service config: `examples/services/xpolicylab_wallx_x5_ee.toml` (one bridge per
     episode, `memory_task_id` = native task name).
3. `9bcc6e5` Run the RoboDojo connector on RoboDojo `1c17559` (amendment A8), about 50 lines:
   - `native_compat.py`: the required RoboDojo commit is `1c17559`; uni-robot-agent still
     refuses any other commit or a dirty tree.
   - `deployment.toml`: RoboDojo `1c17559` and assets `7289160` for the isolated setup (the old
     asset revision `269457a3` no longer exists on Hugging Face).
   - XPolicyLab bridge (`config.py`, `client.py`): pinned to `e17e8b0`; one client hash changes,
     because `ws/protocol/client.py` gained 8 lines that re-raise non-retryable `INVALID_FRAME`
     errors. The other client hashes and the memory client hash are unchanged.
   - Example configs and `docs/services.md`: the same XPolicyLab pin.
   - `environment/server.py`: Isaac starts with RoboDojo's three zero-delay Kit settings and
     `video=True`, as RoboDojo's own eval client does (`src/eval_client/main.py`), and the server
     stops if the settings are not active. IsaacLab always loads its own kit file, which lacks
     these settings. Without them frames would not lag at `1c17559`: RoboDojo's render sync then
     adds one more render pass per capture (`env/camera_manager/capture/render_sync.py:139-141`,
     called on every observation, `src/eval_client/eval_env.py:339`). The change is for parity
     with arm A's launch and for speed.
   - `environment/adapter.py`, reset: RoboDojo's evaluator resets each episode with its layout
     id as the seed (`src/eval_client/main.py:369-376`, `env/seed_manager/seed_manager.py:41-45`),
     and task code re-seeds from it before random choices (`task/RoboDojo/tasks/make_kong.py:78-79`
     picks the discarded tile; `play_tic_tac_toe.py:173-174` picks every opponent move).
     Upstream uni-robot-agent reset with seed 0 for every episode, so the planner arms played a
     different episode from arm A on the same layout. `start()` now reads the id from the file
     name `<task>_<id>.json` and resets with `seed=[id]`. The name number equals the evaluator's
     id because the layout files are numbered 0 to count-1 without gaps (all 8 tasks at
     `7289160`). A file not named that way is refused.
   - `environment/adapter.py`, end: `finish()` creates `output/videos` before RoboDojo's
     `save_video`, which no longer creates the folder at `1c17559`. `save_video` at `1c17559`
     also raises on any encoder close or rename error (`eval_env.py:1148-1171`); `finish()` now
     records that as `video_error` instead of failing, because a failed finish call never
     writes `native_outcome.json` (`integrations/prepared_episode.py:126-135`). `outcome()`
     adds `native_unstable` (RoboDojo marked the episode unstable), `native_physx_broken`
     (RoboDojo's PhysX monitor flagged the room, or a fatal PhysX error) and `layout_id`; the
     score is unchanged. The outcome is written to `native_outcome.json` in the run folder; the
     planner never sees it. Instability found at reset ends the server before any outcome exists;
     its only trace is `environment/server_error.txt` with `UnStableError`, which the study
     executor must classify (decisions.md D38, D47).
   - `SOURCE.md` and a `curobo.py` docstring: the new versions.
4. `06685a7` One-arm robot-model calls (amendment A9, D35), 6 lines in `action_binding.py`. The
   shared arm-gripper adapter (`tools/hybrid/adapters/arm_gripper.py:157-185`) gives an arm
   outside `active_groups` a joint target whenever the arm also accepts joint commands, then
   reads that arm's `position` for the pose layout, so every one-arm `actor_act` call failed with
   `KeyError: 'position'` before any step. The binding now declares its controls pose-only, so the
   idle arm holds its measured grasp-site pose and gripper command through the native pose solver.
   The actor capabilities shown to the planner are computed before the override and do not change.
   Checked on the GPU (2026-12-16): one-arm calls ran 6 and 4 chunks of 16 actions.
5. `f733fd5` Memory-start log (A9, D36), in `kfmem.py`: one stderr line per keyframe memory start,
   `[uni-robot-agent] WALL-OSS keyframe memory start <n> (<context>) at step <step>: <reason>`.
   Reasons: first request; no accepted reply since the last start; no step since the last
   request; more than 16 steps since the last request (the planner moved the arm); head frames
   missing. The restart rule is unchanged. Restarts per episode = starts - 1.
6. `fa7e3b8` PhysX checks as in arm A (A9, D37), in `native_compat.py` and `server.py`: RoboDojo's
   PhysX log monitor is on only for tasks whose config declares an `Articulation` section, and on
   if the config cannot be read, RoboDojo's own rule (`src/eval_client/main.py`,
   `_physx_monitor_needed`). Of the 8 tasks, only `fill_egg_holder`. Upstream turned it on for
   every task. The environment log prints `PhysX monitor enabled=<value> (task=<task>)`.
7. `8492b49` PhysX monitor before Isaac Sim (A13), in `server.py`: the monitor redirects stdout and
   stderr through pipes and must start before `AppLauncher` so Kit inherits them, as in
   RoboDojo's eval client (`src/eval_client/main.py:118-128`). Commit 6 started it after.
8. `5c0dff8` Episode deadline before the supervisor's (A13, D45), in
   `services/deployment/manager.py`: the evaluator gets the deadline when it starts; the
   supervisor waits `FINISH_GRACE_S` (300 s) longer. A time-limited episode then ends through the
   session's wall-time path (final check, outcome, video) instead of a SIGINT.
9. `d511726` Final check on every episode end (A13, D46), in `environment/adapter.py`: every end
   of a stable episode that has not already ended runs the task's final check, as arm A's
   evaluator does (`src/eval_client/eval_env.py:924-934`); unstable or PhysX-broken episodes are
   skipped, as there. Before, only an agent finish or a turn or time limit did.
10. `9212a43` Codex 0.177.1 (A16, D62), in `pyproject.toml` and `agents/codex/events.py`: the
   `openai-codex` pin and the SDK version the Codex event source accepts. With a ChatGPT plan
   login, 0.147.0 cannot use GPT-6.3 Astra. The SDK calls and notification fields the runtime
   uses are the same in both versions.

Not changed: planner prompts, the planner's tools, step limits, score code, the Direct-mode tools. Tests:
`tests/fork/` in this repo (30 tests, no simulator), run in CI against the installed fork; the
memory tests use XPolicyLab's real client-state class against a fake server that enforces the
wall-x request rules.

Differences from arm A that remain, by design or for lack of a better option:

- Arm A runs WallX with `eval_batch: true` and 16 actions per 32-step chunk under RoboDojo's own
  loop and IK; arm C runs one episode at a time, at most 16 actions per chunk, through
  uni-robot-agent's native pose path (CuRobo with its joint-jump guard on by default).
- In arm C the memory restarts whenever the planner takes over; in arm A it never restarts. The
  restarts are counted per episode from the bridge log (commit 5).
- The model gets the planner's step instruction instead of the task instruction.
- Arm A and arm C each use their own WallX server process. Since XPolicyLab `e17e8b0` a model
  server accepts one evaluation id per process and one live connection at a time.

## (c) Where to hook the per-step recorder, and the target format

Target format, read from the official dataset (folder `data/RoboDojo_ee_lerobot_v30_video`,
`meta/info.json`): LeRobot `v3.0`, 3,500 episodes, 35 tasks, 25 fps; `observation.state` and
`action` are float32[16] in the order `l_x l_y l_z l_w l_wx l_wy l_wz l_g r_x ... r_g`
(position, quaternion w-first, gripper; left then right); three AV1 videos
`observation.images.{cam_high,cam_left_wrist,cam_right_wrist}`, 480x640; data in
`data/chunk-000/file-NNN.parquet`, per-episode metadata and stats in `meta/episodes/`, task strings
(the full instruction) in `meta/tasks.parquet`. Our schema copies this exactly
(`src/planner_study/recorder/schema.py`); a test compares it with the official `info.json`.

Simulator side: RoboDojo's observation dict has `state.{left,right}_ee_pose` as
`[x, y, z, qw, qx, qy, qz]` relative to the env origin and `{left,right}_ee_joint_state` as the
gripper in 0-1 (`RoboDojo env/observation_manager/obs_manager.py:188-214`,
`env/robot_manager/robot_manager.py:131-166`), and the cameras are called `cam_head`,
`cam_left_wrist`, `cam_right_wrist`; `cam_head` is renamed `cam_high` in the dataset
(`XPL scripts/transform_lerobot_v30_format.py:38-48`). The control rate is 25 Hz
(`env_cfg/arx_x5.yml:10`), the same as the dataset.

Action column: wall-x builds the end-effector action at frame k as the pose at frame k+1
(`wall-x wall_x/data/backends/lerobot/robodojo/poses.py:28-31`). The converter does the same by
default and can also store the commanded action. Whether the official export did this is not
confirmed; check by comparing `action[k]` with `observation.state[k+1]` in one official episode.

Hook points:

- **Arm A (RoboDojo evaluator + WallX):** the policy's `deploy.py` loop sees the observation
  (including `instruction`) and the action dict it sends to `take_action`
  (`XPL policy/WallX/deploy.py`). Success and score come from `EvalEnv.run_eval`
  (`RoboDojo src/eval_client/eval_env.py:952-980`). A wrapper around `eval_one_episode` avoids
  editing the policy.
- **Arms B and C (uni-robot-agent):** every 25 Hz primitive, in both modes, passes through
  `EnvironmentService._run` (`URA services/environment/service.py:307-355`), which already archives
  state before and after, the command and a snapshot. Per-tick commanded joints/gripper are in
  `Adapter._step` (`integrations/robodojo/environment/adapter.py:267-280`), observations in
  `Adapter.read_state` / `capture` (lines 198-231, 374-405), success in `Adapter.outcome()`
  (lines 407-419). Step instructions are in `actor_sessions/<id>/NN.json`
  (`artifacts/actor.py:16`).
- In arm B the commanded action is joint angles from the IK of a `move` tool call, not an
  end-effector pose; the recorder should store the measured pose (the next-state action rule
  above handles this).

What exists today: RoboDojo saves per-camera mp4s and a `_result.json` with layout id, success and
score per episode (`eval_env.py:987,1158`), but no per-step state, action or instruction. URA writes
`trajectory.jsonl` events, actor request files and environment artifacts, not in training format.

## (d) How layouts and seeds are chosen

RoboDojo: `SeedManager.init_eval` lists `Assets/Eval_Layout/RoboDojo/<config>/<seed>/<task>_<N>.json`,
sorts by N and numbers them 0, 1, 2, ... (`RoboDojo env/seed_manager/seed_manager.py:25-60`).
`--seed` picks the layout set; summaries expect seeds 0, 1, 2 (`scripts/internal/summarize_result.py`).
Episodes per task: `eval_nums: 50` (`task/RoboDojo/config/_task.yml:8`); the Long-Horizon tasks
do not override it. There is no flag to run a chosen list of layouts; `init_eval` accepts
completed/abandoned ids for resuming, and `XPL scripts/run_robodojo_layout_range.sh` uses that to
run a range by marking the rest abandoned. `EVAL_NUM` / `--eval-num` caps the count
(`src/eval_client/main.py:347-351`).

uni-robot-agent: one episode per process; `--layout <path to layout json>` (optionally
`--layout-sha256`) picks the layout, default `<task>_0.json` in seed 0; any seed other than 0 is
refused (`URA integrations/robodojo/deployment.py:14-15,113-127`). Here "seed" is the layout set.
Since fork commit 3, the random seed of the episode is the layout id from the file name, as in
arm A (see "The fork"); the planner-visible metadata still says `"seed": 0`, the layout set
(`environment/server.py:89`).

Enforcing the sealed set: our runner passes each layout file explicitly (URA) or the explicit
id list (RoboDojo), computed by `src/planner_study/layouts.py`, and records the layout file's
SHA-256. The phase 2 collector, not written yet, must refuse any
sealed layout (`is_sealed`). The sealed list and each file's SHA-256 are in
`configs/sealed_layouts.yaml` (A11, D41); the file counts per task were read from the Hugging
Face API for assets `7289160`. Whether demo (training) scenes overlap eval layouts is not
confirmed.

Long-Horizon tasks (`RoboDojo scripts/internal/task_inventory.py:58-67`) and step limits
(`self.step_lim` in each task file): `fill_pen_holder` 1100, `classify_objects` 1100,
`put_bottles_into_dustbin` 700, `play_tic_tac_toe` 1100, `fill_egg_holder` 700,
`organize_table` 1000, `make_kong` 600, `play_stacking_toy` 1200.

Scoring: an episode succeeds when reward > 1 - 1e-3; its score is 1.0 on success, otherwise the
task's partial score / 100; the run score is 100 x the mean (`eval_env.py:952-980`,
`env/reward_manager/reward_manager.py:143-175`).

## (e) Several episodes at once on one GPU

- **Arm A:** yes. RoboDojo batches environments in one process (`num_envs: 10`,
  `env_cfg/sim/sim_config.yml:5`) when the policy sets `eval_batch: true`, which WallX does
  (`XPL policy/WallX/deploy.yml`). WallX uses about 19 GB with 10 environments batched (WallX
  README). Simulator memory for 10 environments is not confirmed.
- **Arms B and C:** one episode per process and per environment server; the native env is forced
  to `num_envs=1` (`URA .../native_compat.py:43,64`). Parallel runs mean several processes with
  different `--env-port`, `--env-gpu` and `--output-dir`; documented but not tested
  (`docs/getting-started.md:376`). In arm C each episode also needs its own XPolicyLab server
  (one connection, one evaluation id each: `XPL client_server/ws/model_server.py:216-225,304-313`),
  so two parallel arm C episodes means two WallX copies (about 2 x 19 GB, does not fit 48 GB with
  two simulators). In practice: arm A batched; arms B and C one at a time, or two at a time for
  arm B. The plan limits will bound B and C anyway. Measure in the pilot.

## Other facts

- uni-robot-agent appends per-task hint text to the planner prompt by default
  (`--include-extra-task-requirements`; `resources/prompts/robodojo/instruction_supplements.json`,
  revision 2026-10-28.1, one hint for 7 of the 8 Long-Horizon tasks, none for `make_kong`).
  This conflicts with the no-task-specific-prompts rule and arm A gets no such hints.
  Decided: off for every planner condition with `--no-include-extra-task-requirements`
  (analysis plan A4, decisions D17).

- The official planner-alone baseline (`XPL policy/GPT_6_Astra_Direct_EEF`) calls an
  OpenAI-compatible API with keys from `ARK_API_KEY`, default endpoint an internal company URL
  (`inspect/policy.py:143-276`), and appends task-specific recipes from `inspect/recipes/<task>.md`
  (off with `L4_INSPECT_USE_RECIPE=0`). It cannot use a plan login and its recipes are
  task-specific prompts, so it is a reference number only, not one of our arms.
- WallX checkpoint: about 24 GB in float32 on disk, cast to bfloat16 at load. Its serving code is
  pinned to wall-x branch `starrick/robodojo-serving` at `39fa65b9`, an ancestor of the
  training branch head (`XPL policy/WallX/README.md:31-32`).
- uni-robot-agent's simulator runtime pins Python 3.11, `isaacsim==5.1.0`, `torch==2.7.0`,
  `numpy==1.26.0` (`URA integrations/robodojo/deployment.toml`). WallX needs `torch==2.10.0` and
  `transformers==5.2.0`, so it must run in its own environment (it already does, as a server).
- No memory across episodes by default in URA. `--skill-writing` is off; packaged skills are
  read-only and are removed with `--tool-profile clean` (`tools/skills.py:20-26`). Whether the
  packaged skills count as task-specific prompts must be checked by reading them before the pilot.

## Open items to check on the GPU machine

The full list with pass/fail criteria is in `docs/day1_checklist.md`.
