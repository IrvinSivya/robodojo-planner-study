"""The phase 1 statistical analysis, as pre-registered in docs/analysis_plan.md.

Every choice here comes from the plan; the section or amendment is named next to it:

- Pairs (section 6): the same task and layout in both conditions. Only pairs present in both
  conditions are used; nothing is imputed. A comparison with fewer than 80 pairs is marked
  partial (a condition stopped under section 8, or has not run yet).
- Success (section 6): exact two-sided McNemar test on the discordant pairs.
- Score (section 6): two-sided paired sign-flip permutation test of the mean difference.
- Intervals (section 6): paired bootstrap that resamples layouts within each task.
- Multiple tests (section 6, A6): Holm-Bonferroni at alpha 0.05 within each family.
- Lost outcomes (A10, D39): the score families again without pairs that hold a lost outcome.
- Arm A sanity check (section 8): 95% Wilson interval against the leaderboard's 32.25%.
- Descriptions only (sections 5 and 6, A12, D42, D43): per-task results, robot-model use,
  time and effort, and run counts.

The episode log is read with the runner's own rules (`runner.final_results`): the last row of
each finished job counts. A job whose third attempt was also an infrastructure fault counts as a
failure with score 0, labelled other (section 8, D21).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from fractions import Fraction

import numpy as np

from planner_study.runner import final_results, job_state

SEED = 20261210  # section 6: bootstrap and sign-flip seed
N_RESAMPLES = 10_000  # section 6: bootstrap resamples
N_FLIPS = 100_000  # section 6: random sign flips
ALPHA = 0.05  # section 6: Holm-Bonferroni level
LEADERBOARD_SUCCESS = 0.3225  # section 8: WALL-OSS-1.0-lite Long-Horizon, read 2026-12-10
Z95 = 1.959963984540054  # the standard normal's 97.5% point, for a 95% interval
FLIP_CHUNK = 10_000  # sign flips drawn per block, to bound memory
TIE_TOLERANCE = 1e-9  # score points; a flipped mean this close to the observed one counts as tie

# The pre-registered comparisons, written "first vs second"; differences are first minus second.
SECTION6_SUCCESS_PRIMARY = (("C-P1", "A"), ("C-P2", "A"), ("C-P1", "B-P1"), ("C-P2", "B-P2"))
SECTION6_SUCCESS_SECONDARY = (("C-P1", "C-P2"), ("B-P1", "B-P2"))
A6_MODEL = (
    ("C-P3", "A"),
    ("C-P3", "B-P3"),
    ("C-P4", "A"),
    ("C-P4", "B-P4"),
    ("C-P5", "A"),
    ("C-P5", "B-P5"),
    ("C-P3", "C-P1"),
    ("C-P1", "C-P4"),
    ("C-P2", "C-P5"),
)

FAMILIES = (
    {
        "id": "primary_success",
        "title": "Primary family: success rate",
        "metric": "success",
        "plan": "section 6",
        "comparisons": SECTION6_SUCCESS_PRIMARY,
    },
    {
        "id": "secondary_success",
        "title": "Secondary family: success rate",
        "metric": "success",
        "plan": "section 6",
        "comparisons": SECTION6_SUCCESS_SECONDARY,
    },
    {
        "id": "score",
        "title": "Score family: RoboDojo score",
        "metric": "score",
        "plan": "section 6",
        "comparisons": SECTION6_SUCCESS_PRIMARY + SECTION6_SUCCESS_SECONDARY,
    },
    {
        "id": "model_success",
        "title": "Model family: success rate",
        "metric": "success",
        "plan": "amendment A6",
        "comparisons": A6_MODEL,
    },
    {
        "id": "model_score",
        "title": "Model family: RoboDojo score",
        "metric": "score",
        "plan": "amendment A6",
        "comparisons": A6_MODEL,
    },
)

D43_NOTE = (
    "D43: arm C may leave the robot model unused. If the planner rarely calls it, C vs B is "
    "close to zero by construction; see the share of episodes with no robot-model call."
)
D43_C_VS_A_NOTE = (
    "D43: C vs A answers whether a planner with the robot model available beats the model "
    "alone; whether the planner used the model is in the arm C usage table."
)
NOTE_MARKS = {D43_NOTE: "†", D43_C_VS_A_NOTE: "§"}
D42_NOTE = (
    "D42: 9 of the 10 sealed ids (6, 7, 10, 18, 19, 20, 21, 36, 43) share one layout file and "
    "differ only in the seed that picks the opponent's moves; id 62 uses the other file."
)

METHODS = (
    "Pairs (section 6): an episode is paired with the other condition's episode on the same task "
    "and layout id. Only pairs present in both conditions are used; nothing is imputed. A "
    "comparison with fewer than {expected} pairs is marked partial.",
    "Final episodes (section 8, D21): the last attempt of each finished job counts. A job whose "
    "third attempt was also an infrastructure fault counts as a failure with score 0, labelled "
    "other. Usage-limit pauses are not attempts.",
    "Success test (section 6): exact two-sided McNemar test on the discordant pairs, "
    "p = min(1, 2 P(X <= min(b, c))) with X ~ Binomial(b + c, 1/2), computed with exact "
    "fractions; p = 1 when there are no discordant pairs.",
    "Score test (section 6): two-sided paired sign-flip permutation test of the mean score "
    "difference, {flips:,} random flips, seed {seed}, p = (1 + #{{|T*| >= |T|}}) / (1 + N) "
    "(Phipson and Smyth 2010), so p is never below 1/(N + 1).",
    "Intervals (section 6): paired bootstrap of the mean difference (first minus second), "
    "resampling layouts with replacement within each task so every task keeps its size, "
    "{boot:,} resamples, seed {seed}, 95% percentile interval. Each comparison starts its own "
    "random generator from the seed, so its result does not depend on which others ran.",
    "Multiple tests (section 6, A6): Holm-Bonferroni within each family at alpha = {alpha}; "
    "adjusted p-values are shown for every test. A test that cannot run yet counts as p = 1 in "
    "its family, which keeps the others' adjusted p-values conservative. A family with any "
    "test that is partial or not run is marked provisional, significance included.",
    "Lost outcomes (A10, D39): the two score families are repeated without the pairs in which "
    "either episode lost its outcome (time limit reached and no RoboDojo outcome written), with "
    "the same tests and Holm within each family. This is a sensitivity check.",
    "Arm A sanity check (section 8): arm A's success rate with its 95% Wilson interval, against "
    "the leaderboard's 32.25% (read 2026-12-10). The stop rule uses all final episodes; a second "
    "count without infrastructure failures is shown as context (A8).",
    "Descriptions, not tested (sections 5 and 6, A12, D43): per-task results, robot-model use in "
    "arm C, time and effort per planner condition, and run counts per condition.",
)

REQUIRED_NOTES = (
    "Every Claude planner result (P1, P3, P4): the harness runs with a patch that only passes "
    "the Claude plan login token through (section 2 names P1; A6 added P3 and P4 on the same "
    "login; A2).",
    "Every B and C result: forked harness (A2, A8, A9, A13, A16), per-task hints off (A4), run "
    "settings of A5 (packaged skills read-only, no SAM3, RGB only).",
    "Run-to-run variation (A15): the robot model alone, run 5 times on each of two make_kong check "
    "layouts with the same code and settings, succeeded 3 of 5 times on one and 4 of 5 on the "
    "other (D58).",
    "Limits (section 10): one seed, hosted models that change, local results only.",
)


# ---------------------------------------------------------------------------------------------
# Tests and intervals


def mcnemar_exact(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value from the two discordant counts.

    b: pairs where only the first condition succeeded; c: pairs where only the second did.
    Under no difference each discordant pair is a fair coin, so the smaller count is compared
    with Binomial(b + c, 1/2). Exact integer arithmetic avoids summing tiny floats."""
    n = b + c
    if n == 0:
        return 1.0
    tail = Fraction(sum(math.comb(n, k) for k in range(min(b, c) + 1)), 2**n)
    return float(min(Fraction(1), 2 * tail))


