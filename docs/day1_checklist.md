# Day 1 on the GPU machine

What must be checked before the pilot. Run so far: the first arm A checks (section 2), the planner-arm
smoke test and the one-arm check (2026-12-16, decisions.md D34). The rest is open. Each item says how to
check it and what counts as a pass. Raw outputs go in `results/day1/`, which stays out of git
(D44); findings go in `docs/decisions.md`.
Sealed layouts are never used for any of these checks.

## 0. Machine

| Check | How | Pass |
|---|---|---|
| Vulkan and driver | `nvidia-smi`; `vulkaninfo --summary` | Driver 570 or 580 series, a GPU device listed by Vulkan |
| Disk | `df -h` | At least 150 GB free (assets 41 GB, WallX checkpoint about 24 GB, Isaac Sim) |

## 1. Logins (Irvin types these)

| Check | How | Pass |
|---|---|---|
| Claude plan token through the proxy | `claude setup-token`, then `scripts/check_claude_plan_login.py --live` (also works on a laptop) | Prints `live check: PASS` |
| Codex plan login | `codex login --device-auth`, then one Direct-mode episode on a task outside the 8 with `--agent codex`, no `--provider-url` | Episode runs; planner turns appear in `trajectory.jsonl` |
| Model names | For each of the five planners (Opus 5.5, Sonnet 5.5, Haiku 5.5, GPT-6.3 Astra, GPT-6 Luna), the exact model string each plan login accepts | Set in `configs/study.yaml` `planners` before the first sealed episode |
| Run settings | One planner episode on a task outside the 8: check the resolved config shows no depth, no SAM3, skill writing off, hints off | All four as in `planner_run` |

## 2. Simulator version (amendments A1, A8)

The first arm A checks ran on 2026-12-15 on the old version (RoboDojo `ee67a146` + XPolicyLab
`6baccd57` WallX). They are setup checks from before A8, kept out of git and out of the analysis.
Since A8 every arm runs RoboDojo `1c17559`, so the checks below are repeated on it.

