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


def test_study_config_turns_task_hints_and_reviewer_off():
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    assert cfg["planner_run"] == {"include_extra_task_requirements": False, "vla_review": False}


@pytest.mark.parametrize("condition", ["B-P1", "B-P2", "C-P1", "C-P2"])
def test_every_planner_command_has_hints_off(condition):
    args = command(config(), condition)
    assert "--no-include-extra-task-requirements" in args
    assert "--include-extra-task-requirements" not in args
    assert "--no-vla-review" in args


def test_arm_c_uses_hybrid_with_the_ee_binding():
    args = command(config(), "C-P1")
    assert args[args.index("--action-profile") + 1] == "hybrid"
    assert args[args.index("--action-model-binding") + 1] == "robodojo_x5_ee"
    assert command(config(), "B-P2")[command(config(), "B-P2").index("--action-profile") + 1] == (
        "direct"
    )


def test_hints_cannot_be_turned_back_on():
    with pytest.raises(ValueError, match="include_extra_task_requirements"):
        command(config(include_extra_task_requirements=True), "B-P1")
    with pytest.raises(ValueError, match="fixed by the study"):
        command(config(), "B-P1", ["--include-extra-task-requirements"])


def test_refuses_model_alone_and_unfixed_model():
    with pytest.raises(ValueError):
        command(config(), "A")
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    with pytest.raises(ValueError, match="not fixed"):
        command(cfg, "C-P2")