def stratified_resample_indices(
    strata: Sequence, n_resamples: int, rng: np.random.Generator
) -> np.ndarray:
    """Bootstrap index rows that resample positions within each stratum (task).

    Returns an array of shape (n_resamples, n). Each stratum's positions are drawn with
    replacement only from that stratum, so every resample keeps each task's size. Strata are
    taken in order of first appearance, so the result depends only on the order of the pairs."""
    strata = np.asarray(strata)
    blocks = []
    for stratum in dict.fromkeys(strata.tolist()):
        where = np.flatnonzero(strata == stratum)
        blocks.append(where[rng.integers(0, where.size, size=(n_resamples, where.size))])
    return np.concatenate(blocks, axis=1)


def paired_bootstrap_ci(
    diffs: Sequence[float],
    strata: Sequence,
    n_resamples: int = N_RESAMPLES,
    seed: int = SEED,
    level: float = 0.95,
) -> tuple[float, float] | None:
    """Percentile interval for the mean paired difference, resampling within each task.

    `diffs` are per-pair differences (first minus second) and `strata` each pair's task. A fresh
    generator is started from `seed`, so the same pairs always give the same resamples, for
    success and score alike. Returns None when there are no pairs."""
    d = np.asarray(diffs, dtype=float)
    if d.size == 0:
        return None
    index = stratified_resample_indices(strata, n_resamples, np.random.default_rng(seed))
    means = d[index].mean(axis=1)
    tail = 100 * (1 - level) / 2
    low, high = np.percentile(means, [tail, 100 - tail])
    return float(low), float(high)


