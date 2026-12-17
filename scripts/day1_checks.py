"""Run the day-1 checks (docs/day1_checklist.md) on the GPU machine and write one short report.

    uv run --frozen python scripts/day1_checks.py --list
    uv run --frozen python scripts/day1_checks.py --machine configs/machine.local.yaml \\
        --run-dir /data/runs/day1-2026-12-17 --dry-run
    uv run --frozen python scripts/day1_checks.py --machine configs/machine.local.yaml \\
        --run-dir /data/runs/day1-2026-12-17

Every checklist row has an id (the first column of its table). A row the script can check runs
as one check; a row that needs a person (a login to type, a video to watch, a judgement) prints
what to do and is recorded as "manual", never as pass. Checks run cheapest first: the shell,
the machine, checkouts and hashes before any simulator starts.

Dependencies: each check names the checks it needs. A need is met only by a result from the
current study commit and machine file that is pass, or manual with every automated part passed
("partly manual"; the report says so). When a needed check fails the run stops; when it is
skipped, manual without automated parts, stale or from another commit, the check is skipped.
When a check runs again or fails, the earlier results of every check that depends on it are
marked stale. After every check that starts processes, `<id>.leftovers` looks for simulator,
WallX, harness and planner processes (ps, nvidia-smi) and taken ports.

The checks use the study's own code: scripts/run_study.py with configs/check_layouts.yaml for
the executor rows, the planner executor for single planner episodes, machine.wallx_setup and
machine.layout_file for the setup, the fork's own RoboDojo check. Sealed layouts never run;
their files are only hashed (row "Layout files"). The run directory must be outside this repo.

Report: <run-dir>/day1_report.md and day1_report.json, rewritten after every check, so a crash
or a stopped machine keeps what finished. A rerun into the same run directory keeps earlier
results and replaces the ones it reruns. The report holds the date, the machine file's name, the
commits and, per check, its commands, observations and result; machine paths are replaced by
labels, the home folder by ~, and no environment value is written.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import yaml

from planner_study.executors import model_alone, planner
from planner_study.executors.machine import (
    KIT_EULA,
    STOP_GRACE_S,
    WALLX_ENV,
    Machine,
    child_environment,
    layout_file,
    machine_places,
    scrub,
    stop_group,
    wallx_settings,
    wallx_setup,
)
from planner_study.runner import ConfigError, InfraError, Job, UsageLimitPause, read_log
from planner_study.ura import planner_command

ROOT = Path(__file__).resolve().parents[1]
PASS, FAIL, MANUAL, SKIPPED = "pass", "fail", "manual", "skipped"
INTERRUPTED = "stopped by the person or a signal"

# Pass values, copied from docs/day1_checklist.md (each check cites its row).
DRIVER_SERIES = ("570", "580")
# Disk (D54): free space for what runs write, measured on the installed machine. The run folder
# takes up to 8 planner episodes of the automated checks at about 1.5 GB each, even untrimmed, plus
# arm A; RoboDojo's folder takes arm A's eval_result and Isaac Sim's own files.
MIN_FREE_GB = {"robodojo_root": 10, "assets_dir": 10, "run_dir": 20}
SUBMODULES = {"XPolicyLab": "e17e8b0", "IsaacLab": "afca7b09", "cuRobo": "d17b54ce"}
ASSETS_COMMIT = "7289160159f99f9a65d3dc56921b053e14676326"
ASSETS_TREE = "b57170e6a5bf1cc6657f76c2cb8d292486466af2"
ASSET_VERSION = "2026.12.01"
ASSET_SHA256 = {
    "Assets/Robots/x5/X5A.urdf": "7aaa308a1a5b6a213d914db86ba09ddd6252f25cb498ac9a148bfa6c7166a423",
    "Assets/Robots/x5/meshes/link7.STL": (
        "ec3d40b39cccde0075ca3d16603f14f180fce41a46b446473d384def7a1b0be0"
    ),
    "Assets/Robots/x5/meshes/link8.STL": (
        "29f7a8379cad81797e82e4ba099455cc275ac6ac5bb9e264ce46719fd7d2bb60"
    ),
}
EGG_METADATA = "Assets/Object/RoboDojo/Articulation/egg_holder/00000/metadata.json"
IMPORTS = "import scipy, trimesh, websockets"
RENDER_SYNC = "[render_sync] zero-delay Kit settings active; one delivered frame per capture."
URA_KIT = "[uni-robot-agent] RoboDojo zero-delay Kit settings active"
GPU_LIMIT = 0.95  # "must fit 48 GB": fail above 95% of the card's own total
TIME_LIMIT_S = 300  # row "Time limit": --episode-timeout-s 300
HUNG_GUARD_S = 120  # row "Hung harness": harness_guard_s: 120
CHECK_TASK = "make_kong"  # configs/check_layouts.yaml
OUTSIDE_TASK, OUTSIDE_LAYOUT = "swap_blocks", 0  # a task outside the 8 (rows in sections 1, 2)
CLAUDE_PLANNER, CODEX_PLANNER = "B-P3", "B-P2"  # claude_opus, as run order starts; gpt_astra
PLANNER_CONDITIONS = ("B-P3", "C-P3")
# One stderr line per WALL-OSS memory start (fork kfmem.py:61, at commit d511726).
MEMORY_START = "[uni-robot-agent] WALL-OSS keyframe memory start "
# XPolicyLab e17e8b0 client_server/ws/model_server.py:121 logs the WallX server's address.
SERVER_LISTENS = re.compile(r"websocket policy server listening on ws://([^\s:/]+):(\d+)")

# The fork's own check of the RoboDojo checkout, run at every environment start.
FORK_CHECK = (
    "import sys; from uni_robot_agent.integrations.robodojo.environment.native_compat "
    "import resolve_native_root; resolve_native_root(sys.argv[1])"
)
# SHA-256 of every packaged file the study's patches change, at fork commit 9212a43 (A16)
# (patches/uni-robot-agent/), relative to the uni_robot_agent package. An install from the fork's
# git commit or from a wheel built from it has exactly these files.
FORK_VERSION = "0.2.0"
FORK_FILES = {
    "agents/claude_code/agent.py": (
        "2ac3c8629d0f04c102754fda429077655e3bef436f43580d2298cebc57e44340"
    ),
    "agents/codex/events.py": ("d09ed010f4f87c56215721c8ff947c98f18d756087a41c7022d552ba8d47cac9"),
    "integrations/robodojo/action_binding.py": (
        "9f37ca4ffb23765d6cdffa89e66458fd0142813d1ba2322768fdfa01732c5066"
    ),
    "integrations/robodojo/actor_profiles.py": (
        "456a10b4577b7805a5050854e32403019485ce5d0545295875b0cd45847d9ac4"
    ),
    "integrations/robodojo/deployment.py": (
        "1bb6e3a113558d34b61df1ea62e5155be324460d16a7124033894817139c6cac"
    ),
    "integrations/robodojo/deployment.toml": (
        "2125ad5753967d4f95feba115c4af2b17f4379f68d80b62b1d785edb2d30da8e"
    ),
    "integrations/robodojo/environment/adapter.py": (
        "4baff948ffb457407c0a097f3e1aeb92c30e0e682c5620d997c9490657c1f0e5"
    ),
    "integrations/robodojo/environment/ik/curobo.py": (
        "6c4172b088d99fdb8e20bc61e0d208d600b982bc707636f56645cff4bbc96989"
    ),
    "integrations/robodojo/environment/native_compat.py": (
        "a333f282c4984ce0042c55e21cb8c025b5e40b8f8e2c77af8758a9950e3040ff"
    ),
    "integrations/robodojo/environment/server.py": (
        "22cbfb473ce6ce1696e0894d33efe18ba0cc74888bec4d9526610793734c5b5a"
    ),
    "services/actor/backends/xpolicylab/backend.py": (
        "71be78d06b1c4bef56f3786b223309094f287c8290c74b3b01698ad3eab6497e"
    ),
    "services/actor/backends/xpolicylab/client.py": (
        "d5c2358ed5dd935e6810abab66ed2c07d867e87fc105264c108ea1d057d5efdb"
    ),
    "services/actor/backends/xpolicylab/config.py": (
        "f86d6374f86518f39d6014012324d5b027f5acbf8e6f5d32926f74a89de72079"
    ),
    "services/actor/backends/xpolicylab/kfmem.py": (
        "9819658b910ee14ed2c3c791041f0c9a5b9a4dd4fb7ae05f059f2e941107bfbe"
    ),
    "services/deployment/manager.py": (
        "eb6ce4bd8e9cff6fd2a70d4381a72d6fca02d3916c658a2a629d1fdb9ddff7ab"
    ),
}
# Run in the Python under test: hashes of those files, the distribution's version and how it was
# installed (direct_url.json, PEP 610), as one JSON line.
FORK_FILES_SCRIPT = """\
import hashlib, json, pathlib, sys, importlib.metadata as m
import uni_robot_agent
root = pathlib.Path(uni_robot_agent.__file__).parent
files = {}
for rel in sys.argv[1:]:
    path = root / rel
    files[rel] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
info = {"files": files}
for name in ("uni-robot-agent", "uni-robot-agent-runtime"):
    try:
        dist = m.distribution(name)
    except m.PackageNotFoundError:
        continue
    info.update(name=name, version=dist.version, direct_url=dist.read_text("direct_url.json"))
    break
print(json.dumps(info))
"""
NVSMI_DRIVER = [
    "nvidia-smi",
    "--query-gpu=driver_version,name,memory.total",
    "--format=csv,noheader",
]
NVSMI_MEMORY = [
    "nvidia-smi",
    "--query-gpu=memory.used,memory.total",
    "--format=csv,noheader,nounits",
]
NVSMI_APPS = ["nvidia-smi", "--query-compute-apps=pid,process_name", "--format=csv,noheader"]
PS = ["ps", "-eo", "pid=,args="]
VULKAN = ["vulkaninfo", "--summary"]
GPU_DEVICE = re.compile(
    r"deviceType\s*=\s*PHYSICAL_DEVICE_TYPE_(?:DISCRETE|INTEGRATED|VIRTUAL)_GPU"
)
# Leftovers get this long to exit on their own: on the VM (2026-12-17) Isaac Sim's
# omni.telemetry.transmitter outlived the harness's process group by moments (D61).
LEFTOVER_WAIT_S, LEFTOVER_POLL_S = 60, 10
# Words in a command line that mark a simulator, WallX, harness or planner process. The
# machine's conda envs are added as /envs/<name>/.
PROCESS_WORDS = (
    "isaac", "eval_client", "robodojo.sh", "eval_policy.sh", "run_policy_eval",
    "setup_eval_policy_server", "wallx", "wall-x", "wall_x", "uni-robot-agent",
    "uni_robot_agent", "claude", "codex",
)  # fmt: skip
SECRET_NAME = re.compile(r"TOKEN|KEY|SECRET|PASSWORD|AUTH|COOKIE", re.I)
EMPTY_RESULT = {
    "id": "", "row": "", "status": SKIPPED, "reason": "", "notes": [], "todo": [],
    "partial": False, "commands": [], "observed": [], "data": {}, "started": "", "ended": "",
    "revision": "", "machine_file": "",
}  # fmt: skip


class Skip(Exception):
    """The check cannot run yet; the message says why."""


class Keep(Exception):
    """The check's work is already in the run directory: keep its earlier result."""


