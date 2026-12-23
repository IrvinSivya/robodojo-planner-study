import json
import math
import subprocess
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
import yaml

from planner_study.analysis import (
    D43_C_VS_A_NOTE,
    D43_NOTE,
    FAMILIES,
    N_FLIPS,
    build_report,
    holm,
    mcnemar_exact,
    paired_bootstrap_ci,
    render_markdown,
    sign_flip_test,
    stratified_resample_indices,
    wilson_interval,
)

ROOT = Path(__file__).parents[1]
CFG = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
SEALED = yaml.safe_load((ROOT / "configs/sealed_layouts.yaml").read_text())["layouts"]
CONDITIONS = [c["id"] for c in CFG["conditions"]]
ARMS = {c["id"]: c["arm"] for c in CFG["conditions"]}


# --- Known values ------------------------------------------------------------------------------


def test_mcnemar_known_values():
    assert mcnemar_exact(0, 5) == 0.0625  # 2 * (1/2)^5
    assert mcnemar_exact(1, 9) == 22 / 1024  # 2 * (C(10,0) + C(10,1)) / 2^10
    assert mcnemar_exact(9, 1) == 22 / 1024
    assert mcnemar_exact(3, 3) == 1.0  # 2 * P(X <= 3), X ~ Bin(6, 1/2) = 84/64, capped
    assert mcnemar_exact(0, 0) == 1.0


def test_mcnemar_is_exact_for_large_counts():
    # 2 * P(X <= 0), X ~ Bin(1000, 1/2) = 2^-999, exactly.
    assert mcnemar_exact(0, 1000) == 2.0**-999
    # One tail of Bin(200, 1/2) up to 80, as an exact fraction: no float sum drifts.
    tail = sum(math.comb(200, k) for k in range(81))
    assert mcnemar_exact(80, 120) == float(2 * tail / 2**200) == mcnemar_exact(120, 80)


def test_holm_hand_worked():
    # Sorted: 0.005 x 4 = 0.02; 0.01 x 3 = 0.03; 0.03 x 2 = 0.06; 0.04 x 1 = 0.04, raised to
    # 0.06 by the running maximum (monotonicity). Returned in the input order.
    assert holm([0.01, 0.04, 0.03, 0.005]) == pytest.approx([0.03, 0.06, 0.06, 0.02])
    # 0.5 x 2 = 1.0 (capped from 1.0); 0.7 x 1 = 0.7, raised to 1.0.
    assert holm([0.7, 0.5]) == [1.0, 1.0]
    assert holm([0.6, 0.9, 0.4]) == pytest.approx([1.0, 1.0, 1.0])  # 1.2 capped at 1
    assert holm([]) == []


def test_wilson_known_values():
    z2 = 1.959963984540054**2  # 3.841459
    # 0/10: centre = half = (z^2/20) / (1 + z^2/10), so [0, (z^2/10) / (1 + z^2/10)] = [0, 0.2775].
    low, high = wilson_interval(0, 10)
    assert low == 0.0 and high == pytest.approx((z2 / 10) / (1 + z2 / 10)) == pytest.approx(
        0.2775, abs=1e-4
    )
    # 8/10: centre = (0.8 + 0.19207) / 1.38415 = 0.71674;
    # half = 1.95996 * sqrt(0.016 + 0.0096037) / 1.38415 = 0.22658, so [0.4902, 0.9433].
    low, high = wilson_interval(8, 10)
    assert low == pytest.approx(0.4902, abs=1e-4) and high == pytest.approx(0.9433, abs=1e-4)
    assert wilson_interval(0, 0) is None


# --- Bootstrap ---------------------------------------------------------------------------------


def test_bootstrap_is_deterministic_for_a_seed():
    rng = np.random.default_rng(1)
    diffs, strata = rng.normal(size=40), np.repeat(["a", "b", "c", "d"], 10)
    assert paired_bootstrap_ci(diffs, strata) == paired_bootstrap_ci(diffs, strata)
    assert paired_bootstrap_ci(diffs, strata) != paired_bootstrap_ci(diffs, strata, seed=1)