def sign_flip_test(
    diffs: Sequence[float], n_flips: int = N_FLIPS, seed: int = SEED, chunk: int = FLIP_CHUNK
) -> float:
    """Two-sided paired sign-flip permutation p-value for the mean difference.

    Under no difference each pair's difference is as likely to have either sign. Random sign
    patterns give the null distribution of the mean; p = (1 + hits) / (1 + N), where hits counts
    flipped means at least as far from zero as the observed one (Phipson and Smyth 2010). A tiny
    tolerance keeps float error from turning a tie into a miss. Flips are drawn in blocks of
    `chunk` to bound memory."""
    d = np.asarray(diffs, dtype=float)
    if d.size == 0:
        return 1.0
    observed = abs(d.mean())
    rng = np.random.default_rng(seed)
    hits = 0
    for start in range(0, n_flips, chunk):
        size = min(chunk, n_flips - start)
        signs = rng.integers(0, 2, size=(size, d.size)) * 2.0 - 1.0
        flipped = np.abs(signs @ d) / d.size
        hits += int(np.count_nonzero(flipped >= observed - TIE_TOLERANCE))
    return (1 + hits) / (1 + n_flips)


def holm(pvalues: Sequence[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values, in the order given.

    Sort ascending, multiply the k-th smallest (k from 0) by (m - k), carry the running
    maximum so adjusted values never decrease, and cap at 1."""
    m = len(pvalues)
    adjusted = [0.0] * m
    running = 0.0
    for rank, i in enumerate(sorted(range(m), key=lambda i: pvalues[i])):
        running = max(running, min(1.0, (m - rank) * pvalues[i]))
        adjusted[i] = running
    return adjusted


def wilson_interval(successes: int, n: int, z: float = Z95) -> tuple[float, float] | None:
    """Wilson score interval for a proportion (95% with the default z). None when n is 0."""
    if n == 0:
        return None
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


# ---------------------------------------------------------------------------------------------
# From the log to pairs


def final_by_condition(rows: Iterable[dict], conditions: Sequence[str]) -> dict[str, dict]:
    """Per condition: {(task, layout_id): final row}, using the runner's rules."""
    out: dict[str, dict] = {c: {} for c in conditions}
    for row in final_results(list(rows)).values():
        if row["condition"] in out:
            out[row["condition"]][(row["task"], int(row["layout_id"]))] = row
    return out


def _lost(row: Mapping) -> bool:
    return bool(row.get("outcome_lost"))


def compare(
    first: str,
    second: str,
    metric: str,
    finals: Mapping[str, Mapping],
    task_order: Sequence[str],
    expected: int,
    drop_lost: bool = False,
) -> dict:
    """One paired comparison: sizes, both sides, difference with interval, raw p-value.

    Success values are percentages and the difference is in percentage points; scores are on
    the 0-100 scale. With `drop_lost`, pairs where either episode lost its outcome are left out
    (D39)."""
    a, b = finals.get(first, {}), finals.get(second, {})
    rank = {task: i for i, task in enumerate(task_order)}
    keys = sorted(a.keys() & b.keys(), key=lambda k: (rank.get(k[0], len(rank)), k[0], k[1]))
    out: dict = {"first": first, "second": second, "metric": metric}
    out["n_pairs_before_exclusion" if drop_lost else "n_pairs"] = len(keys)
    out["status"] = "partial" if len(keys) < expected else "complete"
    if drop_lost:
        kept = [k for k in keys if not (_lost(a[k]) or _lost(b[k]))]
        out["excluded_lost_pairs"] = len(keys) - len(kept)
        out["n_pairs"] = len(kept)
        keys = kept
    not_run = [c for c, rows in ((first, a), (second, b)) if not rows]
    if not_run:
        out["status"] = "not run"
        out["not_run"] = not_run
    if first.startswith("C-") and second.startswith("B-"):
        out["note"] = D43_NOTE
    if first.startswith("C-") and second == "A":
        out["note"] = D43_C_VS_A_NOTE
    stats = dict.fromkeys(
        ("first_value", "second_value", "difference", "ci_low", "ci_high", "p"), None
    )
    if not keys:
        return out | stats

    if metric == "success":
        x = np.array([bool(a[k].get("success")) for k in keys], dtype=float)
        y = np.array([bool(b[k].get("success")) for k in keys], dtype=float)
        first_only = int(np.sum((x == 1) & (y == 0)))
        second_only = int(np.sum((x == 0) & (y == 1)))
        p, scale, test = mcnemar_exact(first_only, second_only), 100.0, "McNemar exact"
        out["discordant"] = {"first_only": first_only, "second_only": second_only}
    else:
        x = np.array([float(a[k]["score"]) for k in keys])
        y = np.array([float(b[k]["score"]) for k in keys])
        p, scale, test = sign_flip_test(x - y), 1.0, "sign-flip permutation"
    low, high = paired_bootstrap_ci(x - y, [k[0] for k in keys])
    stats = {
        "first_value": scale * float(x.mean()),
        "second_value": scale * float(y.mean()),
        "difference": scale * float((x - y).mean()),
        "ci_low": scale * low,
        "ci_high": scale * high,
        "p": p,
    }
    return out | stats | {"test": test}


def run_family(
    family: Mapping,
    finals: Mapping[str, Mapping],
    task_order: Sequence[str],
    expected: int,
    drop_lost: bool = False,
) -> dict:
    """All tests of one family, with Holm-adjusted p-values within the family."""
    tests = [
        compare(first, second, family["metric"], finals, task_order, expected, drop_lost)
        for first, second in family["comparisons"]
    ]
    adjusted = holm([1.0 if t["p"] is None else t["p"] for t in tests])
    for test, p_holm in zip(tests, adjusted, strict=True):
        test["p_holm"] = None if test["p"] is None else p_holm
        test["holm_reject"] = None if test["p"] is None else p_holm <= ALPHA
    out = {key: family[key] for key in ("id", "title", "metric", "plan")}
    out["comparisons"] = [list(pair) for pair in family["comparisons"]]
    out["tests_run"] = sum(t["p"] is not None for t in tests)
    out["complete"] = all(t["status"] == "complete" for t in tests)
    out["provisional"] = not out["complete"]  # Holm p and significance may still change
    if drop_lost:
        out["id"] += "_without_lost_outcomes"
        out["title"] = f"Sensitivity check (D39): {family['title']}, without lost outcomes"
        out["excluded_lost_pairs"] = sum(t["excluded_lost_pairs"] for t in tests)
    return out | {"tests": tests}


# ---------------------------------------------------------------------------------------------
# Descriptions


def _summary(values: Iterable) -> dict:
    """Mean, median and total of the values present; how many are missing (None)."""
    values = list(values)
    present = [float(v) for v in values if v is not None]
    if not present:
        return {"n": 0, "missing": len(values), "mean": None, "median": None, "total": None}
    return {
        "n": len(present),
        "missing": len(values) - len(present),
        "mean": float(np.mean(present)),
        "median": float(np.median(present)),
        "total": float(np.sum(present)),
    }


def _leaderboard_check(rows: Sequence[Mapping]) -> dict:
    """Arm A's success rate, its 95% Wilson interval, and whether 32.25% lies inside."""
    n, successes = len(rows), sum(bool(r.get("success")) for r in rows)
    low, high = wilson_interval(successes, n) or (None, None)
    return {
        "n": n,
        "successes": successes,
        "success_rate": successes / n if n else None,
        "wilson_low": low,
        "wilson_high": high,
        "leaderboard_inside": None if n == 0 else low <= LEADERBOARD_SUCCESS <= high,
    }


def arm_a_check(finals: Mapping[str, Mapping], expected: int, condition: str = "A") -> dict:
    """Section 8: is the leaderboard's 32.25% inside our arm A Wilson interval?

    Counted two ways. (a) All final episodes, a job ended by infrastructure failures counting
    as a failure: the stop rule applies to this one, as section 8 says. (b) Without the jobs
    that ended as infrastructure failures, as RoboDojo's own count and the leaderboard leave
    unstable episodes out (A8): shown as context only."""
    rows = list(finals.get(condition, {}).values())
    kept = [r for r in rows if r.get("status") != "infra_error"]
    out = {
        "condition": condition,
        "expected": expected,
        **_leaderboard_check(rows),
        "leaderboard_success": LEADERBOARD_SUCCESS,
        "without_infra_failures": _leaderboard_check(kept) | {"left_out": len(rows) - len(kept)},
        "rule": (
            "Section 8: if 32.25% (leaderboard, read 2026-12-10) lies outside the 95% Wilson "
            "interval of arm A's success rate after its 80 episodes, stop and find the cause "
            "before running B and C; the cause and fix are reported. The leaderboard figure "
            "probably covers all three layout sets and predates RoboDojo Verified (A8), so only "
            "a large gap is a warning sign. The rule is applied to (a), all final episodes with "
            "infrastructure failures counted as failures, as section 8 says. (b) leaves out jobs "
            "that ended as infrastructure failures, as RoboDojo's own count and the leaderboard "
            "leave unstable episodes out (A8); it is context only and does not trigger a stop."
        ),
    }
    n = out["n"]
    if n == 0:
        out["verdict"] = "Arm A has not run yet."
    elif out["leaderboard_inside"]:
        out["verdict"] = "(a): 32.25% lies inside the interval: no stop under section 8."
    else:
        out["verdict"] = (
            "(a): 32.25% lies outside the interval: section 8 says stop and find the cause "
            "before running B and C."
        )
    if 0 < n < expected:
        out["verdict"] += f" Provisional: arm A has {n} of {expected} episodes."
    return out


def per_task(finals: Mapping[str, Mapping], tasks: Sequence[str]) -> dict:
    """Success rate, mean score and n per condition and task, plus all tasks together."""

    def describe(rows: list) -> dict:
        n = len(rows)
        successes = sum(bool(r.get("success")) for r in rows)
        return {
            "n": n,
            "successes": successes,
            "success_rate": successes / n if n else None,
            "mean_score": float(np.mean([r["score"] for r in rows])) if n else None,
        }

    out = {}
    for condition, rows in finals.items():
        by_task = {t: describe([r for (task, _), r in rows.items() if task == t]) for t in tasks}
        out[condition] = by_task | {"all": describe(list(rows.values()))}
    return out


def robot_model_use(finals: Mapping[str, Mapping], conditions: Sequence[str]) -> dict:
    """A12 and D43: how much each arm C condition used the robot model."""
    out = {}
    for condition in conditions:
        rows = list(finals.get(condition, {}).values())
        calls = [r.get("robot_model_calls") for r in rows]
        known = [c for c in calls if c is not None]
        out[condition] = {
            "episodes": len(rows),
            "share_zero_calls": sum(c == 0 for c in known) / len(known) if known else None,
            "calls": _summary(calls),
            "chunks": _summary(r.get("robot_model_chunks") for r in rows),
            "memory_restarts": _summary(r.get("memory_restarts") for r in rows),
            "errors": _summary(r.get("robot_model_errors") for r in rows),
            "episodes_with_errors": sum(bool(r.get("robot_model_errors")) for r in rows),
        }
    return out


EFFORT_FIELDS = ("agent_minutes", "wall_minutes", "planner_turns", "tool_calls")


def planner_effort(finals: Mapping[str, Mapping], conditions: Sequence[str]) -> dict:
    """Section 5 and A12: minutes, turns and tool calls per planner condition."""
    return {
        c: {f: _summary(r.get(f) for r in finals.get(c, {}).values()) for f in EFFORT_FIELDS}
        for c in conditions
    }


def _supervisor_stopped(row: Mapping) -> bool:
    """The supervisor's backstop ended the episode (D45, D47): its state is episode_timeout."""
    return row.get("supervisor_state") == "episode_timeout"


def run_counts(rows: Sequence[dict], conditions: Sequence[str], expected: int) -> dict:
    """Section 8 and A10: attempts, faults, pauses and abnormal endings per condition.

    Time limits, lost outcomes and supervisor stops are counted on final episodes. A row without
    `supervisor_state` has it not recorded."""
    final = final_results(list(rows))
    state = job_state(list(rows))
    out = {}
    for c in conditions:
        mine = [r for r in rows if r["condition"] == c]
        ends = [r for r in final.values() if r["condition"] == c]
        out[c] = {
            "jobs_finished": len(ends),
            "jobs_expected": expected,
            "jobs_unfinished": sum(not state[k]["finished"] for k in {r["key"] for r in mine}),
            "attempts": sum(r["status"] != "usage_pause" for r in mine),
            "infra_error_attempts": sum(r["status"] == "infra_error" for r in mine),
            "infra_failures": sum(r["status"] == "infra_error" for r in ends),
            "usage_pauses": sum(r["status"] == "usage_pause" for r in mine),
            "time_limit": sum(bool(r.get("time_limit")) for r in ends),
            "outcome_lost": sum(_lost(r) for r in ends),
            "supervisor_stops": sum(_supervisor_stopped(r) for r in ends),
            "supervisor_stop_not_recorded": sum(r.get("supervisor_state") is None for r in ends),
        }
    return out


# ---------------------------------------------------------------------------------------------
# The report


def build_report(rows: Sequence[dict], cfg: Mapping) -> dict:
    """The whole analysis as a JSON-ready dict. `rows` is the full episode log (every attempt),
    `cfg` is configs/study.yaml."""
    conditions = [c["id"] for c in cfg["conditions"]]
    arms = {c["id"]: c["arm"] for c in cfg["conditions"]}
    tasks = list(cfg["tasks"])
    expected = len(tasks) * int(cfg["layouts_per_task"])
    log_rows = len(rows)
    rows = [r for r in rows if r.get("task") in tasks]
    finals = final_by_condition(rows, conditions)
    planners = [c for c in conditions if arms[c] != "model_alone"]
    arm_c = [c for c in conditions if arms[c] == "planner_plus_model"]
    arm_a = next((c for c in conditions if arms[c] == "model_alone"), None)
    if arm_a is None:
        raise ValueError("the config has no arm A (model_alone), which every comparison needs")
    score_families = [f for f in FAMILIES if f["metric"] == "score"]
    return {
        "plan": "docs/analysis_plan.md",
        "methods": [
            m.format(expected=expected, flips=N_FLIPS, boot=N_RESAMPLES, seed=SEED, alpha=ALPHA)
            for m in METHODS
        ],
        "required_notes": list(REQUIRED_NOTES),
        "settings": {
            "seed": SEED,
            "bootstrap_resamples": N_RESAMPLES,
            "sign_flips": N_FLIPS,
            "alpha": ALPHA,
            "expected_pairs": expected,
        },
        "log_rows": log_rows,
        "rows_of_other_tasks": log_rows - len(rows),
        "rows_of_other_conditions": sum(r.get("condition") not in arms for r in rows),
        "conditions": [
            {"id": c["id"], "arm": c["arm"], "planner": c.get("planner")} for c in cfg["conditions"]
        ],
        "run_counts": run_counts(rows, conditions, expected),
        "arm_a_check": arm_a_check(finals, expected, arm_a),
        "families": [run_family(f, finals, tasks, expected) for f in FAMILIES],
        "sensitivity_d39": [
            run_family(f, finals, tasks, expected, drop_lost=True) for f in score_families
        ],
        "per_task": per_task(finals, tasks),
        "per_task_notes": {"play_tic_tac_toe": D42_NOTE},
        "robot_model_use": robot_model_use(finals, arm_c),
        "planner_effort": planner_effort(finals, planners),
    }


# ---------------------------------------------------------------------------------------------
# Markdown


def _num(x, digits: int = 1) -> str:
    return "-" if x is None else f"{x:.{digits}f}"


def _signed(x, digits: int = 1) -> str:
    return "-" if x is None else f"{x:+.{digits}f}"


def _p(x) -> str:
    if x is None:
        return "-"
    return "<0.0001" if x < 0.00005 else f"{x:.4f}"


def _pct(x) -> str:
    return "-" if x is None else f"{100 * x:.1f}%"


def _table(header: Sequence[str], body: Iterable[Sequence]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(str(cell) for cell in row) + " |" for row in body]


def _status(test: Mapping) -> str:
    if test["status"] == "not run":
        return "not run: " + ", ".join(test["not_run"])
    return test["status"]


def _family_lines(family: Mapping) -> list[str]:
    success = family["metric"] == "success"
    unit = " pts" if success else ""
    value = (lambda v: "-" if v is None else f"{v:.1f}%") if success else _num
    lines = [f"## {family['title']}", "", f"Plan: {family['plan']}. "]
    lines[-1] += (
        "Values are success rates; the difference is in percentage points."
        if success
        else "Values are mean RoboDojo scores (0-100); the difference is in score points."
    )
    if "excluded_lost_pairs" in family:
        lines[-1] += f" Pairs left out for a lost outcome: {family['excluded_lost_pairs']} in all."
    if family["provisional"]:
        complete = sum(t["status"] == "complete" for t in family["tests"])
        lines[-1] += (
            f" **Provisional family**: {complete} of {len(family['tests'])} tests are complete "
            f"({family['tests_run']} ran at all); Holm p and significance may still change."
        )
    header = ["Comparison", "Pairs", "First", "Second", "Difference [95% CI]", "p", "Holm p"]
    header += [
        "Significant after Holm" + (" (provisional)" if family["provisional"] else ""),
        "Status",
    ]
    if "excluded_lost_pairs" in family:
        header.insert(2, "Left out")
    body, notes = [], {}
    for t in family["tests"]:
        name = f"{t['first']} vs {t['second']}"
        if "note" in t:
            notes[t["note"]] = NOTE_MARKS[t["note"]]
            name += f" {notes[t['note']]}"
        diff = "-"
        if t["difference"] is not None:
            diff = f"{_signed(t['difference'])}{unit} [{_signed(t['ci_low'])}, "
            diff += f"{_signed(t['ci_high'])}]"
        reject = "-" if t["holm_reject"] is None else ("yes" if t["holm_reject"] else "no")
        if family["provisional"] and t["holm_reject"] is not None:
            reject += " (provisional)"
        row = [name, t["n_pairs"], value(t["first_value"]), value(t["second_value"]), diff]
        row += [_p(t["p"]), _p(t["p_holm"]), reject, _status(t)]
        if "excluded_lost_pairs" in family:
            row.insert(2, t["excluded_lost_pairs"])
        body.append(row)
    lines += [""] + _table(header, body)
    for note, mark in notes.items():
        lines += ["", f"{mark} {note}"]
    return lines + [""]


def render_markdown(report: Mapping) -> str:
    """The report as readable markdown tables."""
    expected = report["settings"]["expected_pairs"]
    conditions = [c["id"] for c in report["conditions"]]
    lines = [
        "# Phase 1 analysis",
        "",
        f"Pre-registered in `{report['plan']}`. Log rows read: {report['log_rows']}"
        + (
            f" ({report['rows_of_other_conditions']} of conditions not in the config, ignored)"
            if report["rows_of_other_conditions"]
            else ""
        )
        + (
            f" ({report['rows_of_other_tasks']} of tasks not in the config, ignored)"
            if report["rows_of_other_tasks"]
            else ""
        )
        + ".",
        "",
        "## Methods",
        "",
        *[f"- {m}" for m in report["methods"]],
        "",
        "Marks: **partial** = fewer than "
        f"{expected} pairs; **not run** = a condition has no finished episode yet; "
        "**Significant after Holm** = the Holm-adjusted p is at most 0.05.",
        "",
        "## Notes required next to the results",
        "",
        *[f"- {n}" for n in report["required_notes"]],
        "",
        "## Run counts per condition (section 8, A10)",
        "",
    ]
    counts = report["run_counts"]
    header = ["Condition", "Finished jobs", "Unfinished", "Attempts", "Infra-error attempts"]
    header += ["Infra failures (other)", "Usage pauses", "Time limit", "Outcome lost"]
    header += ["Supervisor backstop stops"]

    def stops(k: Mapping) -> str:
        missing = k["supervisor_stop_not_recorded"]
        if missing == k["jobs_finished"]:
            return "not recorded" if missing else "-"
        return f"{k['supervisor_stops']}" + (f" ({missing} not recorded)" if missing else "")

    lines += _table(
        header,
        (
            [c, f"{k['jobs_finished']}/{k['jobs_expected']}", k["jobs_unfinished"], k["attempts"]]
            + [k["infra_error_attempts"], k["infra_failures"], k["usage_pauses"]]
            + [k["time_limit"], k["outcome_lost"], stops(k)]
            for c, k in counts.items()
        ),
    )

    check = report["arm_a_check"]
    lines += ["", "## Section 8 sanity check: arm A against the leaderboard", ""]
    if check["n"]:
        alt = check["without_infra_failures"]

        def line(c: Mapping) -> str:
            inside = "inside" if c["leaderboard_inside"] else "outside"
            if c["n"] == 0:
                return "no episodes"
            return (
                f"{c['successes']}/{c['n']} = {_pct(c['success_rate'])}, 95% Wilson interval "
                f"[{_pct(c['wilson_low'])}, {_pct(c['wilson_high'])}]; 32.25% lies {inside}"
            )

        lines += [
            f"Leaderboard success: {100 * check['leaderboard_success']:.2f}%.",
            "",
            f"- (a) All final episodes, infrastructure failures counted as failures (the stop "
            f"rule applies to this one): {line(check)}.",
            f"- (b) Context only, not used for the stop rule: without the {alt['left_out']} "
            f"job{'' if alt['left_out'] == 1 else 's'} that ended as infrastructure "
            f"failures, as RoboDojo's own count and the leaderboard leave unstable episodes "
            f"out (A8): {line(alt)}.",
            "",
        ]
    lines += [
        f"**{check['verdict']}**",
        "",
        f"Rule: {check['rule']}",
        "",
    ]

    for family in report["families"]:
        lines += _family_lines(family)
    lines += [
        "## Sensitivity check (D39): score families without lost outcomes",
        "",
        "Not a replacement for the results above: the same score tests, leaving out every pair in "
        "which either episode reached the time limit without a RoboDojo outcome.",
        "",
    ]
    for family in report["sensitivity_d39"]:
        lines += ["#" + line if line.startswith("## ") else line for line in _family_lines(family)]

    lines += ["## Per-task results (description only, no tests; section 6)", ""]
    table = report["per_task"]
    tasks = [t for t in next(iter(table.values())) if t != "all"] if table else []
    notes = report["per_task_notes"]

    def label(task: str) -> str:
        return f"{task} ‡" if task in notes else task

    lines += ["Successes / episodes:", ""]
    lines += _table(
        ["Task", *conditions],
        (
            [label(t) if t != "all" else "**All tasks**"]
            + [f"{table[c][t]['successes']}/{table[c][t]['n']}" for c in conditions]
            for t in [*tasks, "all"]
        ),
    )
    lines += ["", "Mean RoboDojo score:", ""]
    lines += _table(
        ["Task", *conditions],
        (
            [label(t) if t != "all" else "**All tasks**"]
            + [_num(table[c][t]["mean_score"]) for c in conditions]
            for t in [*tasks, "all"]
        ),
    )
    lines += [""] + [f"‡ {task}: {note}" for task, note in notes.items()] + [""]

    lines += ["## Robot-model use in arm C (A12, D43; description only)", ""]
    header = ["Condition", "Episodes", "No robot-model call", "Calls mean / median"]
    header += [
        "Chunks mean / median",
        "Memory restarts total / mean",
        "Robot-model errors total / episodes with any",
        "Missing calls/chunks/restarts/errors",
    ]
    use = report["robot_model_use"]

    def mean_median(s: Mapping) -> str:
        return f"{_num(s['mean'])} / {_num(s['median'])}"

    def use_row(condition: str, u: Mapping) -> list:
        restarts = u["memory_restarts"]
        fields = ("calls", "chunks", "memory_restarts", "errors")
        missing = "/".join(str(u[f]["missing"]) for f in fields)
        return [
            condition,
            u["episodes"],
            _pct(u["share_zero_calls"]),
            mean_median(u["calls"]),
            mean_median(u["chunks"]),
            f"{_num(restarts['total'], 0)} / {_num(restarts['mean'])}",
            f"{_num(u['errors']['total'], 0)} / {u['episodes_with_errors']}",
            missing,
        ]

    lines += _table(header, (use_row(c, u) for c, u in use.items()))
    lines += ["", f"{D43_NOTE} No test is run on the episodes that called the model (A12).", ""]

    lines += ["## Time and effort per planner condition (section 5, A12; description only)", ""]
    effort = report["planner_effort"]
    header = ["Condition", "Agent minutes mean / median", "Wall minutes mean / median"]
    header += ["Planner turns mean / median", "Tool calls mean / median", "Missing a/w/t/c"]
    lines += _table(
        header,
        (
            [c, *(mean_median(e[f]) for f in EFFORT_FIELDS)]
            + ["/".join(str(e[f]["missing"]) for f in EFFORT_FIELDS)]
            for c, e in effort.items()
        ),
    )
    return "\n".join(lines) + "\n"