class System:
    """Everything that touches the machine. Tests replace it, or its popen and stop."""

    gpu_sample_s = 2.0

    def __init__(self, popen: Callable = subprocess.Popen, stop: Callable = stop_group):
        self.environ = os.environ
        self.popen, self.stop = popen, stop

    def run(
        self, argv, *, cwd=None, timeout=None, log=None, env=None, grace=STOP_GRACE_S
    ) -> tuple[int | None, str]:
        """Run a command in its own process group: (exit code, output). Code None: it ran past
        `timeout`. After a timeout or an interrupt its group gets SIGTERM and `grace` seconds
        to stop its own children before SIGKILL. With `log`, the output goes to that file."""
        sink = open(log, "wb") if log else subprocess.PIPE  # noqa: SIM115
        try:
            process = self.popen(
                [str(a) for a in argv], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=sink, stderr=subprocess.STDOUT, start_new_session=True,
            )  # fmt: skip
        except OSError as error:
            return 127, f"cannot start {Path(str(argv[0])).name}: {error.strerror}"
        finally:
            if log:
                sink.close()
        code, out = None, b""
        try:
            out, _ = process.communicate(timeout=timeout)
            code = process.returncode
        except subprocess.TimeoutExpired:
            pass
        finally:
            if process.poll() is None:  # timed out or interrupted: stop it and what it started
                self.stop(process, grace)
        return code, (out or b"").decode(errors="replace")

    def port_free(self, host: str, port: int) -> bool:
        return planner.port_free(host, port)

    def http_status(self, url: str) -> int | None:
        return planner.http_status(url)

    def now(self) -> datetime:
        return datetime.now(UTC)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def monotonic(self) -> float:
        return time.monotonic()

    def own_pids(self) -> set[int]:
        """This process and all its ancestors (the shell, tmux): never leftovers (D55)."""
        pids, pid = set(), os.getpid()
        while pid > 1 and pid not in pids:
            pids.add(pid)
            pid = parent_pid(pid)
        return pids


def parent_pid(pid: int) -> int:
    """The parent of `pid` (Linux /proc, else ps), or 0 if unknown."""
    with contextlib.suppress(OSError, ValueError, IndexError):
        stat = Path(f"/proc/{pid}/stat").read_text()
        return int(stat.rpartition(")")[2].split()[1])  # the command name may hold spaces
    with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=10).stdout  # fmt: skip
        return int(out.strip())
    return 0


@dataclass
class Ctx:
    """What every check reads: the machine, the configs, the run folder and the system."""

    machine: Machine
    machine_path: Path
    run_dir: Path
    sys: System
    cfg: dict
    sealed: dict
    check_layouts: dict
    make_planner: Callable = planner.make_planner_executor
    results: dict = field(default_factory=dict)  # check id -> result (this run and earlier)
    revision: str = ""  # the study commit, with a digest of local changes if any
    ran: set = field(default_factory=set)  # ids whose result is from this run

    def clean(self, text) -> str:
        """Text for the report: machine paths as labels, home as ~, no secret values."""
        places = {
            **machine_places(self.machine, self.run_dir),
            "machine-file": self.machine_path,
            "repo": ROOT,
        }
        text = scrub(str(text), places)
        for name, value in self.sys.environ.items():
            if SECRET_NAME.search(name) and len(value) >= 8:
                text = text.replace(value, "<redacted>")
        return text

    def clean_data(self, value):
        """`clean` on every string inside lists and dicts."""
        if isinstance(value, dict):
            return {self.clean(k): self.clean_data(v) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self.clean_data(v) for v in value]
        if isinstance(value, str | Path):
            return self.clean(value)
        return value if isinstance(value, int | float | bool | None) else self.clean(value)

    def show(self, argv) -> str:
        return self.clean(shlex.join(str(a) for a in argv))

    @property
    def root(self) -> Path:
        return wallx_settings(self.machine).root

    def harness(self) -> Path:
        if not self.machine.planner.get("harness"):
            raise ConfigError("machine file: planner needs ['harness']")
        return Path(self.machine.planner["harness"])

    def harness_python(self) -> Path:
        return self.harness().parent / "python"  # <runtime>/bin/python

    def option(self, flag: str) -> str | None:
        return planner._option(list(self.machine.planner.get("options") or []), flag)

    def env_address(self) -> tuple[str, int]:
        host = self.option("--host") or planner.LOCALHOST
        return host, int(self.option("--env-port") or planner.ENV_PORT)

    def bridge_port(self) -> int:
        return int(self.machine.planner.get("bridge_port", planner.DEFAULTS["bridge_port"]))

    def run_study_grace(self) -> float:
        """Time run_study.py gets after SIGTERM: its executors stop harness, bridge, server
        and launch groups, each with stop_grace_s."""
        stop = float(self.machine.planner.get("stop_grace_s", STOP_GRACE_S))
        return 4 * stop + 60

    def data_of(self, check_id: str) -> dict:
        return (self.results.get(check_id) or {}).get("data") or {}

    def relative(self, path: Path) -> str:
        return str(path.relative_to(self.run_dir))


class Probe:
    """One check's commands, observations, failures and manual steps."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.commands: list[str] = []
        self.observed: list[str] = []
        self.failures: list[str] = []
        self.todo: list[str] = []
        self.passed = 0
        self.data: dict = {}

    def run(self, argv, **options) -> tuple[int | None, str]:
        self.commands.append(self.ctx.show(argv))
        return self.ctx.sys.run(argv, **options)

    def call(self, text: str) -> None:
        """Record a Python call or probe that is not a command."""
        self.commands.append(text)

    def see(self, text: str) -> None:
        self.observed.append(text)

    def expect(self, ok: bool, seen: str, why: str) -> bool:
        """Record what was seen; if `ok` is false the check fails because of `why`."""
        self.observed.append(seen)
        if ok:
            self.passed += 1
        else:
            self.failures.append(why)
        return ok

    def fail(self, why: str) -> None:
        self.failures.append(why)

    def manual(self, step: str) -> None:
        self.todo.append(step)

    def outcome(self) -> tuple[str, str, bool]:
        """(status, reason, partial): partial means manual with every automated part passed."""
        if self.failures:
            return FAIL, "; ".join(self.failures), False
        if self.todo:
            partial = self.passed > 0
            why = "automated parts passed; " if partial else ""
            return MANUAL, why + "a person must do the step below", partial
        if self.passed:
            return PASS, "", False
        return FAIL, "no evidence was recorded", False


@dataclass(frozen=True)
class Check:
    id: str
    row: str  # section and row of docs/day1_checklist.md
    kind: str  # auto, derived (reads another check's output) or manual
    gpu_min: float  # rough GPU minutes, an estimate
    run: Callable[[Probe], None]
    shows: Callable[[Ctx], list[str]] = lambda ctx: []
    needs: tuple[str, ...] = ()
    starts_processes: bool = False


def _json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _text(path: Path) -> str:
    return path.read_text(errors="replace") if path.is_file() else ""


def _same(value, want) -> bool:
    """Equal and of the same type, so 0 is not False."""
    return type(value) is type(want) and value == want


def _last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1][:200] if lines else "no output"


def need_model(ctx: Ctx, condition: str) -> str:
    """The planner model string of a condition; Skip while study.yaml still has null."""
    name = next(c["planner"] for c in ctx.cfg["conditions"] if c["id"] == condition)
    model = ctx.cfg["planners"][name].get("model")
    if not model:
        raise Skip(
            f"planners.{name}.model is null in configs/study.yaml; set it after the pilot "
            "(row model-names), then rerun this check with --only"
        )
    return model


def server_ports(*texts: str) -> list[tuple[str, int]]:
    """WallX server addresses logged in these texts (SERVER_LISTENS)."""
    found = {(m.group(1), int(m.group(2))) for t in texts for m in SERVER_LISTENS.finditer(t)}
    return sorted(found)


# --- Shell and machine (section 0) ---------------------------------------------------------


def check_shell_variables(p: Probe) -> None:
    names = set(model_alone.ARM_A_ENV) | set(planner.PLANNER_ENV) | set(WALLX_ENV)
    found = sorted(
        name for name, value in p.ctx.sys.environ.items()
        if value and name not in planner.PLANNER_ENV_ALLOWED
        and (name in names or name.startswith(planner.PLANNER_ENV_PREFIXES))
    )  # fmt: skip
    p.call("read the names of inherited variables the executors refuse (D49, D50); names only")
    p.expect(
        not found,
        f"refused variables set: {', '.join(found) or 'none'}",
        f"unset {', '.join(found)} first: start from a plain terminal, not from inside Claude "
        "Code (D49, D50)",
    )
    eula = p.ctx.sys.environ.get(KIT_EULA, "").strip().upper() == "YES"
    p.expect(
        eula,
        f"{KIT_EULA}: {'YES' if eula else 'not YES'}",
        f"export {KIT_EULA}=YES after a person has accepted the NVIDIA Omniverse licence: "
        "otherwise Isaac Sim waits for its licence question (D56)",
    )


def check_driver(p: Probe) -> None:
    code, out = p.run(NVSMI_DRIVER, timeout=60)
    lines = [line.strip() for line in out.splitlines() if line.strip()] if code == 0 else []
    series = [line.split(",")[0].strip().split(".")[0] for line in lines]
    p.expect(
        bool(series) and all(s in DRIVER_SERIES for s in series),
        f"nvidia-smi: {'; '.join(lines) or _last_line(out)}",
        "the NVIDIA driver is not a 570 or 580 series driver" if series else "nvidia-smi failed",
    )
    code, out = p.run(VULKAN, timeout=60)
    devices = GPU_DEVICE.findall(out) if code == 0 else []
    names = [n.strip() for n in re.findall(r"deviceName\s*=\s*(.+)", out)]
    p.expect(
        bool(devices),
        f"vulkaninfo: {len(devices)} GPU device(s) {names}",
        "Vulkan lists no GPU device",
    )


def check_disk(p: Probe) -> None:
    ctx = p.ctx
    folders = {"robodojo_root": ctx.root, "assets_dir": ctx.machine.assets_dir}
    folders["run_dir"] = ctx.run_dir
    for label, folder in folders.items():
        code, out = p.run(["df", "-Pk", folder], timeout=60)
        fields = out.splitlines()[-1].split() if code == 0 and out.strip() else []
        if len(fields) < 4 or not fields[3].isdigit():
            p.fail(f"df could not read the disk of {label}: does the folder exist?")
            p.see(f"{label}: df exit code {code}")
            continue
        free = int(fields[3]) / 1024**2  # GiB, as df -h counts
        p.expect(
            free >= MIN_FREE_GB[label],
            f"{label}: {free:.0f} GB free (needs {MIN_FREE_GB[label]})",
            f"the disk of {label} has less than {MIN_FREE_GB[label]} GB free",
        )


# --- Logins and model names (section 1) ----------------------------------------------------


def check_model_names(p: Probe) -> None:
    planners = p.ctx.cfg["planners"]
    for name, settings in planners.items():
        p.see(f"planners.{name}.model: {settings.get('model') or 'null'}")
    missing = [name for name, s in planners.items() if not s.get("model")]
    p.manual(
        "For each of the five planners, read the exact model string its plan login accepts and "
        "set planners.<name>.model in configs/study.yaml"
        + (f" (still null: {', '.join(missing)})" if missing else "")
        + ". The script tries only claude_opus and gpt_astra. Pass: set before the first sealed "
        "episode."
    )


def login_claude_command(ctx: Ctx) -> list:
    return [ctx.harness_python(), ROOT / "scripts/check_claude_plan_login.py", "--live"]


def check_login_claude(p: Probe) -> None:
    ctx = p.ctx
    command = login_claude_command(ctx)
    if not ctx.sys.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        p.manual(
            "Irvin: run `claude setup-token`, then `export CLAUDE_CODE_OAUTH_TOKEN=<token>` in "
            "this shell, then rerun with `--only login-claude`. Pass: the script's live check "
            f"(`{ctx.show(command)}`) prints `live check: PASS`."
        )
        return
    code, out = p.run(command, cwd=ROOT, timeout=600)
    verdict = next((x.strip() for x in out.splitlines() if x.startswith("live check:")), "")
    p.expect(
        verdict == "live check: PASS",
        f"{verdict or 'no live check line'} (exit code {code})",
        "the live check did not print `live check: PASS`",
    )


# --- Checkouts, hashes and the installs (section 2) ----------------------------------------


def check_fork_files(p: Probe, python: Path, label: str) -> None:
    """The installed uni_robot_agent in `python` is the study's fork (FORK_FILES)."""
    fork = p.ctx.cfg["upstream"]["uni_robot_agent_fork_commit"]
    code, out = p.run([python, "-c", FORK_FILES_SCRIPT, *FORK_FILES], timeout=120)
    try:
        info = json.loads(out.strip().splitlines()[-1])
        files = info["files"]
    except (IndexError, ValueError, KeyError, TypeError):
        p.fail(f"{label}: cannot read its uni_robot_agent ({_last_line(out)})")
        return
    wrong = [rel for rel, sha in FORK_FILES.items() if files.get(rel) != sha]
    p.expect(
        not wrong,
        f"{label}: {len(FORK_FILES) - len(wrong)} of {len(FORK_FILES)} files the study's "
        f"patches change have fork {fork[:7]}'s SHA-256",
        f"{label}: uni_robot_agent differs from fork {fork[:7]} in {wrong[:3]}",
    )
    version = info.get("version")
    p.expect(
        version == FORK_VERSION,
        f"{label}: {info.get('name', 'no distribution')} {version}",
        f"{label}: version {version}, the fork is {FORK_VERSION}",
    )
    try:
        direct = json.loads(info.get("direct_url") or "{}")
    except ValueError:
        direct = {}
    commit = (direct.get("vcs_info") or {}).get("commit_id")
    if commit:
        p.expect(commit == fork, f"{label}: installed from commit {commit}", "not the fork commit")
    else:
        p.see(f"{label}: no install commit recorded (a wheel); the file hashes are the check")


