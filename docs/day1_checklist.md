# Day 1 on the GPU machine

What must be checked before the pilot. Nothing here has been run yet. Each item says how to
check it and what counts as a pass. Results go in `results/day1/` and the project log.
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
| Model names | Record the exact model strings both CLIs report | Written in `configs/` |

## 2. Simulator version (amendment A1)

| Check | How | Pass |
|---|---|---|
| RoboDojo at `ee67a146`, clean tree | `git -C RoboDojo status --porcelain` is empty | uni-robot-agent's own check passes at start |
| WallX adapter on the old RoboDojo | Arm A setup (RoboDojo `ee67a146` + XPolicyLab `6baccd57` WallX), 2 Long-Horizon tasks, 5 unsealed layouts each | Runs without errors; success rate and score in the same range as the leaderboard (rough check only) |
| Layout files | Count `Assets/Eval_Layout/RoboDojo/arx_x5/0/<task>_*.json` per Long-Horizon task | 50 each; then write `configs/sealed_layouts.yaml` with `planner_study.layouts` and commit it before any main run |

## 3. WALL-OSS as the Hybrid robot model (fork commit `7859dfb`)

| Check | How | Pass |
|---|---|---|
| Chunk length | First `infer` reply from the WallX server | 32 actions, matching `action_horizon = 32` |
| End-effector frame | Start an arm C episode on an unsealed layout; compare the binding's observation (`native_pose` of the grasp site) with RoboDojo's own `state.{arm}_ee_pose` at the same step | Equal within 1 mm and 0.01 rad |
| Execution | Send the measured native pose back as the target for 16 steps | Arm stays within 2 mm; no `bounded_ik_rejected` or joint-jump rejections |
| Memory | Run 3 consecutive `actor_act` chunks without planner moves, then one after a planner `move` | First three: 1 memory restart in total; after the move: 1 more; no server errors |
| Gripper | Compare WallX's predicted gripper with RoboDojo's applied value over one chunk | Same scale (0 closed to 1 open) |
| Step instructions | 5 arm C episodes on tasks outside the 8 | The model reacts to short step instructions; if it ignores them, report that as a finding (brief, section 7) |

## 4. Resources and time

| Check | How | Pass / record |
|---|---|---|
| GPU memory, arm A | `nvidia-smi` peak during a batched run | Record; must fit 48 GB |
| GPU memory, arm C | Simulator + WallX server + harness, one episode | Record; must fit 48 GB |
| Head-history cost | Time per capture with and without `--head-history-frames 17` | Record; flag if over 1 s per capture |
| Minutes per episode | Arms A, B, C, one episode each on unsealed layouts | Record; replaces the brief's estimates |
| Plan-limit use | Messages used per planner episode | Record per planner |

## 5. Decisions still open

- **Task supplements.** uni-robot-agent adds per-task hint text to the planner prompt by
  default (`--include-extra-task-requirements`, file
  `resources/prompts/robodojo/instruction_supplements.json`, 7 of the 8 Long-Horizon tasks have
  one). The analysis plan forbids task-specific prompts, and arm A does not get these hints.
  Recommended: run with `--no-include-extra-task-requirements`, an existing option (no code
  change), and add this as an amendment before the pilot.
- **Reviewer off.** `--no-vla-review` for both planners (the reviewer needs an API key).
