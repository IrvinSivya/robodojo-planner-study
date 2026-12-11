# Patches to upstream code

Every change we make to upstream code is a patch file here, applied by a script on top of the
pinned commit in THIRD_PARTY.md. Results produced with a patch say so.

| Patch | Upstream | What it changes | Why |
|---|---|---|---|
| `uni-robot-agent/0001-keep-claude-plan-login.patch` | uni-robot-agent `5e97206` | 2 lines in `agents/claude_code/agent.py`: pass `CLAUDE_CODE_OAUTH_TOKEN` through to Claude Code instead of blanking it; still blank it when an API key is given | Run the Claude planner on a Claude plan login (`claude setup-token`). Prompts, tools, limits and the model gateway are unchanged. |

Apply with `scripts/setup_uni_robot_agent.sh`. Check with
`third_party/ura-venv/bin/python scripts/check_claude_plan_login.py --offline` (no network) and
`--live` (needs the plan token).