def test_bootstrap_interval_is_degenerate_when_all_differences_are_equal():
    low, high = paired_bootstrap_ci([0.5] * 20, ["a"] * 10 + ["b"] * 10)
    assert low == pytest.approx(0.5) and high == pytest.approx(0.5)
    assert paired_bootstrap_ci([], []) is None


def test_bootstrap_resamples_within_each_task():
    strata = ["a"] * 3 + ["b"] * 7
    index = stratified_resample_indices(strata, 500, np.random.default_rng(0))
    assert index.shape == (500, 10)
    assert np.isin(index[:, :3], [0, 1, 2]).all() and (index[:, 3:] >= 3).all()
    # Same strata and seed, same resamples: success and score use identical index rows.
    again = stratified_resample_indices(strata, 500, np.random.default_rng(0))
    assert (index == again).all()


def test_bootstrap_stratification_changes_the_interval():
    # Task a: every difference +1; task b: every difference -1. Within-task resampling keeps
    # 5 of each, so every resampled mean is exactly 0. Resampling across tasks would not.
    diffs = [1.0] * 5 + [-1.0] * 5
    assert paired_bootstrap_ci(diffs, ["a"] * 5 + ["b"] * 5) == (0.0, 0.0)
    low, high = paired_bootstrap_ci(diffs, ["one task"] * 10)
    assert low < -0.2 and high > 0.2


# --- Sign-flip test ----------------------------------------------------------------------------


def test_sign_flip_all_zero_differences():
    assert sign_flip_test([0.0] * 30) == 1.0


def test_sign_flip_ten_positive_differences():
    # Only all-plus and all-minus reach the observed |mean|: exact p = 2/1024. The values are
    # tenths, so float error in the flipped means is tested too.
    p = sign_flip_test([0.1 * k for k in range(1, 11)])
    exact = 2 / 1024
    se = math.sqrt(exact * (1 - exact) / N_FLIPS)
    assert abs(p - exact) < 5 * se
    assert p >= 1 / (N_FLIPS + 1)
    assert sign_flip_test([5.0] * 40) == pytest.approx(1 / (N_FLIPS + 1), abs=2e-5)
    assert sign_flip_test([5.0] * 40) >= 1 / (N_FLIPS + 1)


def test_sign_flip_small_exact_case():
    # Sums of +-1 +-2 +-3: |sum| >= 6 only for all-plus and all-minus, exact p = 2/8.
    assert sign_flip_test([1.0, 2.0, 3.0]) == pytest.approx(0.25, abs=0.006)


def test_sign_flip_does_not_depend_on_the_chunk_size_much():
    diffs = np.random.default_rng(3).normal(0.3, 1, size=50)
    assert sign_flip_test(diffs, chunk=7_000) == pytest.approx(sign_flip_test(diffs), abs=0.01)


# --- Synthetic episode log ---------------------------------------------------------------------

SUCCESS_P = {"A": 0.2, "C-P1": 0.9}  # built-in effect: C-P1 vs A; others 0.3
# (condition, task, index of the sealed layout id) for each kind of event
RETRIES = {("A", "make_kong", 0), ("C-P1", "fill_pen_holder", 2), ("B-P5", "organize_table", 5)}
INFRA_FAILURES = {("B-P3", "classify_objects", 4), ("A", "fill_egg_holder", 6)}
PAUSES = {("C-P2", "play_tic_tac_toe", 1), ("B-P1", "make_kong", 3), ("C-P3", "make_kong", 9)}
TIME_LIMIT_KEPT = {("C-P2", "fill_egg_holder", 0), ("B-P4", "make_kong", 7)}
LOST = {
    ("C-P1", "organize_table", 1),
    ("C-P1", "make_kong", 2),
    ("B-P1", "fill_pen_holder", 5),
    ("C-P4", "classify_objects", 3),
}
CHUNKS_MISSING = {("C-P2", "fill_pen_holder", i) for i in range(3)}
RESTARTS_MISSING = {("C-P5", "play_stacking_toy", 0)}
MODEL_ERRORS = {("C-P2", "make_kong", 4): 2, ("C-P2", "organize_table", 4): 1}
MODEL_ERRORS_MISSING = {("C-P4", "make_kong", 8)}
SUPERVISOR_STOPS = {("B-P4", "make_kong", 7), ("C-P2", "fill_egg_holder", 0)}
NO_SUPERVISOR_FIELD = "B-P5"  # this condition's rows never record supervisor_state


