"""Build the uni-robot-agent command for one planner episode (arms B and C).

Settings that every planner condition must share live in configs/study.yaml under
`planner_run` and are checked here, so a run cannot start without them:

- `include_extra_task_requirements: false` (amendment A4): no per-task hint text in the
  planner prompt. The flag is always passed explicitly, never left to the harness default.
- `vla_review: false`: uni-robot-agent's Hybrid reviewer needs an API key; the study runs on
  plan logins only.
- `skill_writing: false`, `sam3: false`, `depth: false` (amendment A5): packaged skills are
  read-only, no segmentation service, RGB images only.

A machine adds only the options in MACHINE_FLAGS: where services run and how long they may
take to start or stop. Everything else stays as built here or at the harness default,
including the episode time limit and the turn limit (decision D39).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

REQUIRED_PLANNER_RUN = {
    "include_extra_task_requirements": False,
    "vla_review": False,
    "skill_writing": False,
    "sam3": False,
    "depth": False,
}
MACHINE_FLAGS = (
    "provider-url",
    "deploy",
    "cache-dir",
    "env-url",
    "action-model-url",
    "startup-timeout-s",
    "shutdown-timeout-s",
    "setup-timeout-s",
    "log-level",
)
ARM_PROFILE = {"planner_alone": "direct", "planner_plus_model": "hybrid"}


def check_planner_run(settings: Mapping) -> None:
    for key, value in REQUIRED_PLANNER_RUN.items():
        if settings.get(key) is not value:
            raise ValueError(f"planner_run.{key} must be {value} (see docs/decisions.md)")


def planner_command(
    cfg: Mapping,
    condition_id: str,
    task: str,
    layout: Path,
    layout_sha256: str,
    output_dir: Path,
    extra: Sequence[str] = (),
) -> list[str]:
    """Arguments for `uni-robot-agent run`, without the executable.

    `extra` carries machine-specific service options (MACHINE_FLAGS and their values); any
    other option is refused, so a machine cannot change what the planner runs with.
    """
    check_planner_run(cfg["planner_run"])
    condition = next(c for c in cfg["conditions"] if c["id"] == condition_id)
    if condition["arm"] not in ARM_PROFILE:
        raise ValueError(f"{condition_id} is not a planner condition")
    planner = cfg["planners"][condition["planner"]]
    if not planner.get("model"):
        name = condition["planner"]
        raise ValueError(f"planner {name}: model not fixed yet (set after the pilot)")
    for arg in extra:
        flag = arg.split("=")[0].lstrip("-")
        if arg.startswith("-") and flag not in MACHINE_FLAGS:
            raise ValueError(f"--{flag} is fixed by the study and cannot be passed in extra")

    profile = ARM_PROFILE[condition["arm"]]
    args = [
        "run", "--integration", "robodojo",
        "--agent", planner["agent"], "--model", planner["model"],
        "--task", task, "--layout", str(layout), "--layout-sha256", layout_sha256,
        "--action-profile", profile,
        "--no-include-extra-task-requirements",
        "--no-vla-review",
        "--no-skill-writing",
        "--no-sam3",
        "--no-depth",
        "--output-dir", str(output_dir),
    ]  # fmt: skip
    if planner.get("reasoning_effort"):
        args += ["--reasoning-effort", planner["reasoning_effort"]]
    if profile == "hybrid":
        args += [
            "--action-model-binding", cfg["upstream"]["wallx_robodojo_binding"],
            "--action-model-checkpoint-sha256", cfg["upstream"]["wallx_checkpoint_sha256"],
        ]  # fmt: skip
    return args + list(extra)
