# Day 1 on the GPU machine

What must be checked before the pilot. Run so far: the first arm A checks (section 2), the planner-arm
smoke test and the one-arm check (2026-12-16, decisions.md D34). The rest is open. Each item says how to
check it and what counts as a pass. Raw outputs go in a run directory outside the repo (D51; the
smoke-test outputs in `results/` predate that rule and stay out of git, D44); findings go in
`docs/decisions.md`.
Sealed layouts are never used for any of these checks.

## Running the checks

`scripts/day1_checks.py` runs every row it can check, one by one, and writes one short report.
On the GPU machine, in this repo, from a plain terminal (not from inside Claude Code, D50), inside
`tmux` so a dropped SSH connection does not stop it. `conda` must be on PATH: RoboDojo's
launcher and XPolicyLab's server script call it (D55); in a new shell, run
`eval "$(<conda>/bin/conda shell.bash hook)"` first. `OMNI_KIT_ACCEPT_EULA=YES` must be
exported, once a person has accepted the NVIDIA Omniverse licence (Irvin did, 2026-12-15): Isaac
Sim otherwise stops at its licence question (D56). Close other Claude Code or Codex sessions on
the machine first: the leftovers checks count their processes as left over (the checks' own
shell and the tmux server are not counted). Start `tmux` first and type the command inside it: a
tmux client started with the command on its own command line would count as a leftover.

1. Logins first (Irvin types these): `claude setup-token`, then
   `export CLAUDE_CODE_OAUTH_TOKEN=<token>` in the same shell; `codex login --device-auth`.
2. See the checks and their rough GPU minutes:
   `uv run --frozen python scripts/day1_checks.py --list`
3. See the commands, without running anything:
   `uv run --frozen python scripts/day1_checks.py --machine configs/machine.local.yaml --run-dir /data/runs/day1-YYYY-MM-DD --dry-run`
   It shows the commands the script runs and the harness command of each single planner episode.
   It does not show what `run_study.py` and the executors start themselves (RoboDojo's launcher,
   the WallX server, the bridge), nor the Python that hashes the installed fork files.
4. Run them: the same command without `--dry-run`. Ctrl-C, SIGTERM or SIGHUP stops the checks
   once and lets the running check stop its processes; further signals are ignored meanwhile.
5. Read `/data/runs/day1-YYYY-MM-DD/day1_report.md` (and `.json`), rewritten after every check.

The id in the first column of each table below names the row's check. `--only <ids>` and
`--skip <ids>` choose checks; a rerun into the same run directory keeps the earlier results and
replaces the rerun ones. Each check ends as:

- pass;
- fail, with the reason in plain words;
- manual: a person must do the printed step. Never counted as pass. A check whose automated
  parts all passed and that only has a manual step left is "partly manual" (for example
  `arm-a-executor`, whose seed lines a person reads); it satisfies the checks that need it, and
  the report marks it so. A manual check with no automated part satisfies nothing;
- skipped: a check it needs is not satisfied, or the planner model is still null in
  `configs/study.yaml`.

A need is met only by a result from the current study commit and machine file. When a check runs
again or fails, the earlier results of every check that depends on it are marked stale and no
longer count. The run stops when a check fails that a later check needs, or when a leftovers
check fails; the checks after it keep their earlier results, marked as not run this time. If
`executors/episodes.jsonl` already holds the arm A or the B-P3/C-P3 rows, `arm-a-executor` or
`planner-executor` is not rerun and keeps its earlier result. Two checks are not rows:
`shell-variables` (no variable the executors refuse is set) and `wallx-setup` (the executors' own
setup check, D49). After each check that starts processes, `<id>.leftovers` checks `ps` (simulator,
WallX, harness, Claude and Codex processes), `nvidia-smi` and the environment, bridge and WallX
server ports. The run directory must be outside this repo: check runs never write into `results/`
(D51).

## 0. Machine

| Id | Check | How | Pass |
|---|---|---|---|
| `machine-driver` | Vulkan and driver | `nvidia-smi`; `vulkaninfo --summary` | Driver 570 or 580 series, a GPU device listed by Vulkan |
| `machine-disk` | Disk | `df -h` | On the installed machine: at least 20 GB free on the run directory's disk and 10 GB on RoboDojo's and the assets' disks, for what the checks write (D54) |

## 1. Logins (Irvin types these)

| Id | Check | How | Pass |
|---|---|---|---|
| `login-claude` | Claude plan token through the proxy | `claude setup-token`, then `scripts/check_claude_plan_login.py --live` (also works on a laptop) | Prints `live check: PASS` |
| `login-codex` | Codex plan login | `codex login --device-auth`, then one Direct-mode episode on a task outside the 8 with `--agent codex`, no `--provider-url` | Episode runs; planner turns appear in `trajectory.jsonl` |
| `model-names` | Model names | For each of the five planners (Opus 5.5, Sonnet 5.5, Haiku 5.5, GPT-6.3 Astra, GPT-6 Luna), the exact model string each plan login accepts | Set in `configs/study.yaml` `planners` before the first sealed episode |
| `run-settings` | Run settings | One planner episode on a task outside the 8: check the resolved config shows no depth, no SAM3, skill writing off, hints off | All four as in `planner_run` |