def _row(cond, task, lid, attempt, status, **extra):
    stamp = "2027-01-01T00:00:00+00:00"
    key = f"{cond}/{task}/{lid}"
    return {
        "key": key,
        "condition": cond,
        "task": task,
        "layout_id": lid,
        "attempt": attempt,
        "started": stamp,
        "status": status,
        **extra,
        "ended": stamp,
    }


def synthetic_log(seed: int = 7) -> tuple[list[dict], dict]:
    """Rows shaped like runner output for all 11 conditions x 8 tasks x 10 sealed layouts.

    B-P2 is B-P1 shifted by one layout within each task (a true null: same results, other
    pairing). Returns the rows and the counts the analysis should find per condition."""
    rng = np.random.default_rng(seed)
    rows, counts = [], {c: Counter() for c in CONDITIONS}
    values = {}
    for cond in CONDITIONS:
        arm = ARMS[cond]
        for task in CFG["tasks"]:
            ids = SEALED[task]
            for i, lid in enumerate(ids):
                event = (cond, task, i)
                n = counts[cond]
                if cond == "B-P2":
                    success, score = values[("B-P1", task, ids[(i + 1) % len(ids)])]
                else:
                    success = bool(rng.random() < SUCCESS_P.get(cond, 0.3))
                    score = float(rng.uniform(85, 100) if success else rng.uniform(0, 60))
                attempt = 1
                if event in PAUSES:
                    rows.append(_row(cond, task, lid, 1, "usage_pause", error="usage limit"))
                    n["usage_pauses"] += 1
                if event in RETRIES:
                    rows.append(_row(cond, task, lid, 1, "infra_error", error="sim crashed"))
                    n["attempts"] += 1
                    n["infra_error_attempts"] += 1
                    attempt = 2
                if event in INFRA_FAILURES:
                    for a in (1, 2, 3):
                        last = {"success": False, "score": 0.0, "failure_label": "other"}
                        rows.append(
                            _row(
                                cond,
                                task,
                                lid,
                                a,
                                "infra_error",
                                error="unstable",
                                **(last if a == 3 else {}),
                            )
                        )
                    n["attempts"] += 3
                    n["infra_error_attempts"] += 3
                    n["infra_failures"] += 1
                    n["supervisor_stop_not_recorded"] += 1
                    values[(cond, task, lid)] = (False, 0.0)
                    continue
                lost = event in LOST
                time_limit = lost or event in TIME_LIMIT_KEPT
                if lost:
                    success, score = False, 0.0
                values[(cond, task, lid)] = (success, score)
                result = {"success": success, "score": score}
                if arm == "model_alone":
                    result |= {"robodojo_run_id": f"run{i}", "launch_dir": "x"}
                    n["supervisor_stop_not_recorded"] += 1
                else:
                    result |= {
                        "time_limit": time_limit,
                        "outcome_lost": lost,
                        "steps": None if lost else 300,
                        "agent_minutes": None if lost else round(float(rng.uniform(5, 60)), 2),
                        "wall_minutes": round(float(rng.uniform(10, 70)), 2),
                        "planner_turns": int(rng.integers(5, 40)),
                        "tool_calls": None if i == 9 else int(rng.integers(10, 200)),
                        "attempt_dir": f"episodes/{cond}/{task}/{lid}/attempt-{attempt}",
                    }
                    if cond != NO_SUPERVISOR_FIELD:
                        stopped = event in SUPERVISOR_STOPS
                        result["supervisor_state"] = "episode_timeout" if stopped else "finished"
                        n["supervisor_stops"] += event in SUPERVISOR_STOPS
                    else:
                        n["supervisor_stop_not_recorded"] += 1
                if arm == "planner_plus_model":
                    calls = 0 if cond == "C-P3" or i < 3 else int(rng.integers(1, 6))
                    restarts = None if event in RESTARTS_MISSING else max(calls - 1, 0)
                    result |= {
                        "robot_model_calls": calls,
                        "robot_model_chunks": None if event in CHUNKS_MISSING else 4 * calls,
                        "memory_restarts": restarts,
                        "memory_restart_reasons": [],
                    }
                    if event not in MODEL_ERRORS_MISSING:
                        result["robot_model_errors"] = MODEL_ERRORS.get(event, 0)
                rows.append(_row(cond, task, lid, attempt, "done", **result))
                n["attempts"] += 1
                n["time_limit"] += time_limit
                n["outcome_lost"] += lost
    return rows, counts