def check_harness_install(p: Probe) -> None:
    ctx = p.ctx
    pythons = {ctx.harness_python()}
    if ctx.machine.planner.get("bridge_python"):
        pythons.add(Path(ctx.machine.planner["bridge_python"]))
    for python in sorted(pythons):
        code, out = p.run([python, "-c", IMPORTS], timeout=300)
        name = ctx.clean(str(python))
        p.expect(
            code == 0,
            f"{name}: {'imports work' if code == 0 else 'fails: ' + _last_line(out)}",
            f"`{IMPORTS}` fails in {name}: install the wheel with [xpolicylab,robodojo]",
        )
        check_fork_files(p, python, name)


def same_path(a, b) -> bool:
    return Path(a).expanduser().resolve() == Path(b).expanduser().resolve()


def check_robodojo_checkout(p: Probe) -> None:
    ctx = p.ctx
    root, pin = ctx.root, ctx.cfg["upstream"]["robodojo"]
    code, out = p.run(["git", "-C", root, "rev-parse", "HEAD"], timeout=60)
    head = out.strip() if code == 0 else ""
    p.expect(head == pin, f"RoboDojo HEAD {head or 'unknown'}", f"RoboDojo is not at {pin}")

    code, out = p.run(["git", "-C", root, "submodule", "status", "--recursive"], timeout=120)
    lines = [line for line in out.splitlines() if line.strip()] if code == 0 else []
    marked = [line[1:].split()[1] for line in lines if line[0] in "+-U"]
    p.expect(
        code == 0 and not marked,
        f"{len(lines)} submodules; with a +, - or U prefix: {marked or 'none'}",
        f"submodules not at their pinned commit: {marked}",
    )
    for name, short in SUBMODULES.items():
        sha = next(
            (
                x[1:].split()[0]
                for x in lines
                if Path(x[1:].split()[1]).name.lower() == name.lower()
            ),
            "",
        )
        seen = f"{name} at {sha[:9] or 'missing'}"
        p.expect(sha.startswith(short), seen, f"{name} not at {short}")

    code, out = p.run(["git", "-C", root, "status", "--porcelain"], timeout=120)
    changes = [line for line in out.splitlines() if line.strip()]
    wallx = wallx_settings(ctx.machine)
    if wallx.repo.parent == root:  # the same exception as machine.wallx_setup (D49)
        changes = [c for c in changes if c.rstrip("/") != f"?? {wallx.repo.name}"]
    p.expect(
        code == 0 and not changes,
        f"git status --porcelain: {len(changes)} line(s) {changes[:5]}",
        "the RoboDojo checkout has local changes",
    )

    native = ctx.option("--native-root")
    if native is not None:
        p.expect(
            same_path(native, root),
            f"--native-root {'is' if same_path(native, root) else 'is not'} wallx.robodojo_root",
            "the planner arms' --native-root is another checkout than arm A's",
        )
    code, out = p.run([ctx.harness_python(), "-c", FORK_CHECK, native or root], timeout=120)
    p.expect(
        code == 0,
        "uni-robot-agent's own RoboDojo check (resolve_native_root): "
        + ("passes" if code == 0 else "fails: " + _last_line(out)),
        "uni-robot-agent's own check of the RoboDojo checkout fails",
    )


def assets_commands(ctx: Ctx) -> list[list]:
    return [
        ["readlink", "-f", "Assets"],
        ["git", "-C", ".cache/robodojo_assets_repo", "rev-parse", "HEAD", "HEAD:Assets"],
        ["cat", "Assets/ASSET_VERSION.json"],
        ["grep", "-c", "egg_placement_bbox", EGG_METADATA],
        ["sha256sum", *ASSET_SHA256],
    ]


def check_assets(p: Probe) -> None:
    ctx = p.ctx
    root = ctx.root
    option = ctx.option("--assets-dir")
    if option is not None:
        same = same_path(option, ctx.machine.assets_dir)
        p.expect(same, f"--assets-dir {'is' if same else 'is not'} assets_dir", "two Assets")
    link, repo, version, egg, sums = assets_commands(ctx)
    code, out = p.run(link, cwd=root, timeout=60)
    target = out.strip() if code == 0 else ""
    want = (root / ".cache/robodojo_assets_repo/Assets").resolve()
    p.expect(
        bool(target) and Path(target) == want,
        f"Assets resolves to {ctx.clean(target) or 'nothing'}",
        "Assets does not resolve to .cache/robodojo_assets_repo/Assets in the checkout",
    )
    code, out = p.run(repo, cwd=root, timeout=60)
    got = out.split() if code == 0 else []
    p.expect(
        got == [ASSETS_COMMIT, ASSETS_TREE],
        f"assets repo HEAD and Assets tree: {' '.join(got) or 'unknown'}",
        f"the assets repo is not at {ASSETS_COMMIT[:7]} with tree {ASSETS_TREE[:7]}",
    )
    code, out = p.run(version, cwd=root, timeout=60)
    has = code == 0 and ASSET_VERSION in out
    p.expect(has, f"ASSET_VERSION.json {'has' if has else 'lacks'} {ASSET_VERSION}", "wrong assets")
    code, out = p.run(egg, cwd=root, timeout=60)
    count = int(out.strip()) if out.strip().isdigit() else 0
    p.expect(count >= 1, f"egg_placement_bbox lines: {count}", "egg_holder metadata is the old one")
    code, out = p.run(sums, cwd=root, timeout=600)
    found = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2:
            found[parts[1].lstrip("*")] = parts[0]
    for name, want_sha in ASSET_SHA256.items():
        got_sha = found.get(name, "")
        p.expect(
            got_sha == want_sha,
            f"{Path(name).name}: {got_sha[:12] or 'missing'}",
            f"{name} SHA-256 is not the one at 7289160",
        )


def check_layout_files(p: Probe) -> None:
    ctx, sealed = p.ctx, p.ctx.sealed
    folder = ctx.machine.assets_dir / Path(*Path(sealed["layout_set"]).parts[1:])
    p.call(f"count {sealed['layout_set']}/<task>_*.json per task (configs/sealed_layouts.yaml)")
    for task, count in sealed["candidates"].items():
        pattern = re.compile(rf"{re.escape(task)}_\d+\.json")
        files = folder.glob(f"{task}_*.json") if folder.is_dir() else []
        found = sum(1 for f in files if pattern.fullmatch(f.name))
        seen = f"{task}: {found} files, candidates {count}"
        p.expect(found == count, seen, f"{task}: {found} files")
    p.call("machine.layout_file (SHA-256) for every sealed layout; none is run")
    bad, total = [], 0
    for task, ids in sealed["layouts"].items():
        for lid in ids:
            total += 1
            try:
                layout_file(ctx.machine.assets_dir, sealed, task, lid)
            except ConfigError as error:
                bad.append(str(error))
    seen = f"{total - len(bad)} of {total} sealed files match their sha256"
    p.expect(not bad, seen, "; ".join(bad[:3]))


def wallx_setup_commands(ctx: Ctx) -> list[str]:
    wallx = wallx_settings(ctx.machine)
    lines = []
    for folder in (wallx.root, wallx.root / "XPolicyLab", wallx.repo):
        for args in (["rev-parse", "HEAD"], ["status", "--porcelain"]):
            lines.append(ctx.show(["git", "-C", folder, *args]))
    lines.append(f"SHA-256 of {ctx.clean(str(wallx.checkpoint / 'model.safetensors'))} (Python)")
    return lines