## 2. Simulator version (amendments A1, A8)

The first arm A checks ran on 2026-12-15 on the old version (RoboDojo `ee67a146` + XPolicyLab
`6baccd57` WallX). They are setup checks from before A8, kept out of git and out of the analysis.
Since A8 every arm runs RoboDojo `1c17559`, so the checks below are repeated on it.

| Id | Check | How | Pass |
|---|---|---|---|
| `robodojo-checkout` | RoboDojo at `1c17559`, clean tree | In arm A's checkout: `git fetch origin`, `git checkout --detach 1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e`, `git submodule update --init --recursive` (no `--remote`), then `git submodule status --recursive` and `git status --porcelain` | XPolicyLab `e17e8b0`, IsaacLab `afca7b09`, cuRobo `d17b54ce`, none with a `+`, `-` or `U` prefix; status empty; uni-robot-agent's own check passes at start |
| `assets` | Assets at `7289160` | `readlink -f Assets`; `git -C .cache/robodojo_assets_repo rev-parse HEAD HEAD:Assets`; `cat Assets/ASSET_VERSION.json`; `grep -c egg_placement_bbox Assets/Object/RoboDojo/Articulation/egg_holder/00000/metadata.json`; `sha256sum Assets/Robots/x5/X5A.urdf Assets/Robots/x5/meshes/link7.STL Assets/Robots/x5/meshes/link8.STL` | `Assets` resolves into `.cache/robodojo_assets_repo/Assets`; `7289160159f99f9a65d3dc56921b053e14676326` and tree `b57170e6a5bf1cc6657f76c2cb8d292486466af2`; `2026.12.01`; at least 1; `7aaa308a1a5b6a213d914db86ba09ddd6252f25cb498ac9a148bfa6c7166a423`, `ec3d40b39cccde0075ca3d16603f14f180fce41a46b446473d384def7a1b0be0`, `29f7a8379cad81797e82e4ba099455cc275ac6ac5bb9e264ce46719fd7d2bb60` (Hugging Face LFS hashes at `7289160`). Never rerun `init_assets.sh` without `HF_REVISION=7289160159f99f9a65d3dc56921b053e14676326` (it defaults to `main`) |
| `camera-arm-a`, `camera-planner` | Camera settings, every arm | Arm A eval log; uni-robot-agent environment log | `[render_sync] zero-delay Kit settings active; one delivered frame per capture.` in both, `[uni-robot-agent] RoboDojo zero-delay Kit settings active` in the environment log, and never `not active` |
| `wallx-adapter` | WallX adapter on RoboDojo `1c17559` | Arm A setup (RoboDojo `1c17559` + its XPolicyLab `e17e8b0` WallX), make_kong unsealed layouts 0 and 50 (`configs/check_layouts.yaml`) | Runs without errors; the result lists both layout ids with scores, and any unstable ids |
| `harness-install` | Harness install, planner arms | Install the harness wheel built from the fork with both extras: `pip install "uni_robot_agent-0.2.0-py3-none-any.whl[xpolicylab,robodojo]"` | `python -c "import scipy, trimesh, websockets"` works. With `[xpolicylab]` alone every `actor_act` call fails with `ModuleNotFoundError: No module named 'scipy'` before the robot moves (found in the 2026-12-16 smoke; Direct mode does not need it) |
| `episode-end` | Planner-arm episode end | Runtime set up with `--wheel` built from the fork (`scripts/release/prepare.py`; without `--wheel`, setup installs PyPI's `uni-robot-agent-runtime==0.2.0`, not the fork; after a fork change, install the new runtime wheel into the cache's `venv` with `pip install --no-deps --force-reinstall`, as setup refuses a cache entry prepared with another wheel, D63); one uni-robot-agent episode on swap_blocks layout 0 (outside the 8) | Ends with an outcome; `output/videos/episode_*.mp4` exists; `native_outcome.json` has `native_unstable` and `native_physx_broken` false, `layout_id` 0 and `video_error` null |
| `layout-files` | Layout files | Count `Assets/Eval_Layout/RoboDojo/arx_x5/0/<task>_*.json` per Long-Horizon task, and `sha256sum` the sealed files | Counts equal `candidates` in `configs/sealed_layouts.yaml` (read from Hugging Face at `7289160`) and every sealed file's SHA-256 equals its `sha256` entry |
| `arm-a-executor` | Arm A on exact layout ids | The arm A executor on the unsealed check layouts: `uv run python scripts/run_study.py --run-dir /data/runs/day1-executors --sealed configs/check_layouts.yaml --conditions A --tasks make_kong --machine configs/machine.local.yaml`, in a shell with no `ROBODOJO_*` variable set (unset `ROBODOJO_ROOT` from the tests; D49 refuses them). `scripts/day1_checks.py` runs it with `--run-dir <run-dir>/executors` | One launch; `episodes.jsonl` has two done rows, make_kong 0 and 50, with scores; the launch folder's `manifest_start.json` marks the other 63 ids abandoned; `eval.log` resets with seeds 0 and 50; no WallX server or Isaac process is left afterwards (A11, D41, D49) |

