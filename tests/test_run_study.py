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