def check_wallx_setup(p: Probe) -> None:
    p.call("machine.wallx_setup(study.yaml, machine): the executors' own check before any launch")

    def run(argv, **_):
        code, out = p.run(argv, timeout=120)
        return SimpleNamespace(returncode=1 if code is None else code, stdout=out)

    try:
        wallx_setup(p.ctx.cfg, p.ctx.machine, run)
    except ConfigError as error:
        p.fail(str(error))
        return
    p.expect(
        True,
        "RoboDojo, XPolicyLab and wall-x at their pins with clean trees; Assets leads to "
        "assets_dir; model.safetensors SHA-256 as in study.yaml",
        "",
    )


# --- Runs through the study's executors -----------------------------------------------------


@contextmanager
def gpu_peak(p: Probe):
    """Sample GPU memory while the block runs; the peak goes into p.data."""
    ctx, samples, stop = p.ctx, [], threading.Event()
    p.call(f"{ctx.show(NVSMI_MEMORY)} every {ctx.sys.gpu_sample_s:g} s while it runs")

    def sample():
        while True:
            code, out = ctx.sys.run(NVSMI_MEMORY, timeout=30)
            for line in out.splitlines() if code == 0 else []:
                try:
                    used, total = (int(x) for x in line.split(","))
                except ValueError:
                    continue
                samples.append((used, total))
            if stop.wait(ctx.sys.gpu_sample_s):
                return

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(60)
        p.data["gpu_samples"] = len(samples)
        p.data["gpu_sample_s"] = ctx.sys.gpu_sample_s
        if samples:
            p.data["gpu_peak_mib"], p.data["gpu_total_mib"] = max(samples)


def run_study_command(ctx: Ctx, conditions: list[str]) -> list:
    return [
        sys.executable, ROOT / "scripts/run_study.py",
        "--run-dir", ctx.run_dir / "executors",
        "--sealed", ROOT / "configs/check_layouts.yaml",
        "--conditions", *conditions, "--tasks", CHECK_TASK,
        "--machine", ctx.machine_path,
    ]  # fmt: skip


def run_study(p: Probe, conditions: list[str], name: str) -> int | None:
    """Run scripts/run_study.py on the check layouts; its exit code (None: timed out)."""
    ctx = p.ctx
    folder = ctx.run_dir / "executors"
    folder.mkdir(parents=True, exist_ok=True)
    start = ctx.sys.monotonic()
    with gpu_peak(p):
        code, _ = p.run(
            run_study_command(ctx, conditions), cwd=ROOT, log=folder / name,
            timeout=12 * 3600, grace=ctx.run_study_grace(),
        )  # fmt: skip
    p.data["wall_s"] = round(ctx.sys.monotonic() - start)
    p.data["exit_code"] = code
    p.expect(
        code == 0,
        f"run_study.py exit code {code} after {p.data['wall_s']} s",
        f"run_study.py did not finish cleanly; see executors/{name}",
    )
    return code


def check_arm_a_executor(p: Probe) -> None:
    ctx = p.ctx
    log = ctx.run_dir / "executors" / "episodes.jsonl"
    if any(r.get("condition") == "A" for r in read_log(log)):
        raise Keep("not rerun: executors/episodes.jsonl already has arm A rows")
    base = ctx.run_dir / "executors" / "model_alone" / CHECK_TASK
    before = {f.name for f in base.glob("launch-*")}  # earlier tries that logged no rows
    run_study(p, ["A"], "run_study_A.log")
    new = sorted({f.name for f in base.glob("launch-*")} - before, key=_launch_number)
    ids = sorted(ctx.check_layouts["layouts"][CHECK_TASK])
    rows = [r for r in read_log(log) if r.get("condition") == "A"]
    used = sorted({str(r.get("launch_dir")) for r in rows if r.get("status") == "done"})
    p.expect(
        len(new) == 1 and used == [f"model_alone/{CHECK_TASK}/{new[0]}"],
        f"this run made launch folder(s) {new or 'none'}; the arm A rows use {used or 'none'}",
        "not exactly one launch for all arm A rows",
    )
    done = sorted(
        r["layout_id"] for r in rows if r.get("status") == "done" and r.get("score") is not None
    )
    p.expect(
        len(rows) == len(ids) and done == ids,
        f"episodes.jsonl: {len(rows)} arm A row(s); done with a score: {CHECK_TASK} {done}",
        f"expected {len(ids)} done rows with scores, {CHECK_TASK} {ids}",
    )
    launch = base / (new[-1] if new else "launch-1")
    p.data["launch"] = launch.name
    start = _json(launch / "manifest_start.json") or {}
    count = ctx.check_layouts["candidates"][CHECK_TASK]
    others = sorted(set(range(count)) - set(ids))
    abandoned = sorted(start.get("abandoned_layout_ids", []))
    p.expect(
        abandoned == others,
        f"manifest_start.json marks {len(abandoned)} ids abandoned",
        f"manifest_start.json does not mark the other {len(others)} ids abandoned",
    )
    text = _text(launch / "eval.log")
    p.data["server_ports"] = server_ports(text)
    seeds = [ctx.clean(x.strip())[:160] for x in text.splitlines() if "seed" in x.lower()][:5]
    p.see(f"eval.log lines that mention a seed: {seeds or 'none'}")
    p.manual(
        f"Open executors/model_alone/{CHECK_TASK}/{launch.name}/eval.log and confirm the resets "
        f"use seeds {' and '.join(map(str, ids))} (this script does not know RoboDojo's line)."
    )


def _launch_number(name: str) -> int:
    digits = name.removeprefix("launch-")
    return int(digits) if digits.isdigit() else -1


def arm_a_launch(p: Probe) -> Path:
    """The launch folder arm-a-executor made and recorded; a failed expectation if none."""
    name = p.ctx.data_of("arm-a-executor").get("launch")
    p.expect(bool(name), f"arm-a-executor's launch: {name}", "arm-a-executor recorded no launch")
    return p.ctx.run_dir / "executors" / "model_alone" / CHECK_TASK / (name or "missing")


def check_wallx_adapter(p: Probe) -> None:
    ctx = p.ctx
    launch = arm_a_launch(p)
    p.call(f"read executors/model_alone/{CHECK_TASK}/{launch.name} (from arm-a-executor)")
    code = ctx.data_of("arm-a-executor").get("exit_code")
    p.expect(code == 0, f"run_study.py exit code {code}", "the arm A run did not finish cleanly")
    result = _json(launch / "_result.json") or {}
    records = {int(r["layout_id"]): r for r in result.get("details", {}).values()}
    for lid in sorted(ctx.check_layouts["layouts"][CHECK_TASK]):
        record = records.get(lid) or {}
        p.expect(
            record.get("score") is not None and not record.get("error"),
            f"layout {lid}: score {record.get('score')}, error {record.get('error') or 'none'}",
            f"_result.json has no clean score for layout {lid}",
        )
    final = _json(launch / "manifest_final.json")
    unstable = (final or {}).get("unstable_layout_ids", [])
    p.see(f"unstable ids: {unstable}" + ("" if final else " (no final manifest: normal end)"))
    tracebacks = _text(launch / "eval.log").count("Traceback (most recent call last)")
    p.expect(not tracebacks, f"eval.log tracebacks: {tracebacks}", "eval.log shows a Python error")


def camera_lines(p: Probe, log: Path, wants: tuple[str, ...]) -> None:
    name = p.ctx.relative(log) if log.is_relative_to(p.ctx.run_dir) else log.name
    text = _text(log)
    p.expect(bool(text), f"{name}: {'found' if text else 'missing'}", f"{name} is missing")
    for want in wants:
        has = want in text
        p.expect(has, f"{name}: {'has' if has else 'lacks'} `{want}`", f"{name} lacks `{want}`")
    bad = sum(1 for line in text.splitlines() if "not active" in line)
    p.expect(not bad, f"{name}: `not active` on {bad} line(s)", f"{name} says `not active`")


def check_camera_arm_a(p: Probe) -> None:
    log = arm_a_launch(p) / "eval.log"
    p.call(f"read executors/model_alone/{CHECK_TASK}/{log.parent.name}/eval.log")
    camera_lines(p, log, (RENDER_SYNC,))


def planner_run_folders(ctx: Ctx, conditions=PLANNER_CONDITIONS) -> list[tuple[dict, Path]]:
    """(row, run folder) of every done planner row of the executors run."""
    out = []
    for row in read_log(ctx.run_dir / "executors" / "episodes.jsonl"):
        if row.get("condition") in conditions and row.get("status") == "done":
            runs = sorted(
                (ctx.run_dir / "executors" / row.get("attempt_dir", "")).glob("robodojo_*")
            )
            if len(runs) == 1:
                out.append((row, runs[0]))
    return out


def check_camera_planner(p: Probe) -> None:
    ctx = p.ctx
    folder = ctx.data_of("episode-end").get("run_folder")
    p.call("read service.log (the environment log) of episode-end and of the B-P3, C-P3 episodes")
    if not folder:
        p.fail("episode-end recorded no run folder")
    else:
        camera_lines(p, ctx.run_dir / folder / "service.log", (RENDER_SYNC, URA_KIT))
    found = planner_run_folders(ctx)
    arm_c = [run for row, run in found if row["condition"] == "C-P3"]
    p.expect(bool(arm_c), f"{len(arm_c)} arm C run folder(s)", "no arm C episode to read")
    for _, run in found:
        camera_lines(p, run / "service.log", (RENDER_SYNC, URA_KIT))


def gpu_memory(source: str, note: str) -> Callable[[Probe], None]:
    def check(p: Probe) -> None:
        data = p.ctx.data_of(source)
        peak, total = data.get("gpu_peak_mib"), data.get("gpu_total_mib")
        every = data.get("gpu_sample_s")
        p.call(f"read the nvidia-smi samples taken during {source}")
        if peak is None or not total:
            p.fail("no GPU memory samples")
            return
        limit = int(GPU_LIMIT * total)
        p.expect(
            peak <= limit,
            f"peak {peak} MiB of the card's {total} MiB, headroom {total - peak} MiB, over "
            f"{data.get('gpu_samples')} samples every {every} s ({note}); sampling can miss "
            "short peaks",
            f"peak {peak} MiB is above {GPU_LIMIT:.0%} of the card's {total} MiB",
        )

    return check


# --- Single planner episodes through the planner executor ----------------------------------


def layout_path(ctx: Ctx, task: str, lid: int) -> Path:
    layout_set = ctx.check_layouts["layout_set"]
    return ctx.machine.assets_dir / Path(*Path(layout_set).parts[1:]) / f"{task}_{lid}.json"


def unsealed_layout(ctx: Ctx, task: str, lid: int) -> tuple[dict, Path, str]:
    """A one-layout list in sealed_layouts.yaml's format, hashed from disk; never a sealed one."""
    if lid in ctx.sealed["layouts"].get(task, ()):
        raise ConfigError(f"{task} layout {lid} is sealed: never used for checks")
    path = layout_path(ctx, task, lid)
    if not path.is_file():
        raise ConfigError(f"layout file missing: {ctx.check_layouts['layout_set']}/{path.name}")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    layouts = {"layout_set": ctx.check_layouts["layout_set"], "layouts": {task: [lid]},
               "sha256": {task: {lid: sha}}}  # fmt: skip
    return layouts, path, sha