## 3. WALL-OSS as the Hybrid robot model, and the planner episode end (fork commits `7859dfb` to `d511726`)

| Id | Check | How | Pass |
|---|---|---|---|
| `chunk-length` | Chunk length | First `infer` reply from the WallX server | 32 actions, matching `action_horizon = 32` |
| `ee-frame` | End-effector frame | Start an arm C episode on an unsealed layout; compare the binding's observation (`native_pose` of the grasp site) with RoboDojo's own `state.{arm}_ee_pose` at the same step | Equal within 1 mm and 0.01 rad |
| `execution` | Execution | Send the measured native pose back as the target for 16 steps | Arm stays within 2 mm; no `bounded_ik_rejected` or joint-jump rejections |
| `memory` | Memory | Run 3 consecutive `actor_act` chunks without planner moves, then one after a planner `move`; read the bridge's stderr | First three: one line `keyframe memory start 1 ... first request`; after the move: `start 2 ... steps since the last request (limit 16)`; no server errors |
| `one-arm` | One-arm call | `actor_act` with one arm in `active_groups` (fork commit 4) | Runs; the other arm stays within 2 mm of its pose (passed on swap_blocks, 2026-12-16) |
| `physx-monitor` | PhysX monitor | Environment log of a planner episode on fill_egg_holder and on one other task, unsealed layouts; arm A's eval log for the same tasks | `PhysX monitor enabled=True` for fill_egg_holder and `False` for the other, matching arm A's `[main] PhysX monitor enabled=` line; the line comes before Isaac Sim's start-up output (fork commit 7) |
| `time-limit` | Time limit | One planner episode on an unsealed layout, harness called directly with `--episode-timeout-s 300` | `supervisor.json` state `finished`; `native_outcome.json` has `stop_reason` `wall_time_limit` and `complete` true (the final check ran); record the seconds from the deadline to the process exit, which must be well under 300 (D45, D46) |
| `planner-executor` | Planner executor | After the pilot has set `planners.claude_opus.model` in `configs/study.yaml`: the same command with `--conditions B-P3 C-P3` (same run directory), from a plain terminal, not from inside Claude Code (its `ANTHROPIC_BASE_URL` is refused, D50) | Four done rows with `planner_turns`, `tool_calls` and minutes; the C rows add `robot_model_calls`, `robot_model_chunks` and `memory_restarts` that match the attempt folder's `actor_sessions/` and `bridge.log`; `planner_models_reported` shows the model string the pilot set; one WallX server served both C episodes (only `wallx_server/server-1.log`); after each C episode nothing answers on the bridge port, and after `run_study.py` exits nothing answers on the server port either (D50) |
| `hung-harness` | Hung harness | Start a planner episode with `day1_check: true` and `harness_guard_s: 120` in a copy of the machine file, and a run directory outside `results/` | The guard stops it as an infrastructure fault; then `nvidia-smi` and `ps` show no leftover simulator or harness process (D50) |
| `gripper` | Gripper | Compare WallX's predicted gripper with RoboDojo's applied value over one chunk | Same scale (0 closed to 1 open) |
| `step-instructions` | Step instructions | 5 arm C episodes on tasks outside the 8 | The model reacts to short step instructions; if it ignores them, report that as a finding (brief, section 7) |

## 4. Resources and time

| Id | Check | How | Pass / record |
|---|---|---|---|
| `gpu-memory-a` | GPU memory, arm A | `nvidia-smi` peak during a batched run | Record; must fit 48 GB |
| `gpu-memory-c` | GPU memory, arm C | Simulator + WallX server + harness, one episode | Record; must fit 48 GB |
| `head-history` | Head-history cost | Time per capture with and without `--head-history-frames 17` | Record; flag if over 1 s per capture |
| `episode-minutes` | Minutes per episode | Arms A, B, C, one episode each on unsealed layouts | Record; replaces the brief's estimates |
| `plan-limit` | Plan-limit use | Episodes per 5-hour window, per planner (all five) | Record; then estimate whether 880 episodes fit 7 days |

## 5. Decisions still open

See the open questions at the end of `docs/decisions.md`. Per-task hints are off (A4) and the
reviewer is off; `src/planner_study/ura.py` adds both flags to every planner command.
