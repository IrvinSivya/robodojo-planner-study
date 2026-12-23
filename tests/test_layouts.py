import hashlib
import importlib.util
import re
from pathlib import Path

import pytest
import yaml

from planner_study.layouts import SALT, is_sealed, layout_key, sealed_layouts, sealed_set

ROOT = Path(__file__).parents[1]
SEALED = yaml.safe_load((ROOT / "configs/sealed_layouts.yaml").read_text())
STUDY = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
REJECTED = yaml.safe_load((ROOT / "configs/start_check.yaml").read_text())["rejected"]


def test_key_is_plain_sha256():
    expected = hashlib.sha256(f"{SALT}:task_a:3".encode()).hexdigest()
    assert layout_key("task_a", 3) == expected


def test_choice_is_stable_and_order_independent():
    ids = list(range(50))
    a = sealed_layouts("task_a", ids)
    b = sealed_layouts("task_a", reversed(ids))
    assert a == b
    assert len(a) == 10 and len(set(a)) == 10
    assert a == sorted(a)


def test_different_tasks_get_different_sets():
    ids = list(range(50))
    assert sealed_layouts("task_a", ids) != sealed_layouts("task_b", ids)


def test_too_few_candidates_raises():
    with pytest.raises(ValueError):
        sealed_layouts("task_a", range(5))


def test_sealed_set_and_membership():
    s = sealed_set({"t1": range(25), "t2": range(50)})
    assert set(s) == {"t1", "t2"}
    assert is_sealed("t1", s["t1"][0], s)
    unsealed = next(i for i in range(25) if i not in s["t1"])
    assert not is_sealed("t1", unsealed, s)
    assert is_sealed("t1", str(s["t1"][0]), s)  # ids read from file names are strings


def test_sealed_file_follows_the_rule_over_all_layout_ids():
    # Analysis plan section 3 and A11 (decision D41): candidates are ids 0 to count-1.
    assert list(SEALED["layouts"]) == STUDY["tasks"] == list(SEALED["candidates"])
    assert SEALED["assets"] == STUDY["upstream"]["robodojo_assets"]
    candidates = {task: range(n) for task, n in SEALED["candidates"].items()}
    assert SEALED["layouts"] == sealed_set(candidates, rejected=REJECTED)
    for task, ids in SEALED["layouts"].items():
        assert len(ids) == STUDY["layouts_per_task"] == 10
        assert list(SEALED["sha256"][task]) == ids
        assert all(re.fullmatch("[0-9a-f]{64}", h) for h in SEALED["sha256"][task].values())


def test_a_rejected_layout_is_replaced_by_the_next_key():
    # Analysis plan A17: the other nine stay, and the spare is the 11th smallest key.
    by_key = sorted(range(65), key=lambda i: layout_key("fill_egg_holder", i))
    before = sealed_set({"fill_egg_holder": range(65)})["fill_egg_holder"]
    bad = by_key[3]
    after = sealed_set({"fill_egg_holder": range(65)}, rejected={"fill_egg_holder": [bad]})
    assert set(after["fill_egg_holder"]) == set(before) - {bad} | {by_key[10]}


def test_start_check_reads_robodojos_answer():
    spec = importlib.util.spec_from_file_location("start_check", ROOT / "scripts/start_check.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert script.batches([1, 2, 3], 1) == [[1], [2], [3]]
    assert script.batches([1, 2, 3], 10) == [[1, 2, 3]]
    assert script.rejected_ids([10, 11, 13], (True, [1, 1])) == [11]
    assert script.rejected_ids([10, 11], (True, [])) == []
    assert script.rejected_ids([10, 11], (True, [5])) == []  # an unused scene
    assert script.rejected_ids([10, 11], (False, [])) == [10, 11]


def test_no_sealed_layout_was_used_in_a_setup_check():
    # Day-1 and smoke runs (D34): make_kong ids 0-4 (arm A), play_tic_tac_toe ids 1-5 (arm A).
    used = {"make_kong": range(5), "play_tic_tac_toe": range(1, 6)}
    for task, ids in used.items():
        assert not set(ids) & set(SEALED["layouts"][task])


def test_day1_check_layouts_are_never_sealed():
    check = yaml.safe_load((ROOT / "configs/check_layouts.yaml").read_text())
    sealed = SEALED
    assert check["layout_set"] == sealed["layout_set"] and check["assets"] == sealed["assets"]
    for task, ids in check["layouts"].items():
        assert not set(ids) & set(sealed["layouts"][task])
        assert set(check["sha256"][task]) == set(ids)
        assert check["candidates"][task] == sealed["candidates"][task]
