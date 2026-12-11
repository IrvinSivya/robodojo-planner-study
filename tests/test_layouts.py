import hashlib

import pytest

from planner_study.layouts import SALT, is_sealed, layout_key, sealed_layouts, sealed_set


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
