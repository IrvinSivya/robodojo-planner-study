# Changes to upstream code

Arms B and C run on a public fork of uni-robot-agent:
github.com/IrvinSivya/uni-robot-agent, branch `planner-study`, commit
`9bcc6e59aec058286083f8bf520a572ef8b97394`, based on upstream
`5e97206af530228bfcb5678a59800fefe3f4a55c` (analysis plan, amendments A2 and A8). The files here
are the exact diffs of the fork's three commits (`git format-patch`).
`scripts/setup_uni_robot_agent.sh` installs the fork and fails if these patches do not reproduce
it exactly.

| Patch | What it changes | Why |
|---|---|---|
| `0001-Keep-a-Claude-plan-login-...` | 2 lines in `agents/claude_code/agent.py`: pass `CLAUDE_CODE_OAUTH_TOKEN` to Claude Code instead of blanking it; still blank it when an API key is given | Run the Claude planner on a Claude plan login |
| `0002-Add-a-RoboDojo-end-effector-...` | New `robodojo_x5_ee` actor profile and binding, per-step head-camera history in the RoboDojo environment (off by default), WALL-OSS memory forwarding in the XPolicyLab bridge, an example config and a docs note | Use WALL-OSS-1.0-lite as the Hybrid robot model with its within-episode memory |
| `0003-Run-the-RoboDojo-connector-on-RoboDojo-1c17559-...` | Version pins (RoboDojo `1c17559`, XPolicyLab `e17e8b0`, assets `7289160`); RoboDojo's zero-delay Kit settings and `video=True` when the environment server starts Isaac, and a stop if the settings are not active; reset with the layout id from `<task>_<id>.json` as RoboDojo's seed, as arm A's evaluator does (upstream used 0); creates `output/videos` before RoboDojo saves the videos, and reports a failed video as `video_error` instead of losing the outcome; `native_unstable`, `native_physx_broken` and `layout_id` in the episode outcome (scores unchanged) | Run the same RoboDojo as arm A (amendment A8) |

No patch touches planner prompts, planner tools, step limits or scoring;
`tests/test_patches.py` checks this. Design and limits: `docs/integration_notes.md`, "The fork".