@pytest.fixture(scope="module")
def synthetic():
    rows, counts = synthetic_log()
    return rows, counts, build_report(rows, CFG)


def _family(report, family_id, key="families"):
    return next(f for f in report[key] if f["id"] == family_id)


def _test(family, first, second):
    return next(t for t in family["tests"] if (t["first"], t["second"]) == (first, second))


def test_families_have_the_planned_tests(synthetic):
    _, _, report = synthetic
    sizes = {f["id"]: len(f["tests"]) for f in report["families"]}
    assert sizes == {
        "primary_success": 4,
        "secondary_success": 2,
        "score": 6,
        "model_success": 9,
        "model_score": 9,
    }
    primary = _family(report, "primary_success")
    assert primary["comparisons"] == [
        ["C-P1", "A"],
        ["C-P2", "A"],
        ["C-P1", "B-P1"],
        ["C-P2", "B-P2"],
    ]
    model = [tuple(c) for c in _family(report, "model_success")["comparisons"]]
    assert set(model) == {(f"C-P{k}", other) for k in (3, 4, 5) for other in ("A", f"B-P{k}")} | {
        ("C-P3", "C-P1"),
        ("C-P1", "C-P4"),
        ("C-P2", "C-P5"),
    }
    assert (
        _family(report, "model_score")["comparisons"]
        == _family(report, "model_success")["comparisons"]
    )
    for family in report["families"]:
        assert family["complete"] and family["tests_run"] == len(family["tests"])
        assert all(t["n_pairs"] == 80 and t["status"] == "complete" for t in family["tests"])


def test_holm_is_applied_within_each_family(synthetic):
    _, _, report = synthetic
    for family in report["families"] + report["sensitivity_d39"]:
        raw = [t["p"] for t in family["tests"]]
        assert [t["p_holm"] for t in family["tests"]] == holm(raw)
        assert all((t["p_holm"] <= 0.05) == t["holm_reject"] for t in family["tests"])


def test_true_effect_found_and_null_not(synthetic):
    _, _, report = synthetic
    for family_id in ("primary_success", "score"):
        effect = _test(_family(report, family_id), "C-P1", "A")
        assert effect["holm_reject"] and effect["difference"] > 0 and effect["ci_low"] > 0
    for family_id in ("secondary_success", "score"):
        null = _test(_family(report, family_id), "B-P1", "B-P2")
        assert null["p"] == 1.0 and not null["holm_reject"]
        assert null["difference"] == pytest.approx(0, abs=1e-9)
        assert null["ci_low"] <= 0 <= null["ci_high"]
    success = _test(_family(report, "primary_success"), "C-P1", "A")
    assert success["discordant"]["first_only"] > success["discordant"]["second_only"]


def test_success_values_are_percentages(synthetic):
    rows, _, report = synthetic
    test = _test(_family(report, "primary_success"), "C-P1", "A")
    finals = {}
    for r in rows:
        if r["status"] == "done" and r["condition"] in ("C-P1", "A"):
            finals[r["key"]] = r
    rate = 100 * np.mean([r["success"] for k, r in finals.items() if k.startswith("C-P1/")])
    assert test["first_value"] == pytest.approx(rate)
    assert test["difference"] == pytest.approx(test["first_value"] - test["second_value"])


