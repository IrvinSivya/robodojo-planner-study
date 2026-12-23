"""Machine settings, the shared WALL-OSS setup and process helpers used by the executors.

A machine file says where things are on the GPU machine; it never changes what an episode
runs with. `configs/machine.example.yaml` documents every key:

  assets_dir   RoboDojo's Assets folder at the pinned asset revision (required)
  day1_check   true only for day-1 checks: allows limits below the study's defaults
  wallx        the WALL-OSS setup arms A and C share (WALLX_KEYS)
  model_alone  arm A's own settings (executors/model_alone.py)
  planner      arms B and C settings (executors/planner.py)

Arms A and C serve the same checked model: RoboDojo, XPolicyLab and wall-x checkouts at the
commits pinned in configs/study.yaml (`upstream`), with clean trees, and the checkpoint whose
SHA-256 study.yaml pins. `wallx_setup` checks this once per process.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from planner_study.runner import ConfigError

# Fixed by the study: RoboDojo's layout set (sealed_layouts.yaml) and WallX's documented launch.
BENCHMARK = "RoboDojo"
POLICY = "WallX"
ENV_CFG = "arx_x5"
ACTION_TYPE = "ee"
SEED = 0
CKPT_LABEL = "wall-oss-1.0-lite-robodojo"  # only a label: names RoboDojo's result folder

WALLX_KEYS = {
    "robodojo_root": True,  # RoboDojo checkout; XPolicyLab inside it; Assets -> assets_dir
    "policy_env": True,  # conda env of the WallX policy server
    "wallx_checkpoint": True,  # checkpoint folder holding model.safetensors (WALLX_CHECKPOINT)
    "wallx_repo": True,  # wall-x checkout (WALLX_REPO)
    "policy_gpu": False,  # GPU id of the WallX server, default 0
}  # key -> required
SECTION_KEYS = {
    "wallx": set(WALLX_KEYS),
    "model_alone": {"eval_env", "env_gpu", "timeout_s"},
    "planner": {
        "harness", "options", "bridge_python", "bridge_port", "bridge_start_timeout_s",
        "server_start_timeout_s", "harness_guard_s", "stop_grace_s", "usage_limit_wait_s",
    },
}  # fmt: skip
STOP_GRACE_S = 120  # time a process group gets after SIGTERM before SIGKILL

# Inherited variables refused because they change what runs (names only are reported):
# - the WallX server's training config (XPolicyLab policy/WallX/setup_eval_policy_server.sh) or
#   other Python modules first in the path;
WALLX_ENV = ("WALLX_TRAIN_CONFIG", "PYTHONPATH")
# - RoboDojo's own settings, such as ROBODOJO_USD_ASSET_PREFIX (env/global_configs.py:18) and
#   ROBODOJO_MAX_BASH_RETRIES (scripts/eval_policy.sh), in every arm;
ROBODOJO_PREFIXES = ("ROBODOJO_",)
# - the GPU choice, which goes through the machine file.
GPU_ENV = ("CUDA_VISIBLE_DEVICES",)
LOCAL_HOSTS = ("127.0.0.1", "localhost")

killpg = os.killpg  # tests replace this, so no test can signal a real process group


@dataclass(frozen=True)
class Machine:
    assets_dir: Path  # RoboDojo's Assets folder at the pinned asset revision
    wallx: Mapping = field(default_factory=dict)  # WALL-OSS setup shared by arms A and C
    model_alone: Mapping = field(default_factory=dict)  # arm A section (executors/model_alone.py)
    planner: Mapping = field(default_factory=dict)  # arms B and C section (executors/planner.py)
    day1_check: bool = False  # day-1 checks only: limits below the study's defaults allowed

    @classmethod
    def load(cls, path: str | Path) -> Machine:
        data = yaml.safe_load(Path(path).read_text()) or {}
        if "assets_dir" not in data:
            raise ConfigError(f"{path}: assets_dir is required")
        if unknown := set(data) - {"assets_dir", "day1_check", *SECTION_KEYS}:
            raise ConfigError(f"{path}: unknown keys {sorted(unknown)}")
        for section, keys in SECTION_KEYS.items():
            if unknown := set(data.get(section) or {}) - keys:
                raise ConfigError(f"{path}: unknown keys in {section}: {sorted(unknown)}")
        if not isinstance(data.get("day1_check", False), bool):
            raise ConfigError(f"{path}: day1_check must be true or false")
        return cls(
            assets_dir=Path(data["assets_dir"]),
            wallx=data.get("wallx") or {},
            model_alone=data.get("model_alone") or {},
            planner=data.get("planner") or {},
            day1_check=data.get("day1_check", False),
        )


def layout_file(assets_dir: Path, sealed: Mapping, task: str, layout_id: int) -> tuple[Path, str]:
    """The sealed layout's file and SHA-256, after checking the file on disk matches it.

    `sealed` is configs/sealed_layouts.yaml as loaded. A missing or changed file, or a layout
    that is not sealed, is a setup error (decision D47): it stops the run.
    """
    if layout_id not in sealed["layouts"].get(task, ()):
        raise ConfigError(f"{task} layout {layout_id} is not a sealed layout")
    expected = sealed["sha256"][task][layout_id]
    relative = Path(*Path(sealed["layout_set"]).parts[1:])  # layout_set starts with "Assets/"
    path = assets_dir / relative / f"{task}_{layout_id}.json"
    name = f"assets_dir/{relative / path.name}"
    if not path.is_file():
        raise ConfigError(f"layout file missing: {name}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected:
        raise ConfigError(f"layout {name} has SHA-256 {digest}, sealed {expected}")
    return path, expected


@dataclass(frozen=True)
class WallX:
    """The checked WALL-OSS setup (machine section `wallx`)."""

    root: Path  # RoboDojo checkout
    policy_env: str
    checkpoint: Path
    repo: Path
    gpu: int

    @property
    def policy_dir(self) -> Path:
        return self.root / "XPolicyLab" / "policy" / POLICY

    def environment(self) -> dict[str, str]:
        """The process environment of the WallX server, as both arms start it."""
        return child_environment(WALLX_CHECKPOINT=str(self.checkpoint), WALLX_REPO=str(self.repo))


_checked: dict[tuple, WallX] = {}  # one check per process and setup


def wallx_settings(machine: Machine) -> WallX:
    """The machine's `wallx` section, not yet checked (see wallx_setup)."""
    settings = machine.wallx
    if missing := [k for k, required in WALLX_KEYS.items() if required and not settings.get(k)]:
        raise ConfigError(f"machine file: wallx needs {missing}")
    return WallX(
        root=Path(settings["robodojo_root"]),
        policy_env=str(settings["policy_env"]),
        checkpoint=Path(settings["wallx_checkpoint"]),
        repo=Path(settings["wallx_repo"]),
        gpu=int(settings.get("policy_gpu", 0)),
    )


