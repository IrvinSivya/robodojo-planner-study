"""Keep the uni-robot-agent fork changes as small and as scoped as patches/README.md says."""

from pathlib import Path

import pytest

PATCHES = Path(__file__).parents[1] / "patches/uni-robot-agent"


def diff_part(name: str) -> str:
    text = next(PATCHES.glob(name)).read_text()
    return text[text.index("diff --git") :]


def changed(text: str) -> list[str]:
    return [
        line
        for line in text.splitlines()
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]


def files(text: str) -> list[str]:
    return [line.split(" b/")[-1] for line in text.splitlines() if line.startswith("diff --git")]


def test_there_are_exactly_six_patches():
    assert len(list(PATCHES.glob("*.patch"))) == 6


def test_login_patch_touches_only_the_oauth_lines():
    text = diff_part("0001-*.patch")
    assert files(text) == ["uni_robot_agent/agents/claude_code/agent.py"]
    lines = changed(text)
    assert len([line for line in lines if line.startswith("-")]) == 2
    for line in (x[1:].strip() for x in lines if x.startswith("+")):
        assert (
            line.startswith("#")
            or "CLAUDE_CODE_OAUTH_TOKEN" in line
            or line == '"CLAUDE_CODE_USE_FOUNDRY": "0",'
        ), line


ALLOWED = (
    "uni_robot_agent/integrations/robodojo/",
    "uni_robot_agent/services/actor/backends/xpolicylab/",
    "examples/services/",
    "docs/services.md",
)
FORBIDDEN = ("prompt", "resources/", "tools/", "agents/", "reward", "context/")


@pytest.mark.parametrize("number", ["0002", "0003", "0004", "0005", "0006"])
def test_connector_patches_stay_out_of_planner_prompts_tools_and_scoring(number):
    touched = files(diff_part(f"{number}-*.patch"))
    assert touched and all(path.startswith(ALLOWED) for path in touched), touched
    assert not any(word in path for path in touched for word in FORBIDDEN), touched


@pytest.mark.parametrize("number", ["0003", "0004", "0005", "0006"])
def test_later_patches_leave_scores_and_limits_alone(number):
    words = ("get_score", "get_reward", "step_lim", "max_turns", "prompt")
    lines = changed(diff_part(f"{number}-*.patch"))
    assert not any(w in line for line in lines for w in words)