def test_d39_sensitivity_leaves_out_exactly_the_lost_pairs(synthetic):
    _, _, report = synthetic
    lost = {(c, t, SEALED[t][i]) for c, t, i in LOST}
    assert [f["id"] for f in report["sensitivity_d39"]] == [
        "score_without_lost_outcomes",
        "model_score_without_lost_outcomes",
    ]
    for family in report["sensitivity_d39"]:
        assert "Sensitivity check" in family["title"]
        for test in family["tests"]:
            pairs = {(t, lid) for c, t, lid in lost if c in (test["first"], test["second"])}
            assert test["excluded_lost_pairs"] == len(pairs)
            assert test["n_pairs"] == 80 - len(pairs) and test["n_pairs_before_exclusion"] == 80
    sens = _test(_family(report, "score_without_lost_outcomes", "sensitivity_d39"), "C-P1", "B-P1")
    assert sens["excluded_lost_pairs"] == 3
    main = _test(_family(report, "score"), "C-P1", "B-P1")
    assert sens["difference"] != main["difference"]


def test_run_counts_match_the_generated_log(synthetic):
    _, counts, report = synthetic
    keys = ("attempts", "infra_error_attempts", "infra_failures", "usage_pauses")
    keys += ("time_limit", "outcome_lost", "supervisor_stops", "supervisor_stop_not_recorded")
    for cond in CONDITIONS:
        got = report["run_counts"][cond]
        assert {k: got[k] for k in keys} == {k: counts[cond][k] for k in keys}, cond
        assert got["jobs_finished"] == 80 and got["jobs_unfinished"] == 0
    assert report["run_counts"]["B-P3"]["infra_failures"] == 1


def test_infra_failure_counts_as_failure_with_score_zero(synthetic):
    _, _, report = synthetic
    task = report["per_task"]["B-P3"]["classify_objects"]
    assert task["n"] == 10


def test_usage_and_effort_descriptives(synthetic):
    rows, _, report = synthetic
    use = report["robot_model_use"]
    assert set(use) == {c for c in CONDITIONS if ARMS[c] == "planner_plus_model"}
    assert use["C-P3"]["share_zero_calls"] == 1.0
    assert use["C-P2"]["chunks"]["missing"] == 3
    assert use["C-P5"]["memory_restarts"]["missing"] == 1
    c1 = [
        r["robot_model_calls"] for r in rows if r["condition"] == "C-P1" and r["status"] == "done"
    ]
    assert use["C-P1"]["calls"]["mean"] == pytest.approx(np.mean(c1))
    assert use["C-P1"]["share_zero_calls"] == pytest.approx(np.mean([c == 0 for c in c1]))
    effort = report["planner_effort"]
    assert "A" not in effort and len(effort) == 10
    assert effort["C-P1"]["agent_minutes"]["missing"] == 2  # the two lost outcomes
    assert effort["B-P3"]["wall_minutes"]["missing"] == 1  # the final infra failure
    assert effort["B-P1"]["tool_calls"]["missing"] == 8  # layout index 9 of each task


def test_arm_a_check(synthetic):
    _, _, report = synthetic
    check = report["arm_a_check"]
    low, high = wilson_interval(check["successes"], 80)
    assert (check["wilson_low"], check["wilson_high"]) == (low, high)
    assert check["leaderboard_inside"] == (low <= 0.3225 <= high)
    assert "stop and find the cause" in check["rule"]


def test_arm_a_check_two_ways(synthetic):
    rows, _, report = synthetic
    check = report["arm_a_check"]
    alt = check["without_infra_failures"]
    # (a) keeps the job that ended as an infrastructure failure, as a failure; (b) leaves it out.
    assert check["n"] == 80 and alt["n"] == 79 and alt["left_out"] == 1
    assert alt["successes"] == check["successes"]
    low, high = wilson_interval(alt["successes"], 79)
    assert (alt["wilson_low"], alt["wilson_high"]) == (low, high)
    assert alt["leaderboard_inside"] == (low <= 0.3225 <= high)
    # The verdict follows (a) only.
    assert check["verdict"].startswith("(a)")
    assert ("inside" in check["verdict"]) == check["leaderboard_inside"]
    text = render_markdown(report)
    assert (
        "(a) All final episodes" in text and "(b) Context only, not used for the stop rule" in text
    )
    assert "leave unstable episodes out (A8)" in text


