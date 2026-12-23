from pathlib import Path

import pytest
import yaml

from planner_study.ura import planner_command

ROOT = Path(__file__).parents[1]


def config(**planner_run):
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    for name in cfg["planners"]:
        cfg["planners"][name]["model"] = f"{name}-model"
    cfg["planner_run"].update(planner_run)
    return cfg


def command(cfg, condition, extra=()):
    return planner_command(
        cfg, condition, "fill_pen_holder", Path("l.json"), "0" * 64, Path("out"), extra
    )


STUDY = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
PLANNER_CONDITIONS = [c["id"] for c in STUDY["conditions"] if c["id"] != "A"]
FIXED = [
    "--no-include-extra-task-requirements",
    "--no-vla-review",
    "--no-skill-writing",
    "--no-sam3",
    "--no-depth",
]


def test_study_config_fixes_the_shared_planner_settings():
    assert STUDY["planner_run"] == {
        "include_extra_task_requirements": False,
        "vla_review": False,
        "skill_writing": False,
        "sam3": False,
        "depth": False,
    }


def test_five_planners_eleven_conditions_and_fixed_run_order():
    assert len(STUDY["planners"]) == 5 and len(STUDY["conditions"]) == 11
    assert sorted(STUDY["run_order"]) == sorted(c["id"] for c in STUDY["conditions"])
    assert STUDY["run_order"][:3] == ["A", "B-P3", "C-P3"]


def test_instructions_cover_exactly_the_study_tasks():
    instructions = yaml.safe_load((ROOT / "configs/instructions.yaml").read_text())
    assert set(instructions) == set(STUDY["tasks"])
    assert all(isinstance(v, str) and v for v in instructions.values())


@pytest.mark.parametrize("condition", PLANNER_CONDITIONS)
def test_every_planner_command_has_the_fixed_settings(condition):
    args = command(config(), condition)
    assert all(flag in args for flag in FIXED)
    assert "--include-extra-task-requirements" not in args and "--depth" not in args


def test_arm_c_uses_hybrid_with_the_ee_binding():
    args = command(config(), "C-P1")
    assert args[args.index("--action-profile") + 1] == "hybrid"
    assert args[args.index("--action-model-binding") + 1] == "robodojo_x5_ee"
    sha = args[args.index("--action-model-checkpoint-sha256") + 1]
    assert sha == STUDY["upstream"]["wallx_checkpoint_sha256"] and len(sha) == 64
    assert "--action-model-checkpoint-sha256" not in command(config(), "B-P1")
    assert command(config(), "B-P2")[command(config(), "B-P2").index("--action-profile") + 1] == (
        "direct"
    )


def test_hints_cannot_be_turned_back_on():
    with pytest.raises(ValueError, match="include_extra_task_requirements"):
        command(config(include_extra_task_requirements=True), "B-P1")
    for flag in ("--include-extra-task-requirements", "--sam3-url=http://x", "--depth"):
        with pytest.raises(ValueError, match="fixed by the study"):
            command(config(), "B-P1", [flag])


@pytest.mark.parametrize(
    "flag",
    [
        "--episode-timeout-s=1200",
        "--max-turns",
        "--instruction",
        "--model",
        "--reasoning-effort",
        "--claude-effort",
        "--action-model-checkpoint-sha256",
        "--no-depth",
        "--deploy",
        "--env-url",
        "--seed",
        "--provider-retries",
        "--setup-timeout-s",
    ],
)
def test_machine_options_cannot_change_limits_or_planner_settings(flag):
    with pytest.raises(ValueError, match="fixed by the study"):
        command(config(), "C-P3", [flag, "x"])


def test_machine_options_are_passed_through():
    extra = ["--provider-url", "https://api.anthropic.com", "--env-port", "18761",
             "--cache-dir=/data/ura-cache", "--startup-timeout-s", "1800",
             "--action-model-url", "http://127.0.0.1:8601"]  # fmt: skip
    args = command(config(), "C-P3", extra)
    assert args[-len(extra) :] == extra
    assert args[args.index("--deploy") + 1] == "local"


@pytest.mark.parametrize("condition", ["B-P2", "C-P2", "B-P5", "C-P5"])
@pytest.mark.parametrize(
    "url", [["--provider-url", "https://x.test"], ["--provider-url=https://x.test"]]
)
def test_codex_planners_never_get_a_provider_url(condition, url):
    args = command(config(), condition, [*url, "--env-port", "18761"])
    assert not any("provider-url" in word or "x.test" in word for word in args)
    assert args[-2:] == ["--env-port", "18761"]


@pytest.mark.parametrize(
    "extra",
    [["--env-gpu"], ["stray"], ["--env-port", "18761", "--seed", "4"], ["-v"]],
)
def test_malformed_machine_options_are_refused(extra):
    with pytest.raises(ValueError):
        command(config(), "B-P1", extra)


def test_a_value_that_starts_with_a_dash_is_a_value():
    extra = ["--log-level", "-DEBUG"]
    assert command(config(), "B-P1", extra)[-2:] == extra
    with pytest.raises(ValueError, match="depth"):
        command(config(depth=True), "C-P3")


def test_refuses_model_alone_and_unfixed_model():
    with pytest.raises(ValueError):
        command(config(), "A")
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    cfg["planners"]["gpt_astra"]["model"] = None
    with pytest.raises(ValueError, match="not fixed"):
        command(cfg, "C-P2")


@pytest.mark.parametrize(
    ("condition", "flag"), [("B-P3", "--claude-effort"), ("B-P2", "--reasoning-effort")]
)
def test_each_agent_gets_its_own_thinking_option(condition, flag):
    cfg = config()
    for planner in cfg["planners"].values():
        planner["reasoning_effort"] = "medium"
    args = command(cfg, condition)
    assert args[args.index(flag) + 1] == "medium"
    other = {"--claude-effort", "--reasoning-effort"} - {flag}
    assert not other & set(args)
