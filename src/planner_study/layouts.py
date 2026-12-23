"""Choose the sealed test layouts for each task.

The rule is fixed in docs/analysis_plan.md. Each candidate layout gets a key
SHA-256("<salt>:<task>:<layout_id>"); the layouts with the smallest keys are
sealed. A hash is used instead of a random generator so the choice does not
depend on library versions and anyone can recompute it by hand. Layouts that RoboDojo rejects at
the start (configs/start_check.yaml, amendment A17) are left out first, so each one's place goes
to the layout with the next smallest key.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping

SALT = "robodojo-planner-study-2026-12-10"
N_SEALED = 10


def layout_key(task: str, layout_id: int | str, salt: str = SALT) -> str:
    return hashlib.sha256(f"{salt}:{task}:{layout_id}".encode()).hexdigest()


def sealed_layouts(
    task: str, candidates: Iterable[int | str], n: int = N_SEALED, salt: str = SALT
) -> list[int | str]:
    """Return the n sealed layouts for one task, sorted by layout id."""
    pool = list(dict.fromkeys(candidates))
    if len(pool) < n:
        raise ValueError(f"{task}: only {len(pool)} candidate layouts, need {n}")
    chosen = sorted(pool, key=lambda lid: layout_key(task, lid, salt))[:n]
    return sorted(chosen)


def sealed_set(
    candidates_by_task: Mapping[str, Iterable[int | str]],
    n: int = N_SEALED,
    salt: str = SALT,
    rejected: Mapping[str, Iterable[int | str]] | None = None,
) -> dict[str, list[int | str]]:
    out = {task: set(ids) for task, ids in (rejected or {}).items()}
    return {
        task: sealed_layouts(task, [i for i in ids if i not in out.get(task, ())], n, salt)
        for task, ids in sorted(candidates_by_task.items())
    }


def is_sealed(task: str, layout_id: int | str, sealed: Mapping[str, Iterable[int | str]]) -> bool:
    return int(layout_id) in {int(x) for x in sealed.get(task, ())}