def episode_commands(ctx: Ctx, name: str, condition: str, task: str, lid: int, extra: tuple = (),
                     machine: Machine | None = None, attempt: str = "") -> list[str]:  # fmt: skip
    """For --dry-run: the harness command the planner executor builds for this episode."""
    machine = machine or ctx.machine
    path = layout_path(ctx, task, lid)
    if task in ctx.check_layouts["layouts"]:
        sha = ctx.check_layouts["sha256"][task][lid]
    else:
        sha = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else "<sha256>"
    folder = ctx.run_dir / (attempt or f"{name}/episodes/{condition}/{task}/{lid}/attempt-<k>")
    options = list(machine.planner.get("options") or [])
    try:
        args = planner_command(ctx.cfg, condition, task, path, sha, folder, options)
    except ValueError as error:
        return [f"(not shown: {error})"]
    return [ctx.show([ctx.harness(), *args, *extra])]


def latest_run_folder(folder: Path) -> Path | None:
    attempts = sorted(folder.glob("attempt-*"), key=lambda a: int(a.name.split("-")[1]))
    runs = sorted(attempts[-1].glob("robodojo_*")) if attempts else []
    return runs[0] if len(runs) == 1 else None


def run_episode(p: Probe, name: str, condition: str, task: str, lid: int, *, machine=None,
                layouts=None):  # fmt: skip
    """One episode through the study's planner executor: (row, error, run folder)."""
    ctx = p.ctx
    layouts = layouts or unsealed_layout(ctx, task, lid)[0]
    run_dir = ctx.run_dir / name
    p.call(f"planner executor: {condition} {task} layout {lid} into <run_dir>/{name}")
    executor = ctx.make_planner(ctx.cfg, layouts, machine or ctx.machine, run_dir)
    row = error = None
    try:
        row = executor(Job(condition, task, lid))
    except (InfraError, ConfigError, UsageLimitPause, ValueError) as caught:
        error = caught
    finally:
        executor.close()
    run = latest_run_folder(run_dir / "episodes" / condition / task / str(lid))
    if error is not None:
        p.see(f"executor: {type(error).__name__}: {ctx.clean(str(error))[:300]}")
    if run is not None:
        p.data["run_folder"] = ctx.relative(run)
    return row, error, run


def hung_machine(ctx: Ctx) -> Path:
    folder = ctx.run_dir / "hung-harness"
    folder.mkdir(parents=True, exist_ok=True)
    data = yaml.safe_load(ctx.machine_path.read_text()) or {}
    data["day1_check"] = True
    data["planner"] = {**(data.get("planner") or {}), "harness_guard_s": HUNG_GUARD_S}
    copy = folder / "machine.yaml"
    copy.write_text(yaml.safe_dump(data, sort_keys=False))
    return copy


def check_hung_harness(p: Probe) -> None:
    ctx = p.ctx
    need_model(ctx, CLAUDE_PLANNER)
    copy = hung_machine(ctx)
    p.call(f"copy of the machine file with day1_check: true, harness_guard_s: {HUNG_GUARD_S}")
    p.see(
        f"the {HUNG_GUARD_S} s guard may fire during the environment's start-up, before the "
        "planner starts; that still tests the guard and the cleanup"
    )
    lid = ctx.check_layouts["layouts"][CHECK_TASK][0]
    row, error, _ = run_episode(
        p, "hung-harness", CLAUDE_PLANNER, CHECK_TASK, lid,
        machine=Machine.load(copy), layouts=ctx.check_layouts,
    )  # fmt: skip
    guard = isinstance(error, InfraError) and "harness still running after" in str(error)
    p.expect(
        guard,
        "the guard stopped the harness as an infrastructure fault" if guard else "it did not",
        "the guard did not stop the harness as an infrastructure fault",
    )


def check_time_limit(p: Probe) -> None:
    ctx = p.ctx
    need_model(ctx, CLAUDE_PLANNER)
    _, layout, sha = unsealed_layout(ctx, OUTSIDE_TASK, OUTSIDE_LAYOUT)
    folder = ctx.run_dir / "time-limit"
    attempt = planner._next_attempt(folder)
    options = list(ctx.machine.planner.get("options") or [])
    args = planner_command(ctx.cfg, CLAUDE_PLANNER, OUTSIDE_TASK, layout, sha, attempt, options)
    args += ["--episode-timeout-s", str(TIME_LIMIT_S)]
    host, port = ctx.env_address()
    p.call(f"port probe {host}:{port}")
    if not ctx.sys.port_free(host, port):
        p.fail(f"environment port {port} is taken before the start: leftover processes")
        return
    attempt.mkdir(parents=True)
    start = ctx.sys.monotonic()
    code, _ = p.run(
        [ctx.harness(), *args], log=attempt / "harness.log", timeout=3600,
        env=child_environment(), grace=float(ctx.machine.planner.get("stop_grace_s", 120)),
    )  # fmt: skip
    p.data["harness_wall_s"] = round(ctx.sys.monotonic() - start)
    p.see(f"harness exit code {code} after {p.data['harness_wall_s']} s, start-up included")
    runs = sorted(attempt.glob("robodojo_*"))
    if len(runs) != 1:
        p.fail(f"{len(runs)} run folders in {ctx.relative(attempt)}, expected one")
        return
    p.data["run_folder"] = ctx.relative(runs[0])
    state = (_json(runs[0] / "supervisor.json") or {}).get("state")
    outcome = _json(runs[0] / "native_outcome.json") or {}
    p.expect(state == "finished", f"supervisor.json state {state}", "the state is not `finished`")
    reason = outcome.get("stop_reason")
    p.expect(
        reason == "wall_time_limit", f"stop_reason {reason}", "stop_reason is not wall_time_limit"
    )
    complete = outcome.get("complete")
    p.expect(complete is True, f"complete {complete}", "the final check did not run (complete)")
    p.manual(
        f"In {ctx.relative(runs[0])} (harness.log one folder up, service.log), read the seconds "
        f"from the {TIME_LIMIT_S} s deadline to the process exit and record them; they must be "
        "well under 300 (D45, D46)."
    )


def check_runtime(p: Probe, run: Path) -> None:
    """The environment runtime the harness deployed (deployment.json, fork manager.py:52-53)."""
    record = _json(run / "deployment.json") or {}
    p.call("read deployment.json and its runtime manifest (runtime.json)")
    manifest = _json(Path(record["runtime_manifest"])) if record.get("runtime_manifest") else None
    if not manifest:
        p.fail("deployment.json names no readable runtime manifest")
        return
    p.see(
        f"runtime {record.get('runtime')}, recipe digest {str(record.get('recipe_digest'))[:12]}, "
        f"package version {manifest.get('package_version')}"
    )
    p.expect(
        manifest.get("package_version") == FORK_VERSION,
        f"runtime package version {manifest.get('package_version')}",
        f"the runtime's package is not version {FORK_VERSION}",
    )
    if manifest.get("python"):
        check_fork_files(p, Path(manifest["python"]), "environment runtime")
    else:
        p.fail("the runtime manifest names no Python")


def check_episode_end(p: Probe) -> None:
    need_model(p.ctx, CLAUDE_PLANNER)
    row, error, run = run_episode(p, "episode-end", CLAUDE_PLANNER, OUTSIDE_TASK, OUTSIDE_LAYOUT)
    if error is not None:
        p.fail(f"the episode did not end normally ({type(error).__name__})")
    if run is None:
        p.fail("the harness made no single run folder")
        return
    outcome = _json(run / "native_outcome.json") or {}
    p.expect("native_score" in outcome, "native_outcome.json has an outcome", "no outcome")
    videos = [v for v in run.rglob("episode_*.mp4") if v.parent.name == "videos"]
    p.expect(bool(videos), f"{len(videos)} videos/episode_*.mp4", "no videos/episode_*.mp4")
    for key, want in (
        ("native_unstable", False), ("native_physx_broken", False),
        ("layout_id", OUTSIDE_LAYOUT), ("video_error", None),
    ):  # fmt: skip
        got = outcome.get(key, "missing")
        p.expect(_same(got, want), f"{key}: {got}", f"native_outcome.json {key} is not {want}")
    check_runtime(p, run)


def check_run_settings(p: Probe) -> None:
    folder = p.ctx.data_of("episode-end").get("run_folder")
    p.call(f"read {folder}/result.json `config` (from episode-end)")
    config = (_json(p.ctx.run_dir / folder / "result.json") or {}).get("config") if folder else None
    if not config:
        p.fail("episode-end left no result.json with a resolved config")
        return
    wanted = p.ctx.cfg["planner_run"]
    for key, got, want in (
        ("depth", config.get("depth"), wanted["depth"]),
        ("no_sam3", config.get("no_sam3"), not wanted["sam3"]),
        ("skill_writing", config.get("skill_writing"), wanted["skill_writing"]),
        ("include_extra_task_requirements", config.get("include_extra_task_requirements"),
         wanted["include_extra_task_requirements"]),
    ):  # fmt: skip
        p.expect(_same(got, want), f"{key}: {got}", f"{key} is {got}, planner_run wants {want}")


def without_provider_url(machine: Machine) -> Machine:
    options, words = [], list(machine.planner.get("options") or [])
    while words:  # the row says: no --provider-url
        word = words.pop(0)
        if word == "--provider-url":
            del words[:1]  # its value
        elif not word.startswith("--provider-url="):
            options.append(word)
    return dataclasses.replace(machine, planner={**machine.planner, "options": options})


def check_login_codex(p: Probe) -> None:
    ctx = p.ctx
    need_model(ctx, CODEX_PLANNER)
    p.see("machine options without --provider-url")
    row, error, run = run_episode(p, "login-codex", CODEX_PLANNER, OUTSIDE_TASK, OUTSIDE_LAYOUT,
                                  machine=without_provider_url(ctx.machine))  # fmt: skip
    p.expect(row is not None, "the episode ran" if row else "the episode did not run", "no episode")
    turns = 0
    for line in _text(run / "trajectory.jsonl").splitlines() if run else []:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and record.get("type") in ("AssistantText", "ToolCall"):
            turns += 1
    p.expect(turns > 0, f"trajectory.jsonl: {turns} planner turn records", "no planner turns")


def model_use(run: Path, bridge_log: Path) -> dict:
    """Arm C's robot-model counts, read straight from the files (not planner._model_use)."""
    sessions = [s for s in (run / "actor_sessions").glob("*") if s.is_dir()]
    chunks = 0
    for session in sessions:
        summary = _json(session / "summary.json")
        if summary is None or not isinstance(summary.get("chunks_executed"), int):
            chunks = None
            break
        chunks += summary["chunks_executed"]
    starts = sum(1 for line in _text(bridge_log).splitlines() if MEMORY_START in line)
    return {
        "robot_model_calls": len(sessions),
        "robot_model_chunks": chunks,
        "memory_restarts": max(starts - 1, 0),
    }