| Check | How | Pass |
|---|---|---|
| RoboDojo at `1c17559`, clean tree | In arm A's checkout: `git fetch origin`, `git checkout --detach 1c1755931445fa74c4ccf3a6dcd240fc9bf2f85e`, `git submodule update --init --recursive` (no `--remote`), then `git submodule status --recursive` and `git status --porcelain` | XPolicyLab `e17e8b0`, IsaacLab `afca7b09`, cuRobo `d17b54ce`, none with a `+`, `-` or `U` prefix; status empty; uni-robot-agent's own check passes at start |
| Assets at `7289160` | `readlink -f Assets`; `git -C .cache/robodojo_assets_repo rev-parse HEAD HEAD:Assets`; `cat Assets/ASSET_VERSION.json`; `grep -c egg_placement_bbox Assets/Object/RoboDojo/Articulation/egg_holder/00000/metadata.json`; `sha256sum Assets/Robots/x5/X5A.urdf Assets/Robots/x5/meshes/link7.STL Assets/Robots/x5/meshes/link8.STL` | `Assets` resolves into `.cache/robodojo_assets_repo/Assets`; `7289160159f99f9a65d3dc56921b053e14676326` and tree `b57170e6a5bf1cc6657f76c2cb8d292486466af2`; `2026.12.01`; at least 1; `7aaa308a1a5b6a213d914db86ba09ddd6252f25cb498ac9a148bfa6c7166a423`, `ec3d40b39cccde0075ca3d16603f14f180fce41a46b446473d384def7a1b0be0`, `29f7a8379cad81797e82e4ba099455cc275ac6ac5bb9e264ce46719fd7d2bb60` (Hugging Face LFS hashes at `7289160`). Never rerun `init_assets.sh` without `HF_REVISION=7289160159f99f9a65d3dc56921b053e14676326` (it defaults to `main`) |
| Camera settings, every arm | Arm A eval log; uni-robot-agent environment log | `[render_sync] zero-delay Kit settings active; one delivered frame per capture.` in both, `[uni-robot-agent] RoboDojo zero-delay Kit settings active` in the environment log, and never `not active` |
| WallX adapter on RoboDojo `1c17559` | Arm A setup (RoboDojo `1c17559` + its XPolicyLab `e17e8b0` WallX), make_kong unsealed layouts 0 and 1 | Runs without errors; the result lists both layout ids with scores, and any unstable ids |
| Harness install, planner arms | Install the harness wheel built from the fork with both extras: `pip install "uni_robot_agent-0.2.0-py3-none-any.whl[xpolicylab,robodojo]"` | `python -c "import scipy, trimesh, websockets"` works. With `[xpolicylab]` alone every `actor_act` call fails with `ModuleNotFoundError: No module named 'scipy'` before the robot moves (found in the 2026-12-16 smoke; Direct mode does not need it) |
| Planner-arm episode end | Runtime set up with `--wheel` built from the fork (`scripts/release/prepare.py`; without `--wheel`, setup installs PyPI's `uni-robot-agent-runtime==0.2.0`, not the fork); one uni-robot-agent episode on swap_blocks layout 0 (outside the 8) | Ends with an outcome; `output/videos/episode_*.mp4` exists; `native_outcome.json` has `native_unstable` and `native_physx_broken` false, `layout_id` 0 and `video_error` null |
| Layout files | Count `Assets/Eval_Layout/RoboDojo/arx_x5/0/<task>_*.json` per Long-Horizon task, and `sha256sum` the sealed files | Counts equal `candidates` in `configs/sealed_layouts.yaml` (read from Hugging Face at `7289160`) and every sealed file's SHA-256 equals its `sha256` entry |
| Arm A on exact layout ids | RoboDojo resume manifest that marks every make_kong id abandoned except 0 and 50 (both unsealed), then arm A's evaluator | The result lists exactly ids 0 and 50, and the eval log resets them with seeds 0 and 50 (A11, D41) |

## 3. WALL-OSS as the Hybrid robot model, and the planner episode end (fork commits `7859dfb` to `d511726`)

| Check | How | Pass |
|---|---|---|
| Chunk length | First `infer` reply from the WallX server | 32 actions, matching `action_horizon = 32` |
| End-effector frame | Start an arm C episode on an unsealed layout; compare the binding's observation (`native_pose` of the grasp site) with RoboDojo's own `state.{arm}_ee_pose` at the same step | Equal within 1 mm and 0.01 rad |
| Execution | Send the measured native pose back as the target for 16 steps | Arm stays within 2 mm; no `bounded_ik_rejected` or joint-jump rejections |
| Memory | Run 3 consecutive `actor_act` chunks without planner moves, then one after a planner `move`; read the bridge's stderr | First three: one line `keyframe memory start 1 ... first request`; after the move: `start 2 ... steps since the last request (limit 16)`; no server errors |
| One-arm call | `actor_act` with one arm in `active_groups` (fork commit 4) | Runs; the other arm stays within 2 mm of its pose (passed on swap_blocks, 2026-12-16) |
| PhysX monitor | Environment log of a planner episode on fill_egg_holder and on one other task, unsealed layouts; arm A's eval log for the same tasks | `PhysX monitor enabled=True` for fill_egg_holder and `False` for the other, matching arm A's `[main] PhysX monitor enabled=` line; the line comes before Isaac Sim's start-up output (fork commit 7) |
| Time limit | One planner episode on an unsealed layout, harness called directly with `--episode-timeout-s 300` | `supervisor.json` state `finished`; `native_outcome.json` has `stop_reason` `wall_time_limit` and `complete` true (the final check ran); record the seconds from the deadline to the process exit, which must be well under 300 (D45, D46) |
| Gripper | Compare WallX's predicted gripper with RoboDojo's applied value over one chunk | Same scale (0 closed to 1 open) |
| Step instructions | 5 arm C episodes on tasks outside the 8 | The model reacts to short step instructions; if it ignores them, report that as a finding (brief, section 7) |

## 4. Resources and time

| Check | How | Pass / record |
|---|---|---|
| GPU memory, arm A | `nvidia-smi` peak during a batched run | Record; must fit 48 GB |
| GPU memory, arm C | Simulator + WallX server + harness, one episode | Record; must fit 48 GB |
| Head-history cost | Time per capture with and without `--head-history-frames 17` | Record; flag if over 1 s per capture |
| Minutes per episode | Arms A, B, C, one episode each on unsealed layouts | Record; replaces the brief's estimates |
| Plan-limit use | Episodes per 5-hour window, per planner (all five) | Record; then estimate whether 880 episodes fit 7 days |

## 5. Decisions still open

See the open questions at the end of `docs/decisions.md`. Per-task hints are off (A4) and the
reviewer is off; `src/planner_study/ura.py` adds both flags to every planner command.