def test_arm_a_verdict_ignores_the_context_count():
    # 26 of 80 succeed and 30 jobs end as infrastructure failures: (a) 26/80 = 32.5%, Wilson
    # [23.2%, 43.4%], contains 32.25%; (b) 26/50 = 52%, Wilson [38.5%, 65.2%], does not.
    # The verdict follows (a).
    rows = []
    for i, task in enumerate(t for t in CFG["tasks"] for _ in range(10)):
        lid = i % 10
        if i < 30:
            for a in (1, 2, 3):
                last = {"success": False, "score": 0.0, "failure_label": "other"}
                rows.append(_row("A", task, lid, a, "infra_error", **(last if a == 3 else {})))
        else:
            rows.append(_row("A", task, lid, 1, "done", success=i < 56, score=50.0))
    check = build_report(rows, CFG)["arm_a_check"]
    assert check["successes"] == 26 and check["leaderboard_inside"]
    assert check["without_infra_failures"]["n"] == 50
    assert not check["without_infra_failures"]["leaderboard_inside"]
    assert "inside the interval: no stop" in check["verdict"]


def test_d43_notes_next_to_c_vs_a_and_c_vs_b(synthetic):
    _, _, report = synthetic
    for family in report["families"] + report["sensitivity_d39"]:
        for t in family["tests"]:
            if t["first"].startswith("C-") and t["second"] == "A":
                assert t["note"] == D43_C_VS_A_NOTE
            elif t["first"].startswith("C-") and t["second"].startswith("B-"):
                assert t["note"] == D43_NOTE
            else:
                assert "note" not in t
    text = render_markdown(report)
    assert "C-P1 vs A §" in text and "C-P3 vs A §" in text and "C-P1 vs B-P1 †" in text
    assert "beats the model alone" in text and "close to zero by construction" in text


def test_partial_pairs_alone_make_the_family_provisional():
    rows, _ = synthetic_log()
    rows = [r for r in rows if not (r["condition"] == "C-P5" and r["task"] == "make_kong")]
    report = build_report(rows, CFG)
    model = _family(report, "model_success")
    assert model["tests_run"] == 9 and model["provisional"] and not model["complete"]
    assert not _family(report, "primary_success")["provisional"]
    text = render_markdown(report)
    section = text[text.index("## Model family: success rate") :]
    section = section[: section.index("## Model family: RoboDojo score")]
    assert "**Provisional family**: 6 of 9 tests are complete (9 ran at all)" in section
    assert "Significant after Holm (provisional)" in section
    table = [line for line in section.splitlines() if line.startswith("| C-")]
    assert len(table) == 9 and all("(provisional)" in line for line in table)
    primary = text[text.index("## Primary family") : text.index("## Secondary family")]
    assert "provisional" not in primary.lower()


def test_robot_model_errors_and_supervisor_stops(synthetic):
    _, counts, report = synthetic
    use = report["robot_model_use"]
    assert use["C-P2"]["errors"]["total"] == 3 and use["C-P2"]["episodes_with_errors"] == 2
    assert use["C-P4"]["errors"]["missing"] == 1 and use["C-P4"]["episodes_with_errors"] == 0
    run = report["run_counts"]
    assert run["B-P4"]["supervisor_stops"] == 1 and run["C-P2"]["supervisor_stops"] == 1
    assert run["B-P5"]["supervisor_stop_not_recorded"] == 80
    assert run["A"]["supervisor_stop_not_recorded"] == 80
    assert run["B-P3"]["supervisor_stop_not_recorded"] == 1  # the final infra failure
    text = render_markdown(report)
    assert "Supervisor backstop stops" in text and "| 0 (1 not recorded) |" in text
    assert "Robot-model errors total / episodes with any" in text and "| 3 / 2 |" in text