def check_planner_executor(p: Probe) -> None:
    ctx = p.ctx
    model = need_model(ctx, CLAUDE_PLANNER)  # C-P3 uses the same planner
    log = ctx.run_dir / "executors" / "episodes.jsonl"
    if any(r.get("condition") in PLANNER_CONDITIONS for r in read_log(log)):
        raise Keep("not rerun: executors/episodes.jsonl already has B-P3 or C-P3 rows")
    run_study(p, list(PLANNER_CONDITIONS), "run_study_planner.log")
    rows = [r for r in read_log(log) if r.get("condition") in PLANNER_CONDITIONS]
    done = [r for r in rows if r.get("status") == "done"]
    p.expect(
        len(rows) == 4 and len(done) == 4,
        f"{len(done)} done of {len(rows)} B-P3 and C-P3 rows",
        "expected four done rows",
    )
    folders = dict((r["key"], run) for r, run in planner_run_folders(ctx))
    for r in done:
        fields = ["planner_turns", "tool_calls", "agent_minutes", "wall_minutes"]
        if r["condition"] == "C-P3":
            fields += ["robot_model_calls", "robot_model_chunks", "memory_restarts"]
        missing = [f for f in fields if r.get(f) is None]
        p.expect(not missing, f"{r['key']}: fields present", f"{r['key']} lacks {missing}")
        reported = r.get("planner_models_reported") or []
        seen = f"{r['key']}: models reported {reported}"
        p.expect(model in reported, seen, f"{model} not reported in {r['key']}")
        if r["condition"] == "C-P3":
            run = folders.get(r["key"])
            counted = model_use(run, run.parent / "bridge.log") if run else {}
            differ = [k for k in counted if counted[k] != r.get(k)] if run else ["run folder"]
            p.expect(
                not differ,
                f"{r['key']}: counted from files {counted}",
                f"{r['key']}: the row differs from actor_sessions/ and bridge.log in {differ}",
            )
    server_logs = sorted((ctx.run_dir / "executors" / "wallx_server").glob("server-*.log"))
    names = [f.name for f in server_logs]
    p.expect(names == ["server-1.log"], f"WallX server logs: {names}", "not one WallX server")
    p.data["server_ports"] = server_ports(*(_text(f) for f in server_logs))
    url = f"http://{planner.LOCALHOST}:{ctx.bridge_port()}/healthz"
    p.call(f"HTTP probe {url}")
    status = ctx.sys.http_status(url)
    p.expect(
        status is None,
        f"bridge port: {'nothing answers' if status is None else status}",
        "a bridge still answers",
    )
    p.see(
        "after each C episode: the executor refuses the next one while a bridge answers; the "
        f"server port {p.data['server_ports'] or '(not in the log)'} is probed by the leftovers "
        "check"
    )


def check_episode_minutes(p: Probe) -> None:
    ctx = p.ctx
    wall = ctx.data_of("arm-a-executor").get("wall_s")
    p.call("read the run times of arm-a-executor and executors/episodes.jsonl")
    p.expect(
        wall is not None,
        f"arm A: one launch of {len(ctx.check_layouts['layouts'][CHECK_TASK])} layouts in one "
        f"batch took {wall} s with start-up",
        "no arm A time recorded",
    )
    rows = [r for r, _ in planner_run_folders(ctx)]
    p.expect(bool(rows), f"{len(rows)} planner rows", "no B-P3 or C-P3 rows")
    for r in rows:
        p.expect(
            r.get("wall_minutes") is not None,
            f"{r['key']}: {r.get('wall_minutes')} min wall, {r.get('agent_minutes')} min agent",
            f"{r['key']} has no minutes",
        )


# --- Leftovers after every check that starts processes -------------------------------------


def process_words(ctx: Ctx) -> tuple[str, ...]:
    envs = (ctx.machine.wallx.get("policy_env"), ctx.machine.model_alone.get("eval_env"))
    return tuple(f"/envs/{name.lower()}/" for name in envs if name) + PROCESS_WORDS


def leftover_processes(p: Probe) -> tuple[int, list[str]]:
    """ps's exit code and the processes that look like a simulator, WallX, harness or planner."""
    own, words = p.ctx.sys.own_pids(), process_words(p.ctx)
    code, out = p.run(PS, timeout=60)
    found = []
    for line in out.splitlines() if code == 0 else []:
        pid, _, args = line.strip().partition(" ")
        if not pid.isdigit() or int(pid) in own:
            continue
        word = next((w for w in words if w in args.lower()), None)
        if word:
            found.append(f"pid {pid} {Path(args.split()[0]).name} ({word})")
    return code, found


def check_leftovers(p: Probe, owner: str) -> None:
    ctx = p.ctx
    code, found = leftover_processes(p)
    waited = 0
    while code == 0 and found and waited < LEFTOVER_WAIT_S:  # helpers that exit on their own
        ctx.sys.sleep(LEFTOVER_POLL_S)
        waited += LEFTOVER_POLL_S
        code, found = leftover_processes(p)
    p.expect(
        code == 0 and not found,
        f"ps: leftover processes {found[:5] or 'none'}",
        "simulator, WallX, harness or planner processes are left: stop them before going on",
    )
    if waited:
        p.see(f"ps: waited {waited} s for processes to exit on their own")
    code, out = p.run(NVSMI_APPS, timeout=60)
    apps = [line for line in out.splitlines() if line.strip()]
    p.expect(
        code == 0 and not apps,
        f"nvidia-smi: {len(apps)} GPU process(es)",
        "processes still use the GPU",
    )
    env_host, env_port = ctx.env_address()
    ports = [("environment port", env_host, env_port)]
    ports.append(("bridge port", planner.LOCALHOST, ctx.bridge_port()))
    ports += [
        ("WallX server port", h, port) for h, port in ctx.data_of(owner).get("server_ports", [])
    ]
    for name, host, port in ports:
        p.call(f"port probe {host}:{port}")
        free = ctx.sys.port_free(host, port)
        p.expect(free, f"{name} {port}: {'free' if free else 'taken'}", f"{name} {port} is taken")


# --- Rows a person must do ------------------------------------------------------------------


def manual(text: str) -> Callable[[Probe], None]:
    def check(p: Probe) -> None:
        p.manual(text)

    return check


def shows_manual(ctx: Ctx) -> list[str]:
    return ["(a person does this row; the step is printed)"]


BASE = ("shell-variables", "machine-driver", "machine-disk", "robodojo-checkout", "assets")
PLANNER_BASE = BASE + ("harness-install", "login-claude")
S0, S1, S2 = "0. Machine", "1. Logins", "2. Simulator version"
S3, S4 = "3. WALL-OSS as the Hybrid robot model", "4. Resources and time"


def shows_episode(name, condition, task, lid, **kw) -> Callable[[Ctx], list[str]]:
    return lambda ctx: [f"planner executor in this process, run dir <run_dir>/{name}:",
                        *episode_commands(ctx, name, condition, task, lid, **kw)]  # fmt: skip


def shows_hung(ctx: Ctx) -> list[str]:
    machine = dataclasses.replace(
        ctx.machine, planner={**ctx.machine.planner, "harness_guard_s": HUNG_GUARD_S}
    )
    lid = ctx.check_layouts["layouts"][CHECK_TASK][0]
    return [
        f"copy of the machine file with day1_check: true, harness_guard_s: {HUNG_GUARD_S}",
        *shows_episode("hung-harness", CLAUDE_PLANNER, CHECK_TASK, lid, machine=machine)(ctx),
    ]


def shows_codex(ctx: Ctx) -> list[str]:
    machine = without_provider_url(ctx.machine)
    return shows_episode(
        "login-codex", CODEX_PLANNER, OUTSIDE_TASK, OUTSIDE_LAYOUT, machine=machine
    )(ctx)


