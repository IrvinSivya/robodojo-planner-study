# Changes to upstream code

Arms B and C run on a public fork of uni-robot-agent:
github.com/IrvinSivya/uni-robot-agent, branch `planner-study`, commit
`9212a438aa8c63e10305d41a33d79219fc920873`, based on upstream
`5e97206af530228bfcb5678a59800fefe3f4a55c` (analysis plan, amendments A2, A8, A9, A13 and A16). The files
here are the exact diffs of the fork's ten commits (`git format-patch`).
`scripts/setup_uni_robot_agent.sh` installs the fork and fails if these patches do not reproduce
it exactly.

| Patch | What it changes | Why |
|---|---|---|
| `0001-Keep-a-Claude-plan-login-...` | 2 lines in `agents/claude_code/agent.py`: pass `CLAUDE_CODE_OAUTH_TOKEN` to Claude Code instead of blanking it; still blank it when an API key is given | Run the Claude planner on a Claude plan login |
| `0002-Add-a-RoboDojo-end-effector-...` | New `robodojo_x5_ee` actor profile and binding, per-step head-camera history in the RoboDojo environment (off by default), WALL-OSS memory forwarding in the XPolicyLab bridge, an example config and a docs note | Use WALL-OSS-1.0-lite as the Hybrid robot model with its within-episode memory |
| `0003-Run-the-RoboDojo-connector-on-RoboDojo-1c17559-...` | Version pins (RoboDojo `1c17559`, XPolicyLab `e17e8b0`, assets `7289160`); RoboDojo's zero-delay Kit settings and `video=True` when the environment server starts Isaac, and a stop if the settings are not active; reset with the layout id from `<task>_<id>.json` as RoboDojo's seed, as arm A's evaluator does (upstream used 0); creates `output/videos` before RoboDojo saves the videos, and reports a failed video as `video_error` instead of losing the outcome; `native_unstable`, `native_physx_broken` and `layout_id` in the episode outcome (scores unchanged) | Run the same RoboDojo as arm A (amendment A8) |
| `0004-Hold-the-idle-arm-in-one-arm-...` | The `robodojo_x5_ee` binding declares its controls pose-only, so an arm outside `active_groups` holds its measured pose instead of getting a joint target the pose layout cannot read (`KeyError: 'position'`); the actor capabilities shown to the planner are unchanged | `actor_act` with one arm failed before any step (decision D35) |
| `0005-Log-each-WALL-OSS-keyframe-memory-start-...` | One stderr line per WALL-OSS keyframe memory start, with the step and the reason; the restart rule is unchanged | Count memory restarts per arm C episode (decisions D15, D36) |
| `0006-Monitor-PhysX-only-for-tasks-...` | The environment server turns RoboDojo's PhysX log monitor on with RoboDojo's own rule (tasks whose config declares an `Articulation` section) instead of for every task | Same PhysX checks as arm A's evaluator (decision D37) |
| `0007-Start-the-PhysX-monitor-before-Isaac-...` | The environment server starts the PhysX log monitor before Isaac Sim, as RoboDojo's eval client does, so Kit's output passes through it | Started after Isaac, the monitor could miss Kit's PhysX warnings (amendment A13) |
| `0008-End-local-episodes-by-their-own-deadline-...` | With `--deploy local`, the evaluator gets the episode deadline when it starts; the supervisor's deadline is 300 s later, as a backstop | The supervisor fired first and ended every time-limited episode as cancelled, without RoboDojo's final check (decision D45) |
| `0009-Run-the-final-check-on-every-episode-end-...` | Every end of a stable episode runs the task's final check, not only an agent finish or a turn or time limit; unstable or PhysX-broken episodes are skipped, as in RoboDojo | RoboDojo's evaluator does this whenever a policy returns; same verdict in every arm (decision D46) |
| `0010-Run-the-Codex-runtime-on-openai-codex-0.177.1.patch` | The `openai-codex` pin (0.147.0 to 0.177.1, which brings its CLI 0.177.1) and the matching version the Codex event source accepts; 2 lines | With a ChatGPT plan login, Codex 0.147.0 cannot use GPT-6.3 Astra (P2) (amendment A16, decision D62) |

No patch touches planner prompts, the planner's tools, step limits or score code;
`tests/test_patches.py` checks this. Design and limits: `docs/integration_notes.md`, "The fork".
