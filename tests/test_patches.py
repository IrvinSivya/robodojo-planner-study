"""Keep upstream patches as small as we say they are (patches/README.md)."""

from pathlib import Path

PATCH = Path(__file__).parents[1] / "patches/uni-robot-agent/0001-keep-claude-plan-login.patch"


def changed_lines(text: str) -> list[str]:
    return [
        line
        for line in text.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]


def test_login_patch_touches_only_the_oauth_lines():
    text = PATCH.read_text()
    files = [line for line in text.splitlines() if line.startswith("diff --git")]
    assert files == [
        "diff --git a/uni_robot_agent/agents/claude_code/agent.py "
        "b/uni_robot_agent/agents/claude_code/agent.py"
    ]
    lines = changed_lines(text)
    assert len(lines) <= 6
    removed = [line for line in lines if line.startswith("-")]
    added = [line[1:].strip() for line in lines if line.startswith("+")]
    assert len(removed) == 2
    for line in added:
        assert (
            line.startswith("#")
            or "CLAUDE_CODE_OAUTH_TOKEN" in line
            or line == '"CLAUDE_CODE_USE_FOUNDRY": "0",'
        ), line