CHECKS = [
    Check("shell-variables", "(not a row) shell variables the executors refuse, D49, D50",
          "auto", 0, check_shell_variables,
          lambda ctx: ["read variable names (no values)"]),
    Check("machine-driver", f"{S0} / Vulkan and driver", "auto", 0, check_driver,
          lambda ctx: [ctx.show(NVSMI_DRIVER), ctx.show(VULKAN)]),
    Check("machine-disk", f"{S0} / Disk", "auto", 0, check_disk,
          lambda ctx: [ctx.show(["df", "-Pk", f]) for f in
                       (ctx.root, ctx.machine.assets_dir, ctx.run_dir)]),
    Check("model-names", f"{S1} / Model names", "manual", 0, check_model_names,
          lambda ctx: ["read planners in configs/study.yaml"]),
    Check("harness-install", f"{S2} / Harness install, planner arms", "auto", 0,
          check_harness_install,
          lambda ctx: [ctx.show([ctx.harness_python(), "-c", IMPORTS]),
                       ctx.show([ctx.harness_python(), "-c", "<FORK_FILES_SCRIPT>", *FORK_FILES])]),
    Check("robodojo-checkout", f"{S2} / RoboDojo at 1c17559, clean tree", "auto", 0,
          check_robodojo_checkout,
          lambda ctx: [ctx.show(["git", "-C", ctx.root, *a]) for a in
                       (["rev-parse", "HEAD"], ["submodule", "status", "--recursive"],
                        ["status", "--porcelain"])]
          + [ctx.show([ctx.harness_python(), "-c", FORK_CHECK, ctx.option("--native-root")
                       or ctx.root])]),
    Check("assets", f"{S2} / Assets at 7289160", "auto", 0, check_assets,
          lambda ctx: [f"(in {ctx.clean(str(ctx.root))}) {ctx.show(c)}"
                       for c in assets_commands(ctx)]),
    Check("layout-files", f"{S2} / Layout files", "auto", 0, check_layout_files,
          lambda ctx: ["count and hash files in the layout set (configs/sealed_layouts.yaml)"]),
    Check("wallx-setup", "(not a row) the executors' WALL-OSS setup check, D49; hashes the "
          "24 GB checkpoint", "auto", 0, check_wallx_setup, wallx_setup_commands),
    Check("login-claude", f"{S1} / Claude plan token through the proxy", "auto", 0,
          check_login_claude, lambda ctx: [ctx.show(login_claude_command(ctx))
                                           + "  (only with CLAUDE_CODE_OAUTH_TOKEN set)"],
          (), True),
    Check("hung-harness", f"{S3} / Hung harness", "auto", 4, check_hung_harness, shows_hung,
          PLANNER_BASE, True),
    Check("time-limit", f"{S3} / Time limit", "auto", 10, check_time_limit,
          shows_episode("time-limit", CLAUDE_PLANNER, OUTSIDE_TASK, OUTSIDE_LAYOUT,
                        extra=("--episode-timeout-s", str(TIME_LIMIT_S)),
                        attempt="time-limit/attempt-<k>"),
          PLANNER_BASE, True),
    Check("arm-a-executor", f"{S2} / Arm A on exact layout ids", "auto", 16,
          check_arm_a_executor, lambda ctx: [ctx.show(run_study_command(ctx, ["A"]))],
          BASE + ("layout-files", "wallx-setup"), True),
    Check("wallx-adapter", f"{S2} / WallX adapter on RoboDojo 1c17559", "derived", 0,
          check_wallx_adapter, lambda ctx: ["(reads arm-a-executor's launch folder)"],
          ("arm-a-executor",)),
    Check("camera-arm-a", f"{S2} / Camera settings, every arm (arm A eval log)", "derived", 0,
          check_camera_arm_a, lambda ctx: ["(reads arm-a-executor's eval.log)"],
          ("arm-a-executor",)),
    Check("gpu-memory-a", f"{S4} / GPU memory, arm A", "derived", 0,
          gpu_memory("arm-a-executor", f"{CHECK_TASK}, 2 layouts in one batch"),
          lambda ctx: ["(reads arm-a-executor's nvidia-smi samples)"], ("arm-a-executor",)),
    Check("episode-end", f"{S2} / Planner-arm episode end", "auto", 17, check_episode_end,
          shows_episode("episode-end", CLAUDE_PLANNER, OUTSIDE_TASK, OUTSIDE_LAYOUT),
          PLANNER_BASE, True),
    Check("run-settings", f"{S1} / Run settings", "derived", 0, check_run_settings,
          lambda ctx: ["(reads episode-end's result.json)"], ("episode-end",)),
    Check("login-codex", f"{S1} / Codex plan login", "auto", 17, check_login_codex,
          shows_codex, BASE + ("harness-install",), True),
    Check("planner-executor", f"{S3} / Planner executor", "auto", 90, check_planner_executor,
          lambda ctx: [ctx.show(run_study_command(ctx, list(PLANNER_CONDITIONS)))],
          PLANNER_BASE + ("layout-files", "wallx-setup", "arm-a-executor", "episode-end"), True),
    Check("camera-planner", f"{S2} / Camera settings, every arm (environment logs)", "derived",
          0, check_camera_planner,
          lambda ctx: ["(reads service.log of episode-end and the B-P3, C-P3 episodes)"],
          ("episode-end", "planner-executor")),
    Check("gpu-memory-c", f"{S4} / GPU memory, arm C", "derived", 0,
          gpu_memory("planner-executor", "whole B-P3 and C-P3 run; arm C is the largest"),
          lambda ctx: ["(reads planner-executor's nvidia-smi samples)"], ("planner-executor",)),
    Check("episode-minutes", f"{S4} / Minutes per episode", "derived", 0, check_episode_minutes,
          lambda ctx: ["(reads arm-a-executor and planner-executor)"],
          ("arm-a-executor", "planner-executor")),
    Check("chunk-length", f"{S3} / Chunk length", "manual", 26, manual(
        "Read the first `infer` reply from the WallX server in an arm C episode (for example "
        "planner-executor's). Pass: 32 actions, matching action_horizon = 32."), shows_manual),
    Check("ee-frame", f"{S3} / End-effector frame", "manual", 26, manual(
        "Start an arm C episode on an unsealed layout; compare the binding's observation "
        "(native_pose of the grasp site) with RoboDojo's own state.{arm}_ee_pose at the same "
        "step. Pass: equal within 1 mm and 0.01 rad."), shows_manual),
    Check("execution", f"{S3} / Execution", "manual", 26, manual(
        "Send the measured native pose back as the target for 16 steps. Pass: the arm stays "
        "within 2 mm; no bounded_ik_rejected or joint-jump rejections."), shows_manual),
    Check("memory", f"{S3} / Memory", "manual", 26, manual(
        "Run 3 consecutive actor_act chunks without planner moves, then one after a planner "
        "move; read the bridge's stderr. Pass: first three: one line `keyframe memory start 1 "
        "... first request`; after the move: `start 2 ... steps since the last request (limit "
        "16)`; no server errors."), shows_manual),
    Check("one-arm", f"{S3} / One-arm call", "manual", 26, manual(
        "actor_act with one arm in active_groups (fork commit 4). Pass: it runs; the other arm "
        "stays within 2 mm of its pose. The checklist records a pass on swap_blocks on "
        "2026-12-16; repeat by hand only if the fork changed."), shows_manual),
    Check("physx-monitor", f"{S3} / PhysX monitor", "manual", 60, manual(
        "Planner episodes on fill_egg_holder and one other task, unsealed layouts, and arm A's "
        "eval log for the same tasks. Pass: `PhysX monitor enabled=True` for fill_egg_holder "
        "and `False` for the other, matching arm A's `[main] PhysX monitor enabled=` line; the "
        "line comes before Isaac Sim's start-up output."), shows_manual),
    Check("gripper", f"{S3} / Gripper", "manual", 26, manual(
        "Compare WallX's predicted gripper with RoboDojo's applied value over one chunk. Pass: "
        "same scale (0 closed to 1 open)."), shows_manual),
    Check("step-instructions", f"{S3} / Step instructions", "manual", 130, manual(
        "5 arm C episodes on tasks outside the 8. Pass: the model reacts to short step "
        "instructions; if it ignores them, report that as a finding (brief, section 7)."),
        shows_manual),
    Check("head-history", f"{S4} / Head-history cost", "manual", 40, manual(
        "Time per capture with and without --head-history-frames 17. Record; flag if over 1 s "
        "per capture."), shows_manual),
    Check("plan-limit", f"{S4} / Plan-limit use", "manual", 300, manual(
        "Episodes per 5-hour window, per planner (all five). Record; then estimate whether 880 "
        "episodes fit 7 days."), shows_manual),
]  # fmt: skip
BY_ID = {c.id: c for c in CHECKS}


def leftovers_of(check: Check) -> Check:
    return Check(
        f"{check.id}.leftovers",
        f"leftover processes and ports after {check.id} (rows 'Arm A on exact layout ids', "
        "'Hung harness', 'Planner executor')",
        "auto", 0, lambda p: check_leftovers(p, check.id),
    )  # fmt: skip


def report_order() -> list[str]:
    order = []
    for check in CHECKS:
        order.append(check.id)
        if check.starts_processes:
            order.append(f"{check.id}.leftovers")
    return order


def dependents(check_id: str) -> set[str]:
    """Every check that needs this one, directly or through others, with their leftovers."""
    found, todo = set(), [check_id]
    while todo:
        current = todo.pop()
        for check in CHECKS:
            if current in check.needs and check.id not in found:
                found.add(check.id)
                todo.append(check.id)
    return found | {f"{i}.leftovers" for i in found}


# --- Running and reporting ------------------------------------------------------------------


def unmet(ctx: Ctx, need: str) -> str | None:
    """Why the result of `need` does not satisfy a check that needs it, or None."""
    result = ctx.results.get(need)
    if result is None:
        return f"needs {need}, which has not run in this run directory"
    if result.get("stale"):
        return f"needs {need}, whose result is stale ({result['stale']}): rerun it"
    if (
        result.get("revision") != ctx.revision
        or result.get("machine_file") != ctx.machine_path.name
    ):
        return f"needs {need}, whose result is from another study commit or machine file"
    if result["status"] == PASS or (result["status"] == MANUAL and result.get("partial")):
        return None
    return f"needs {need}, which is {result['status']}: {result.get('reason') or 'see it'}"


def mark_stale(ctx: Ctx, check_id: str, why: str) -> None:
    """Earlier results that depended on this check no longer count."""
    for other in dependents(check_id) | {f"{check_id}.leftovers"}:
        result = ctx.results.get(other)
        if result is not None and other not in ctx.ran:
            result["stale"] = why


def run_one(ctx: Ctx, check: Check) -> tuple[dict, bool]:
    """Run one check, store its result; (result, whether it ran and may have left processes)."""
    started = ctx.sys.now()
    earlier = ctx.results.get(check.id)
    p = Probe(ctx)
    ran = False
    try:
        partial = False
        blocked = next(filter(None, (unmet(ctx, need) for need in check.needs)), None)
        if blocked:
            status, reason = SKIPPED, blocked
        else:
            ran = True
            try:
                check.run(p)
                status, reason, partial = p.outcome()
            except Skip as skip:
                status, reason, ran = SKIPPED, str(skip), False
            except Keep as keep:
                ran = False
                if earlier is not None:
                    kept = {**earlier, "notes": [*earlier.get("notes", []), ctx.clean(keep)]}
                    ctx.results[check.id] = kept
                    return kept, False
                status = FAIL
                reason = f"{keep}, and the report has no earlier result: use a new --run-dir"
            except KeyboardInterrupt:
                status, reason = FAIL, INTERRUPTED
            except Exception as error:  # a check must never crash the run
                status, reason = FAIL, f"{type(error).__name__}: {error}"
        result = {
            **EMPTY_RESULT,
            "id": check.id,
            "row": check.row,
            "status": status,
            "reason": ctx.clean(reason),
            "todo": [ctx.clean(t) for t in p.todo],
            "partial": partial,
            "commands": [ctx.clean(c) for c in p.commands],
            "observed": [ctx.clean(o) for o in p.observed],
            "data": ctx.clean_data(p.data),
            "started": started.isoformat(timespec="seconds"),
            "ended": ctx.sys.now().isoformat(timespec="seconds"),
            "revision": ctx.revision,
            "machine_file": ctx.machine_path.name,
        }
        json.dumps(result)  # must serialize
    except Exception as error:
        result = {**EMPTY_RESULT, "id": check.id, "row": check.row, "status": FAIL,
                  "reason": f"the result could not be recorded ({type(error).__name__})",
                  "revision": ctx.revision, "machine_file": ctx.machine_path.name}  # fmt: skip
    ctx.results[check.id] = result
    ctx.ran.add(check.id)
    if not check.id.endswith(".leftovers"):
        verb = "failed" if result["status"] == FAIL else "ran again"
        when = result["ended"] or started.isoformat(timespec="seconds")
        mark_stale(ctx, check.id, f"{check.id} {verb} at {when}")
    return result, ran


