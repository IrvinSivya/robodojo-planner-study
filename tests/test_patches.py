"""Keep the uni-robot-agent fork changes as small and as scoped as patches/README.md says."""

from pathlib import Path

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


def test_there_are_exactly_three_patches():
    assert len(list(PATCHES.glob("*.patch"))) == 3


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


def test_ee_patch_stays_out_of_planner_prompts_tools_and_scoring():
    touched = files(diff_part("0002-*.patch"))
    assert touched and all(path.startswith(ALLOWED) for path in touched), touched
    assert not any(word in path for path in touched for word in FORBIDDEN), touched


def test_robodojo_update_patch_stays_out_of_planner_prompts_tools_and_scoring():
    text = diff_part("0003-*.patch")
    touched = files(text)
    assert touched and all(path.startswith(ALLOWED) for path in touched), touched
    assert not any(word in path for path in touched for word in FORBIDDEN), touched
    words = ("get_score", "step_lim", "max_turns", "prompt")
    assert not any(w in line for line in changed(text) for w in words)
