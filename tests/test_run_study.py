import importlib.util
from pathlib import Path

import pytest
import yaml

from planner_study.executors import model_alone, planner
from planner_study.executors.machine import Machine
from planner_study.runner import Job

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("run_study", ROOT / "scripts/run_study.py")
run_study = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_study)


def test_jobs_go_to_their_arms_executor_made_on_first_use(monkeypatch, tmp_path):
    made = []

    def fake(kind):
        def make(cfg, sealed, machine, run_dir):
            made.append(kind)
            return lambda job: {"success": False, "score": 0.0, "by": kind}

        return make

    monkeypatch.setattr(model_alone, "make_model_alone_executor", fake("model_alone"))
    monkeypatch.setattr(planner, "make_planner_executor", fake("planner"))
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    execute = run_study.Dispatch(cfg, {}, Machine(assets_dir=tmp_path), tmp_path)
    assert made == []
    assert execute(Job("A", "make_kong", 13))["by"] == "model_alone"
    assert execute(Job("B-P1", "make_kong", 13))["by"] == "planner"
    assert execute(Job("C-P3", "make_kong", 13))["by"] == "planner"
    assert made == ["model_alone", "planner"]


def test_check_runs_cannot_write_into_the_study_results(tmp_path):
    sealed = ROOT / "configs/sealed_layouts.yaml"
    check = ROOT / "configs/check_layouts.yaml"
    study_dir = ROOT / "results/phase1"
    run_study.check_run_dir(study_dir, sealed, None)  # the study itself
    run_study.check_run_dir(tmp_path, check, None)  # a check outside results/
    with pytest.raises(SystemExit, match="check run"):
        run_study.check_run_dir(study_dir, check, None)


def test_sealed_layouts_run_only_into_the_study_results(tmp_path):
    sealed = ROOT / "configs/sealed_layouts.yaml"
    day1 = Machine(assets_dir=tmp_path, day1_check=True)
    with pytest.raises(SystemExit, match="only into"):
        run_study.check_run_dir(tmp_path, sealed, None)
    with pytest.raises(SystemExit, match="day1_check"):
        run_study.check_run_dir(ROOT / "results/phase1", sealed, day1)
    with pytest.raises(SystemExit, match="day1_check"):
        run_study.check_run_dir(tmp_path, sealed, day1)


def test_the_sealed_list_runs_the_studys_tasks_only():
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    sealed = yaml.safe_load((ROOT / "configs/sealed_layouts.yaml").read_text())["layouts"]
    path = ROOT / "configs/sealed_layouts.yaml"
    assert run_study.run_tasks(cfg, {**sealed, "swap_blocks": [0]}, path, None) == cfg["tasks"]
    assert run_study.run_tasks(cfg, sealed, path, ["make_kong"]) == ["make_kong"]


def test_other_layout_files_run_their_own_tasks(tmp_path):
    """The pilot runs tasks outside the 8 through the study's executors (D64)."""
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    pilot = tmp_path / "pilot.yaml"
    layouts = {"swap_blocks": [0, 1], "make_kong": [0]}
    assert run_study.run_tasks(cfg, layouts, pilot, None) == ["swap_blocks", "make_kong"]
    assert run_study.run_tasks(cfg, layouts, pilot, ["swap_blocks"]) == ["swap_blocks"]
    check = yaml.safe_load((ROOT / "configs/check_layouts.yaml").read_text())["layouts"]
    path = ROOT / "configs/check_layouts.yaml"
    assert run_study.run_tasks(cfg, check, path, None) == ["make_kong"]


def test_other_layout_files_may_not_name_a_sealed_layout(tmp_path):
    sealed = yaml.safe_load((ROOT / "configs/sealed_layouts.yaml").read_text())["layouts"]
    lid = sealed["make_kong"][0]
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    with pytest.raises(SystemExit, match=f"make_kong {lid}"):
        run_study.run_tasks(cfg, {"make_kong": [0, str(lid)]}, tmp_path / "pilot.yaml", None)


def test_the_pilot_file_runs_one_task_outside_the_8():
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    path = ROOT / "configs/pilot_layouts.yaml"
    pilot = yaml.safe_load(path.read_text())
    assert run_study.run_tasks(cfg, pilot["layouts"], path, None) == ["store_tools_in_toolbox"]
    assert not set(pilot["layouts"]) & set(cfg["tasks"])
    assert set(pilot["sha256"]) == set(pilot["layouts"])
    for task, ids in pilot["layouts"].items():
        assert set(pilot["sha256"][task]) == set(ids)


def test_sealed_egg_holder_waits_for_the_start_check(tmp_path):
    record = {"rejected": {"fill_egg_holder": [0]}, "sealed_set_passed": False}
    sealed = run_study.SEALED_FILE
    with pytest.raises(SystemExit, match="start_check"):
        run_study.check_start_check(["make_kong", "fill_egg_holder"], sealed, record)
    run_study.check_start_check(["make_kong"], sealed, record)
    run_study.check_start_check(["fill_egg_holder"], tmp_path / "check.yaml", record)
    passed = record | {"sealed_set_passed": True}
    run_study.check_start_check(["fill_egg_holder"], sealed, passed)


def test_the_opus_5_6_pilot_file_only_changes_the_planner():
    """D74: same settings as the study apart from the planner and its two conditions."""
    study, extra = (
        yaml.safe_load((run_study.ROOT / "configs" / f).read_text())
        for f in ("study.yaml", "pilot_opus_5_6.yaml")
    )
    planner = extra["planners"].pop("claude_opus_5_6")
    assert extra["planners"] == {}
    assert planner == study["planners"]["claude_opus"] | {"model": "claude-opus-5-6"}
    assert [c["arm"] for c in extra["conditions"]] == ["planner_alone", "planner_plus_model"]
    changed = {"conditions", "run_order", "planners"}
    assert {k: v for k, v in extra.items() if k not in changed} == {
        k: v for k, v in study.items() if k not in changed
    }


def test_a_name_that_does_not_exist_is_an_error():
    """A typo must not look like a study with nothing left to run."""
    names = ["A", "B-P1", "C-P1"]
    assert run_study.pick("--conditions", names, None) == names
    assert run_study.pick("--conditions", names, ["C-P1", "A"]) == ["A", "C-P1"]
    with pytest.raises(SystemExit, match="C-P9"):
        run_study.pick("--conditions", names, ["A", "C-P9"])