class Report:
    """<run-dir>/day1_report.json and .md, rewritten after every check."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.json = ctx.run_dir / "day1_report.json"
        self.md = ctx.run_dir / "day1_report.md"
        self.notes: list[str] = []
        ctx.results = {r["id"]: r for r in self.earlier()}
        upstream = ctx.cfg["upstream"]
        self.header = {
            "date": ctx.sys.now().isoformat(timespec="seconds"),
            "machine_file": ctx.machine_path.name,
            "study_revision": ctx.revision,
            "pinned": {
                "robodojo": upstream["robodojo"],
                "xpolicylab": upstream["xpolicylab"],
                "wallx_serving": upstream["wallx_serving"],
                "robodojo_assets": upstream["robodojo_assets"],
                "uni_robot_agent_fork": upstream["uni_robot_agent_fork_commit"],
                "robot_model": upstream["robot_model"],
            },
        }
        self.stopped: str | None = None

    def earlier(self) -> list[dict]:
        """Results of earlier runs into this folder; an unreadable report is kept aside."""
        if not self.json.exists():
            return []
        try:
            checks = json.loads(self.json.read_text())["checks"]
            results = [{**EMPTY_RESULT, **r} for r in checks if isinstance(r.get("id"), str)]
            if any(r["status"] not in (PASS, FAIL, MANUAL, SKIPPED) for r in results):
                raise ValueError("unknown status")
            return results
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            stamp = self.ctx.sys.now().strftime("%Y%m%dT%H%M%S")
            aside = self.json.with_name(f"day1_report.unreadable-{stamp}.json")
            self.json.replace(aside)
            self.notes.append(f"the earlier report could not be read; kept as {aside.name}")
            return []

    def write(self) -> None:
        order = report_order()
        checks = sorted(
            self.ctx.results.values(),
            key=lambda r: order.index(r["id"]) if r["id"] in order else len(order),
        )
        statuses = (PASS, FAIL, MANUAL, SKIPPED)
        counts = {s: sum(1 for r in checks if r["status"] == s) for s in statuses}
        payload = {**self.header, "notes": self.notes, "stopped_after": self.stopped,
                   "counts": counts, "checks": checks}  # fmt: skip
        _write(self.json, json.dumps(payload, indent=2) + "\n")
        _write(self.md, self.markdown(payload))

    def markdown(self, payload: dict) -> str:
        pins = ", ".join(f"{k} {v.split('@')[-1][:9]}" for k, v in payload["pinned"].items())
        counts = ", ".join(f"{n} {s}" for s, n in payload["counts"].items())
        lines = [
            "# Day-1 checks (docs/day1_checklist.md)", "",
            f"- Date: {payload['date']} (this run; each check has its own times)",
            f"- Machine file: {payload['machine_file']}",
            f"- Study commit: {payload['study_revision']}",
            f"- Pinned in configs/study.yaml: {pins}",
            f"- Results: {counts}",
            "- A manual check whose automated parts all passed (marked 'partly manual') "
            "satisfies the checks that need it; a stale result or one from another commit or "
            "machine file does not.",
        ]  # fmt: skip
        lines += [f"- Note: {note}" for note in payload["notes"]]
        if payload["stopped_after"]:
            lines.append(f"- Stopped after {payload['stopped_after']} failed")
        lines += ["", "| Id | Status | Reason or step |", "|---|---|---|"]
        for r in payload["checks"]:
            why = r["reason"] if r["status"] != MANUAL else " ".join(r["todo"])
            lines.append(f"| {r['id']} | {status_text(r)} | {why.replace('|', '/')} |")
        for r in payload["checks"]:
            lines += ["", f"## {r['id']}: {status_text(r)}", "", f"Row: {r['row']}  ",
                      f"Time: {r['started']} to {r['ended']}, commit {r['revision'] or '?'}, "
                      f"machine file {r['machine_file'] or '?'}"]  # fmt: skip
            if r["reason"]:
                lines.append(f"Reason: {r['reason']}")
            for title, items in (("Notes", r["notes"]), ("Commands", r["commands"]),
                                 ("Observed", r["observed"]),
                                 ("To do (a person)", r["todo"])):  # fmt: skip
                if items:
                    lines += ["", f"{title}:"] + [f"- {item}" for item in items]
        return "\n".join(lines) + "\n"


def status_text(result: dict) -> str:
    text = "partly manual" if result["status"] == MANUAL and result.get("partial") else ""
    text = text or result["status"]
    return f"{text} (stale: {result['stale']})" if result.get("stale") else text


def _write(path: Path, text: str) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text)
    temporary.replace(path)


def echo(result: dict) -> None:
    why = result["reason"] or (result["observed"][-1] if result["observed"] else "")
    print(f"[{result['status']:>7}] {result['id']}: {why}", flush=True)
    for step in result["todo"]:
        print(f"          to do: {step}", flush=True)


def study_revision(ctx: Ctx) -> str:
    """The study commit; with local changes, plus a digest of them."""
    code, head = ctx.sys.run(["git", "-C", ROOT, "rev-parse", "HEAD"], timeout=60)
    if code != 0:
        return "unknown"
    _, status = ctx.sys.run(["git", "-C", ROOT, "status", "--porcelain"], timeout=60)
    if not status.strip():
        return head.strip()
    _, diff = ctx.sys.run(["git", "-C", ROOT, "diff", "HEAD"], timeout=60)
    digest = hashlib.sha256((status + diff).encode()).hexdigest()[:8]
    return f"{head.strip()}+changes-{digest}"


def not_run(ctx: Ctx, check: Check, why: str) -> None:
    """A check left out after a stop: keep its earlier evidence, or record it as skipped."""
    earlier = ctx.results.get(check.id)
    if earlier is not None:
        notes = [n for n in earlier.get("notes", []) if not n.startswith("not run on ")]
        earlier["notes"] = [*notes, f"not run on {ctx.sys.now().date()}: {why}"]
        return
    now = ctx.sys.now().isoformat(timespec="seconds")
    ctx.results[check.id] = {**EMPTY_RESULT, "id": check.id, "row": check.row, "reason": why,
                             "started": now, "ended": now, "revision": ctx.revision,
                             "machine_file": ctx.machine_path.name}  # fmt: skip


def run_checks(ctx: Ctx, plan: list[Check]) -> int:
    ctx.run_dir.mkdir(parents=True, exist_ok=True)
    ctx.revision = study_revision(ctx)
    report = Report(ctx)
    for note in report.notes:
        print(f"note: {note}")
    report.write()
    try:
        for i, check in enumerate(plan):
            if report.stopped:
                not_run(ctx, check, f"stopped after {report.stopped}")
                report.write()
                continue
            result, ran = run_one(ctx, check)
            report.write()
            echo(result)
            if result["status"] == FAIL and any(check.id in c.needs for c in plan[i + 1 :]):
                report.stopped = check.id
            if check.starts_processes and ran:
                leftovers, _ = run_one(ctx, leftovers_of(check))
                echo(leftovers)
                if leftovers["status"] == FAIL:
                    report.stopped = report.stopped or leftovers["id"]
            if result["reason"] == INTERRUPTED:
                report.stopped = check.id
            report.write()
    except KeyboardInterrupt:  # between checks: what finished is already written
        report.stopped = report.stopped or "an interrupt"
        report.write()
    print(f"report: {report.md}")  # the console may show the real path
    return 1 if any(r["status"] == FAIL for r in ctx.results.values()) else 0


def dry_run(ctx: Ctx, plan: list[Check]) -> None:
    print("Commands only; nothing runs. Not shown: what run_study.py and the executors start "
          "themselves (RoboDojo's launcher, the WallX server, the bridge).")  # fmt: skip
    for check in plan:
        print(f"{check.id}  [{check.kind}, ~{check.gpu_min:g} GPU min]  {check.row}")
        if check.needs:
            print(f"    needs: {', '.join(check.needs)}")
        try:
            lines = check.shows(ctx)
        except (ConfigError, KeyError, OSError) as error:
            lines = [f"(cannot show the command: {error})"]
        for line in lines:
            print(f"    {ctx.clean(line)}")
        if check.starts_processes:
            print(f"    then {check.id}.leftovers: {ctx.show(PS)}; {ctx.show(NVSMI_APPS)}; "
                  "port probes (environment, bridge, WallX server)")  # fmt: skip


def print_list() -> None:
    print("Rough GPU minutes are estimates (A8 smoke timings: arm A 2 layouts 16 min, Direct "
          "episode 17 min, Hybrid episode 26 min).")  # fmt: skip
    print(f"{'id':<20} {'kind':<8} {'~GPU min':>8}  row")
    for check in CHECKS:
        print(f"{check.id:<20} {check.kind:<8} {check.gpu_min:>8g}  {check.row}")
    total = sum(c.gpu_min for c in CHECKS if c.kind != "manual")
    print(f"automated checks: about {total:g} GPU minutes if every one runs")


def select(only: list[str] | None, skip: list[str] | None) -> list[Check]:
    def ids(values):
        found = [i for v in values or [] for i in v.split(",") if i]
        if unknown := [i for i in found if i not in BY_ID]:
            raise SystemExit(f"unknown check ids {unknown}; see --list")
        return set(found)

    chosen, dropped = ids(only), ids(skip)
    return [c for c in CHECKS if (not chosen or c.id in chosen) and c.id not in dropped]


def load_ctx(args, system: System, make_planner: Callable | None, cfg: dict | None) -> Ctx:
    run_dir = args.run_dir.expanduser().resolve()
    if run_dir.is_relative_to(ROOT.resolve()):
        raise SystemExit(
            f"--run-dir {args.run_dir} is inside the study repo (results/ is for sealed runs "
            "only, D51): use a folder outside it, such as /data/runs/day1-<date>"
        )
    try:
        machine = Machine.load(args.machine)
    except (ConfigError, OSError) as error:
        raise SystemExit(f"machine file: {error}") from None
    sealed = yaml.safe_load((ROOT / "configs/sealed_layouts.yaml").read_text())
    checks = yaml.safe_load((ROOT / "configs/check_layouts.yaml").read_text())
    for task, ids in checks["layouts"].items():
        if set(ids) & set(sealed["layouts"].get(task, ())):
            raise SystemExit(f"configs/check_layouts.yaml has sealed {task} layouts")
    return Ctx(
        machine=machine,
        machine_path=args.machine.expanduser().resolve(),
        run_dir=run_dir,
        sys=system,
        cfg=cfg or yaml.safe_load((ROOT / "configs/study.yaml").read_text()),
        sealed=sealed,
        check_layouts=checks,
        make_planner=make_planner or planner.make_planner_executor,
    )


STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def stop_on_signals() -> None:
    """Ctrl-C, SIGTERM and SIGHUP stop the checks once, as run_study.py does; later signals are
    ignored, so they cannot cut short the stopping of the processes a check started."""

    def interrupt(signum, frame):
        for sig in STOP_SIGNALS:
            signal.signal(sig, signal.SIG_IGN)
        raise KeyboardInterrupt

    for sig in STOP_SIGNALS:
        signal.signal(sig, interrupt)


def main(argv=None, system: System | None = None, make_planner=None, cfg=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--machine", type=Path, help="machine file, e.g. configs/machine.local.yaml")
    p.add_argument("--run-dir", type=Path, help="a new folder outside this repo")
    p.add_argument("--only", nargs="+", metavar="ID", help="run only these checks")
    p.add_argument("--skip", nargs="+", metavar="ID", help="leave out these checks")
    p.add_argument("--list", action="store_true", help="list the checks and GPU minutes")
    p.add_argument("--dry-run", action="store_true", help="print the commands, run nothing")
    args = p.parse_args(argv)
    if args.list:
        print_list()
        return 0
    if args.machine is None or args.run_dir is None:
        p.error("--machine and --run-dir are required (except with --list)")
    plan = select(args.only, args.skip)
    ctx = load_ctx(args, system or System(), make_planner, cfg)
    if args.dry_run:
        dry_run(ctx, plan)
        return 0
    if system is None:
        stop_on_signals()
    return run_checks(ctx, plan)


if __name__ == "__main__":
    sys.exit(main())
