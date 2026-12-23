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


def test_there_are_exactly_ten_patches():
    assert len(list(PATCHES.glob("*.patch"))) == 10


def test_codex_patch_changes_only_the_sdk_version():
    """0010 moves the Codex runtime to openai-codex 0.177.1 and nothing else (A16, D62)."""
    text = diff_part("0010-*.patch").split("\n-- \n")[0]  # without git's signature
    assert files(text) == ["pyproject.toml", "uni_robot_agent/agents/codex/events.py"]
    assert changed(text) == [
        '-    "openai-codex==0.147.0",',
        '+    "openai-codex==0.177.1",',
        '-_SUPPORTED_VERSION = "0.147.0"',
        '+_SUPPORTED_VERSION = "0.177.1"',
    ]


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
    "uni_robot_agent/services/deployment/manager.py",
)
FORBIDDEN = ("prompt", "resources/", "tools/", "agents/", "reward", "context/")


@pytest.mark.parametrize("number", [f"{n:04d}" for n in range(2, 10)])
def test_connector_patches_stay_out_of_planner_prompts_tools_and_scoring(number):
    touched = files(diff_part(f"{number}-*.patch"))
    assert touched and all(path.startswith(ALLOWED) for path in touched), touched
    assert not any(word in path for path in touched for word in FORBIDDEN), touched


# Lines that name a score or limit word without changing a score or limit, each reviewed.
REVIEWED_LINES = {
    # 0009 removes the old list of finish reasons that got the final check (decision D46).
    "0009": {
        '-            final_check = status is not None or reason in {"give_up", "max_turns",'
        ' "wall_time_limit"}'
    },
}


@pytest.mark.parametrize("number", [f"{n:04d}" for n in range(3, 10)])
def test_later_patches_leave_scores_and_limits_alone(number):
    words = ("get_score", "get_reward", "step_lim", "max_turns", "prompt")
    lines = [
        line
        for line in changed(diff_part(f"{number}-*.patch"))
        if line not in REVIEWED_LINES.get(number, ())
    ]
    assert not any(w in line for line in lines for w in words)
