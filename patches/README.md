# Changes to upstream code

Arms B and C run on a public fork of uni-robot-agent:
github.com/IrvinSivya/uni-robot-agent, branch `planner-study`, commit
`7859dfbaec6b3dd4e001bdfd0777e43684e89a1d`, based on upstream
`5e97206af530228bfcb5678a59800fefe3f4a55c` (analysis plan, amendment A2). The files here are the
exact diffs of the fork's two commits (`git format-patch`). `scripts/setup_uni_robot_agent.sh`
installs the fork and fails if these patches do not reproduce it exactly.

| Patch | What it changes | Why |
|---|---|---|
| `0001-Keep-a-Claude-plan-login-...` | 2 lines in `agents/claude_code/agent.py`: pass `CLAUDE_CODE_OAUTH_TOKEN` to Claude Code instead of blanking it; still blank it when an API key is given | Run the Claude planner on a Claude plan login |
| `0002-Add-a-RoboDojo-end-effector-...` | New `robodojo_x5_ee` actor profile and binding, per-step head-camera history in the RoboDojo environment (off by default), WALL-OSS memory forwarding in the XPolicyLab bridge, an example config and a docs note | Use WALL-OSS-1.0-lite as the Hybrid robot model with its within-episode memory |

Neither patch touches planner prompts, planner tools, step limits or scoring;
`tests/test_patches.py` checks this. Design and limits: `docs/integration_notes.md`, "The fork".
