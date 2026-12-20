"""Build the uni-robot-agent command for one planner episode (arms B and C).

Settings that every planner condition must share live in configs/study.yaml under
`planner_run` and are checked here, so a run cannot start without them:

- `include_extra_task_requirements: false` (amendment A4): no per-task hint text in the
  planner prompt. The flag is always passed explicitly, never left to the harness default.
- `vla_review: false`: uni-robot-agent's Hybrid reviewer needs an API key; the study runs on
  plan logins only.
- `skill_writing: false`, `sam3: false`, `depth: false` (amendment A5): packaged skills are
  read-only, no segmentation service, RGB images only.

Every episode runs with `--deploy local`: the harness starts its own RoboDojo environment and
supervises the episode, which is what `planner_study.outcomes` reads (decision D48).

A machine adds only the options in MACHINE_FLAGS, each with a value: where services and files
are and how long services may take to start or stop. Everything else stays as built here or at
the harness default, including the episode time limit, the turn limit, the random seed and the
provider retries (decisions D39, D48).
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
# Options of `uni-robot-agent run` at the pinned fork; tests/fork checks the harness accepts them.
MACHINE_FLAGS = (
    "provider-url",
    "action-model-url",
    "cache-dir",
    "runtime-python",
    "native-root",
    "assets-dir",
    "env-gpu",
    "env-port",
    "host",
    "startup-timeout-s",
    "shutdown-timeout-s",
    "log-level",
)
ARM_PROFILE = {"planner_alone": "direct", "planner_plus_model": "hybrid"}


def check_planner_run(settings: Mapping) -> None:
    for key, value in REQUIRED_PLANNER_RUN.items():
        if settings.get(key) is not value:
            raise ValueError(f"planner_run.{key} must be {value} (see docs/decisions.md)")


def check_machine_options(extra: Sequence[str]) -> None:
    words = list(extra)
    while words:
        word = words.pop(0)
        if not word.startswith("--"):
            raise ValueError(f"{word!r} in extra is not a --option")
        flag, has_value, _ = word[2:].partition("=")
        if flag not in MACHINE_FLAGS:
            raise ValueError(f"--{flag} is fixed by the study and cannot be passed in extra")
        if not has_value:
            if not words:
                raise ValueError(f"--{flag} needs a value")
            words.pop(0)  # the value, even if it starts with "-"


def without_provider_url(options: Sequence[str]) -> list[str]:
    """`options` without `--provider-url` and its value."""
    kept, words = [], list(options)
    while words:
        word = words.pop(0)
        if word == "--provider-url":
            del words[:1]  # its value
        elif not word.startswith("--provider-url="):
            kept.append(word)
    return kept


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

    `extra` carries machine-specific options (MACHINE_FLAGS, as `--flag value` or
    `--flag=value`); anything else is refused, so a machine cannot change what the planner runs
    with. A Codex planner never gets `--provider-url` (D67): with it the harness moves
    CODEX_HOME to the run folder and wants an API key, so the ChatGPT plan login is not used.
    """
    check_planner_run(cfg["planner_run"])
    condition = next(c for c in cfg["conditions"] if c["id"] == condition_id)
    if condition["arm"] not in ARM_PROFILE:
        raise ValueError(f"{condition_id} is not a planner condition")
    planner = cfg["planners"][condition["planner"]]
    if not planner.get("model"):
        name = condition["planner"]
        raise ValueError(f"planner {name}: model not fixed yet (set after the pilot)")
    check_machine_options(extra)
    if planner["agent"] == "codex":
        extra = without_provider_url(extra)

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
        "--deploy", "local",
        "--output-dir", str(output_dir),
    ]  # fmt: skip
    if planner.get("reasoning_effort"):
        # The harness refuses --reasoning-effort for Claude Code (D69).
        flag = "--claude-effort" if planner["agent"] == "claude_code" else "--reasoning-effort"
        args += [flag, planner["reasoning_effort"]]
    if profile == "hybrid":
        args += [
            "--action-model-binding", cfg["upstream"]["wallx_robodojo_binding"],
            "--action-model-checkpoint-sha256", cfg["upstream"]["wallx_checkpoint_sha256"],
        ]  # fmt: skip
    return args + list(extra)