def test_partial_and_not_run_comparisons():
    rows, _ = synthetic_log()
    rows = [r for r in rows if r["condition"] != "B-P4"]  # not run yet
    rows = [r for r in rows if not (r["condition"] == "C-P5" and r["task"] == "make_kong")]
    report = build_report(rows, CFG)
    model = _family(report, "model_success")
    stopped = _test(model, "C-P5", "A")
    assert stopped["n_pairs"] == 70 and stopped["status"] == "partial" and stopped["p"] is not None
    assert _test(model, "C-P2", "C-P5")["status"] == "partial"
    missing = _test(model, "C-P4", "B-P4")
    assert missing["status"] == "not run" and missing["not_run"] == ["B-P4"]
    assert missing["p"] is None and missing["p_holm"] is None
    assert model["tests_run"] == 8 and not model["complete"]
    # The missing test counts as p = 1, so the family keeps its planned size of 9.
    ran = [t for t in model["tests"] if t["p"] is not None]
    assert [t["p_holm"] for t in ran] == holm([t["p"] for t in ran] + [1.0])[:8]
    smallest = min(ran, key=lambda t: t["p"])
    assert smallest["p_holm"] == min(1.0, 9 * smallest["p"])  # 9 tests, not 8
    assert _family(report, "primary_success")["complete"]
    text = render_markdown(report)
    assert "not run: B-P4" in text and "partial" in text and "provisional" in text
    assert report["run_counts"]["B-P4"]["jobs_finished"] == 0


def test_markdown_renders_every_family(synthetic):
    _, _, report = synthetic
    text = render_markdown(report)
    for family in report["families"] + report["sensitivity_d39"]:
        assert family["title"] in text
    for heading in (
        "Methods",
        "Run counts",
        "Section 8 sanity check",
        "Per-task results",
        "Robot-model use in arm C",
        "Time and effort",
    ):
        assert heading in text
    assert "play_tic_tac_toe ‡" in text and "D42" in text
    assert "C-P1 vs B-P1 †" in text and "close to zero by construction" in text
    assert "Phipson and Smyth 2010" in text
    json.dumps(report)  # JSON-ready


def test_unfinished_job_is_left_out_and_counted():
    rows, _ = synthetic_log()
    first = next(r for r in rows if r["condition"] == "A")
    rows = [r for r in rows if r["key"] != first["key"]]
    rows.append(_row("A", first["task"], first["layout_id"], 1, "infra_error", error="x"))
    report = build_report(rows, CFG)
    assert report["run_counts"]["A"]["jobs_unfinished"] == 1
    assert report["arm_a_check"]["n"] == 79
    assert _test(_family(report, "primary_success"), "C-P1", "A")["n_pairs"] == 79


# --- The script --------------------------------------------------------------------------------


def _write_log(folder: Path, rows: list[dict]) -> None:
    folder.mkdir(parents=True)
    (folder / "episodes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_script_end_to_end(tmp_path):
    rows, _ = synthetic_log()
    run_dir = tmp_path / "phase1"
    _write_log(run_dir, rows)
    script = ROOT / "scripts/analyze.py"
    subprocess.run([sys.executable, script, "--run-dir", run_dir], check=True, cwd=tmp_path)
    report = json.loads((run_dir / "analysis.json").read_text())
    assert len(report["families"]) == len(FAMILIES)
    assert "# Phase 1 analysis" in (run_dir / "analysis.md").read_text()

    out = tmp_path / "elsewhere"
    subprocess.run([sys.executable, script, "--run-dir", run_dir, "--out", out], check=True)
    assert (out / "analysis.json").read_text() == (run_dir / "analysis.json").read_text()


def test_script_fails_clearly_without_a_log(tmp_path):
    done = subprocess.run(
        [sys.executable, ROOT / "scripts/analyze.py", "--run-dir", tmp_path / "nothing"],
        capture_output=True,
        text=True,
    )
    assert done.returncode != 0 and "no episode log" in done.stderr


def test_rows_of_tasks_outside_the_study_are_left_out():
    row = {
        "key": "A/store_tools_in_toolbox/0",
        "condition": "A",
        "task": "store_tools_in_toolbox",
        "layout_id": 0,
        "status": "done",
        "success": True,
        "score": 1.0,
    }
    report = build_report([row], CFG)
    assert report["log_rows"] == report["rows_of_other_tasks"] == 1
    assert report["run_counts"]["A"]["jobs_finished"] == 0
    assert "1 of tasks not in the config" in render_markdown(report)


def test_a_config_without_arm_a_is_a_clear_error():
    cfg = yaml.safe_load((ROOT / "configs/pilot_opus_5_6.yaml").read_text())
    with pytest.raises(ValueError, match="no arm A"):
        build_report([], cfg)