KIT_EULA = "OMNI_KIT_ACCEPT_EULA"  # Isaac Sim's Kit asks on stdin unless this is YES (D56)


def require_kit_eula() -> None:
    """Isaac Sim runs in every arm and asks to accept the NVIDIA Omniverse licence on its first
    start unless OMNI_KIT_ACCEPT_EULA=YES. The study never sets it: a person accepts the licence
    and exports it in the shell the run starts from (D56)."""
    if os.environ.get(KIT_EULA, "").strip().upper() != "YES":
        raise ConfigError(
            f"{KIT_EULA} is not YES: Isaac Sim would wait for its licence question. After a "
            f"person has accepted the NVIDIA Omniverse licence, export {KIT_EULA}=YES"
        )


def find_conda() -> str | None:
    """`conda` on this process's PATH, which every child inherits (child_environment)."""
    return shutil.which("conda")


def wallx_setup(cfg: Mapping, machine: Machine, run: Callable = subprocess.run) -> WallX:
    """The WALL-OSS setup of the machine, checked against study.yaml once per process.

    Checks: `conda` on PATH (XPolicyLab's server script and robodojo.sh call it, D55), RoboDojo,
    XPolicyLab and wall-x at their pinned commits with clean trees, RoboDojo's `Assets` resolving
    to assets_dir, and the checkpoint's SHA-256. Any difference is a setup error (D47). `run`
    runs git (subprocess.run in use).
    """
    wallx = wallx_settings(machine)
    upstream = cfg["upstream"]
    key = (wallx, machine.assets_dir, tuple(sorted(upstream.items())))
    if key in _checked:
        return _checked[key]

    if not find_conda():
        raise ConfigError(
            "conda is not on PATH: start from a shell where `conda activate` works, e.g. after "
            '`eval "$(<conda>/bin/conda shell.bash hook)"`'
        )
    checkouts = (
        ("wallx.robodojo_root", wallx.root, upstream["robodojo"]),
        ("XPolicyLab in wallx.robodojo_root", wallx.root / "XPolicyLab", upstream["xpolicylab"]),
        ("wallx.wallx_repo", wallx.repo, upstream["wallx_serving"]),
    )
    for name, path, pin in checkouts:
        head = _git(run, path, "rev-parse", "HEAD").strip()
        if head != pin:
            raise ConfigError(f"{name} is at {head or 'no commit'}, pinned {pin}")
        changes = _git(run, path, "status", "--porcelain").splitlines()
        if path == wallx.root and wallx.repo.parent == wallx.root:
            # XPolicyLab's WallX README puts wall-x inside the RoboDojo checkout, untracked.
            changes = [c for c in changes if c.rstrip("/") != f"?? {wallx.repo.name}"]
        if changes:
            raise ConfigError(f"{name} has local changes: {changes[:5]}")
    if (wallx.root / "Assets").resolve() != machine.assets_dir.resolve():
        raise ConfigError("Assets in wallx.robodojo_root does not lead to assets_dir")
    weights = wallx.checkpoint / "model.safetensors"
    if not weights.is_file():
        raise ConfigError("wallx.wallx_checkpoint has no model.safetensors")
    with open(weights, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    if digest != upstream["wallx_checkpoint_sha256"]:
        raise ConfigError(f"model.safetensors has SHA-256 {digest}, not the one in study.yaml")
    _checked[key] = wallx
    return wallx


def _git(run: Callable, path: Path, *args: str) -> str:
    done = run(["git", "-C", str(path), *args], capture_output=True, text=True, check=False)
    return done.stdout if done.returncode == 0 else ""


def check_environment(
    names: Iterable[str], prefixes: tuple[str, ...] = (), allowed: Iterable[str] = ()
) -> None:
    """Refuse to start while a variable that changes what runs is set (names only, no values).

    `allowed` names are exceptions to the prefixes."""
    names, allowed = set(names), set(allowed)
    found = sorted(
        name for name, value in os.environ.items()
        if value and name not in allowed and (name in names or name.startswith(prefixes))
    )  # fmt: skip
    if found:
        raise ConfigError(f"unset {found} before running: they change what an episode runs with")


def child_environment(**extra: str) -> dict[str, str]:
    """A child process's environment: this one, plus `extra`, with local addresses kept off any
    proxy (NO_PROXY and no_proxy, added to what is set)."""
    env = {**os.environ, **extra}
    hosts = [h for h in (env.get("NO_PROXY") or env.get("no_proxy") or "").split(",") if h]
    hosts += [h for h in LOCAL_HOSTS if h not in hosts]
    env["NO_PROXY"] = env["no_proxy"] = ",".join(hosts)
    return env


def scrub(text: str, places: Mapping[str, str | Path | None]) -> str:
    """Upstream error text without machine paths: each folder in `places` becomes <label>, the
    home folder becomes ~."""
    pairs = [(str(Path.home()), "~")]
    for label, place in places.items():
        if place:
            for form in {str(Path(place)), str(Path(place).resolve())}:
                pairs.append((form, f"<{label}>"))
    for form, label in sorted(pairs, key=lambda pair: -len(pair[0])):  # longest first
        if len(Path(form).parts) > 1:  # never the bare root folder
            text = text.replace(form, label)
    return text


def machine_places(machine: Machine, run_dir: Path) -> dict[str, Path | str | None]:
    """The machine's folders, by label, for scrub."""
    places: dict[str, Path | str | None] = {"run_dir": run_dir, "assets_dir": machine.assets_dir}
    for key in ("robodojo_root", "wallx_repo", "wallx_checkpoint"):
        places[key] = machine.wallx.get(key)
    for key in ("harness", "bridge_python"):  # <runtime>/bin/<program>
        if machine.planner.get(key):
            places[f"{key}_runtime"] = Path(machine.planner[key]).parent.parent
    options = list(machine.planner.get("options") or [])
    for flag in ("native-root", "assets-dir", "cache-dir", "runtime-python"):
        for i, word in enumerate(options):
            if word == f"--{flag}" and i + 1 < len(options):
                places[flag] = options[i + 1]
            elif word.startswith(f"--{flag}="):
                places[flag] = word.split("=", 1)[1]
    return places


def stop_group(
    process, grace_s: float, *, clock: Callable = time.monotonic, sleep: Callable = time.sleep
) -> None:
    """Stop a process started with start_new_session=True and everything it started.

    SIGTERM goes to the whole process group; whatever is left after `grace_s` gets SIGKILL.
    This runs even when the leader has exited, since its children may still be running.
    """
    _signal(process.pid, signal.SIGTERM)
    deadline = clock() + grace_s
    while True:
        process.poll()  # reaps the leader, so a finished group is gone
        if not _signal(process.pid, 0):
            break
        if clock() >= deadline:
            _signal(process.pid, signal.SIGKILL)
            break
        sleep(0.5)
    process.wait()


def _signal(group: int, sig: int) -> bool:
    """Send a signal to a process group; False if the group no longer exists."""
    try:
        killpg(group, sig)
    except ProcessLookupError:
        return False
    return True
