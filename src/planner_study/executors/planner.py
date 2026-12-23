"""Run one arm B or C episode through the uni-robot-agent fork (a runner.Executor).

Every call runs one episode in a new attempt folder,
`<run_dir>/episodes/<condition>/<task>/<layout_id>/attempt-<k>/`, so a rerun never reads an
earlier attempt's files (D47). `k` counts folders, not the runner's attempts: a usage-limit pause
also leaves one. The harness runs with `--deploy local` and makes exactly one run folder,
`robodojo_<time>_<hex>`, inside it (fork `services/deployment/manager.py:100-105`, `:126`). Its
environment server listens on `--env-port` (default 18760, fork
`integrations/robodojo/deployment.py:124`); a port taken before an episode means leftover
processes, a setup error (after an episode it is only logged: the next episode's check stops the
run, and a finished episode's result is never dropped).

Arm C's WALL-OSS model: the executor owns one WallX server, started on the first arm C job with
the server script arm A's launch uses (XPolicyLab `policy/WallX/setup_eval_policy_server.sh`,
as RoboDojo's `scripts/internal/run_policy_eval.sh` starts it), from the same checked setup
(machine.wallx_setup), on a free port. The bridge always uses the evaluation id
"uni-robot-agent" (fork `services/actor/backends/xpolicylab/client.py:56`), so one server serves
every episode in turn. It must answer before each arm C episode, or the run stops (ConfigError):
a dead model server must not turn into many failures. After an arm C episode that did not end
normally, or that the time limit cut off, the server is stopped with its process group and a
fresh one starts for the next episode, as the fork's docs advise after a failed or uncertain call
(docs/services.md, "Ownership and recovery"). An episode in which a robot-model call failed on
the model side is not a valid arm C episode: the fork hands the failure to the planner as a
failed tool result and the run looks normal, so the executor reads each call's summary.json and
raises InfraError (MODEL_ERROR_TYPES). `close()` stops the server; so does interpreter exit.
Its logs are `<run_dir>/wallx_server/server-<k>.log`.

Each arm C episode also starts one bridge (D36) from the committed template
`configs/wallx_bridge.toml`; the executor adds only machine values (xpolicylab_root,
upstream_url, the [http] table) and memory_task_id = the episode's task, as the fork's example
says (`examples/services/xpolicylab_wallx_x5_ee.toml:4`), and stops it after the episode. A
bridge that exits before it is healthy is a setup error (wrong bridge_python, missing module).

After every attempt, once its processes are stopped, the executor deletes Isaac Sim's Kit caches
from the run folder (KIT_CACHES under `environment/kit/`; `kit.log` stays): about 0.8 GB of an
episode's 1.5 GB, rebuilt by Kit on its next start and read by no check or analysis (D54).

Every process runs in its own process group and is stopped with it (SIGTERM, then SIGKILL), and
keeps 127.0.0.1 and localhost off any proxy (NO_PROXY). Upstream error text is stored without
machine paths (machine.scrub).

Besides the result (outcomes.planner_result), each row records (analysis plan section 4), from
the run folder's result.json (fork artifacts/run.py:40-64) and supervisor.json: planner_model
(the model string the harness was given), planner_models_reported (model names in the
provider's replies, from the archived exchanges), agent_backend, reasoning_effort and
supervisor_state (`episode_timeout` is D45's backstop); and for arm C robot_model_errors.

Settings under `planner:` in the machine file (none changes what an episode runs with):
  harness                 the fork's `uni-robot-agent` executable (required)
  options                 extra harness options, only those in ura.MACHINE_FLAGS (default none)
  bridge_python           a Python with the fork installed, to run the bridge (arm C)
  bridge_port             the bridge's HTTP port (default 8601)
  bridge_start_timeout_s  how long the bridge may take to pass its health check (default 120)
  server_start_timeout_s  how long the WallX server may take to answer (default 600, as
                          RoboDojo's run_policy_eval.sh waits)
  harness_guard_s         wall-clock limit for one harness run (default and minimum GUARD_S;
                          lower only with day1_check: true)
  stop_grace_s            time a process group gets after SIGTERM before SIGKILL (default 120)
  usage_limit_wait_s      wait after a plan usage limit before the episode reruns (default 3600)
Arm C also uses the machine's `wallx` section (machine.py).
"""

from __future__ import annotations

import atexit
import contextlib
import gzip
import json
import logging
import re
import shutil
import socket
import subprocess
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from pathlib import Path

from planner_study.executors.machine import (
    ACTION_TYPE,
    BENCHMARK,
    CKPT_LABEL,
    ENV_CFG,
    GPU_ENV,
    ROBODOJO_PREFIXES,
    SEED,
    STOP_GRACE_S,
    WALLX_ENV,
    Machine,
    check_environment,
    child_environment,
    layout_file,
    machine_places,
    require_kit_eula,
    scrub,
    stop_group,
    wallx_setup,
)
from planner_study.outcomes import planner_result
from planner_study.runner import ConfigError, InfraError, Job, UsageLimitPause
from planner_study.ura import ARM_PROFILE, planner_command

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
BRIDGE_TEMPLATE = ROOT / "configs" / "wallx_bridge.toml"
# The guard only fires if the harness's own deadlines failed. One run can take: the 3 h episode
# budget (fork cli.py:186-189, D39), the supervisor's 300 s grace after it (manager.py:20, D45),
# environment start-up, which the budget excludes (up to 900 s, deployment/config.py:206), and
# stopping the evaluator and environment (30 s each, config.py:207). That is 12,060 s; 4 h
# leaves about 39 minutes to spare.
GUARD_S = 4 * 3600
DEFAULTS = {
    "options": [],
    "bridge_port": 8601,
    "bridge_start_timeout_s": 120,
    "server_start_timeout_s": 600,
    "harness_guard_s": GUARD_S,
    "stop_grace_s": STOP_GRACE_S,
    "usage_limit_wait_s": 3600,
}
LOCALHOST = "127.0.0.1"
ENV_PORT = 18760  # the fork's default environment port
KIT_CACHES = ("cache", "global_cache", "derived_data")  # under <run folder>/environment/kit (D54)
BRIDGE_MODULE = "uni_robot_agent.services.actor.server"  # fork docs/services.md:426-428
SERVER_TASK = "uni-robot-agent"  # only printed: WallX's model.py reads no task name
# Bridge settings that differ by machine or episode; the template must leave them out.
MACHINE_BRIDGE_KEYS = ("xpolicylab_root", "upstream_url", "memory_task_id", "http")
# Inherited variables that move a planner off its plan login or change what it runs with:
# provider keys, endpoints and settings (an API key wins over the plan token, patch 0001), the
# fork's own settings (`UNI_ROBOT_AGENT_*`, fork config.py:31-33; machine settings go in
# `options` instead), RoboDojo's and the GPU choice (machine.py). The Claude plan token is the
# one Claude Code variable the study needs.
PLANNER_ENV = GPU_ENV + ("OPENAI_API_KEY", "OPENAI_BASE_URL", "MAX_THINKING_TOKENS")
PLANNER_ENV_PREFIXES = ROBODOJO_PREFIXES + (
    "UNI_ROBOT_AGENT_",
    "CODEX_",
    "ANTHROPIC_",
    "CLAUDE_CODE_",
)
PLANNER_ENV_ALLOWED = ("CLAUDE_CODE_OAUTH_TOKEN",)
# A robot-model call that failed on the model side. The fork's ActorRunner.run records any
# exception inside a call as stop_reason "error" with error_type and error_stage in the call's
# summary.json (tools/hybrid/runner.py:159-160); actor_act then gives the planner a failed tool
# result (provider.py:97) and the run otherwise looks valid. The planner's own bad arguments are
# refused before the call's folder exists (runner.py:34-53, RequestRejected), so they leave no
# summary. Stage "actor" also covers the environment's capture and execution (errors wrapped as
# EnvironmentRequestError, services/environment/client.py:274-281) and an episode that has ended
# (RequestRejected, integrations/prepared_episode.py:52-54); neither is the model. Only the
# actor client raises these (services/actor/client.py:89-140): HttpCallError (the bridge
# refused or failed the inference), ActorUncertain (no valid reply) and RuntimeError "Actor
# session failed" or "Actor client is closed" (an earlier failure poisoned the session).
MODEL_ERROR_TYPES = ("HttpCallError", "ActorUncertain")
MODEL_RUNTIME_ERRORS = ("Actor session failed", "Actor client is closed")
# Codex's error code for a plan usage limit, and its thread ids (D68).
CODEX_LIMIT = "usage_limit_exceeded"
THREAD_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
# One stderr line per WALL-OSS memory start (fork actor/backends/xpolicylab/kfmem.py:59-60).
MEMORY_START = re.compile(
    r"\[uni-robot-agent\] WALL-OSS keyframe memory start \d+ \(.*?\) at step \d+: (.*)"
)


def _json_lines(path: Path) -> Iterator[dict]:
    """The JSON objects in a log, skipping lines that are not one (a cut-off last line)."""
    with open(path, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict):
                yield value


def usage_limit_reached(run_folder: Path, sessions: Path | None = None) -> bool:
    """Whether the planner's plan login hit its usage limit during this run (D47 step 2, D68).

    Codex only: the harness records such a run as a planner that stopped early and drops the
    reason. Codex's own session log keeps it, in the error of its last task_complete event. The
    log's file name ends with the thread id that the run's trajectory records as agent_id.
    How a Claude plan limit appears is still unknown, so for Claude planners this is False.
    """
    for event in _codex_events(run_folder, sessions):
        error = event["payload"].get("error")
        if isinstance(error, dict) and error.get("codex_error_info") == CODEX_LIMIT:
            return True
    return False


def _codex_events(run_folder: Path, sessions: Path | None = None) -> Iterator[dict]:
    """This run's events in Codex's own session logs (none for Claude planners)."""
    sessions = sessions or Path.home() / ".codex" / "sessions"  # CODEX_HOME is refused
    trajectory = run_folder / "trajectory.jsonl"
    if not trajectory.is_file() or not sessions.is_dir():
        return
    threads = {event.get("agent_id") for event in _json_lines(trajectory)}
    for thread in threads:
        if isinstance(thread, str) and THREAD_ID.fullmatch(thread):
            for log in sessions.glob(f"*/*/*/rollout-*-{thread}.jsonl"):
                for event in _json_lines(log):
                    if isinstance(event.get("payload"), dict):
                        yield event


def http_status(url: str) -> int | None:
    """The HTTP status a URL answers with, or None if nothing answers. Ignores proxy settings."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=5) as reply:
            return reply.status
    except urllib.error.HTTPError as error:
        return error.code
    except OSError:
        return None


def port_free(host: str, port: int) -> bool:
    """Whether a server could listen on host:port now (as the fork's require_free_port)."""
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def free_port() -> int:
    """A port nothing listens on, as XPolicyLab's utils/get_free_port.sh picks one."""
    with socket.socket() as sock:
        sock.bind(("", 0))
        return sock.getsockname()[1]


def bridge_template(path: Path, cfg: Mapping) -> str:
    """The bridge template's text, after checking it against study.yaml."""
    try:
        text = path.read_text()
        data = tomllib.loads(text)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"bridge template {path.name}: {error}") from error
    upstream = cfg["upstream"]
    if data.get("upstream_revision") != upstream["xpolicylab"]:
        raise ConfigError(f"bridge template {path.name}: upstream_revision differs from study.yaml")
    if data.get("checkpoint_sha256") != upstream["wallx_checkpoint_sha256"]:
        raise ConfigError(f"bridge template {path.name}: checkpoint_sha256 differs from study.yaml")
    if data.get("keyframe_memory") is not True:
        raise ConfigError(f"bridge template {path.name}: keyframe_memory must be true (D36)")
    if present := [key for key in MACHINE_BRIDGE_KEYS if key in data]:
        raise ConfigError(f"bridge template {path.name}: leave out {present}")
    return text


def bridge_config(
    template: str, task: str, xpolicylab_root: Path, upstream_url: str, port: int
) -> str:
    """One episode's bridge config: the checked template plus machine values and the task."""
    head = (
        "# Machine and episode values, added by planner_study.executors.planner.\n"
        f"xpolicylab_root = {json.dumps(str(xpolicylab_root))}\n"
        f"upstream_url = {json.dumps(upstream_url)}\n"
        f"memory_task_id = {json.dumps(task)}\n\n"
    )
    return head + template + f'\n[http]\nhost = "{LOCALHOST}"\nport = {int(port)}\n'


def _option(options: list[str], flag: str) -> str | None:
    """The value of `--flag value` or `--flag=value` in options (checked by ura)."""
    for i, word in enumerate(options):
        if word == flag and i + 1 < len(options):
            return options[i + 1]
        if word.startswith(flag + "="):
            return word.split("=", 1)[1]
    return None


def trim_kit_caches(attempt: Path) -> int:
    """Delete Kit's cache folders from the attempt's run folders; the bytes removed (D54).

    Only real folders at exactly `robodojo_*/environment/kit/<KIT_CACHES>` inside the attempt are
    removed: no part of the path below the attempt may be a link, so a cache shared through a
    link is never touched. Nothing raises: a failure is logged and the episode's own result or
    error stands.
    """
    removed = 0
    try:
        top = attempt.resolve()
        for run in sorted(attempt.glob("robodojo_*")):
            for name in KIT_CACHES:
                folder = run / "environment" / "kit" / name
                parts = (run, run / "environment", run / "environment" / "kit", folder)
                try:
                    if any(p.is_symlink() for p in parts) or not folder.is_dir():
                        continue
                    if not folder.resolve().is_relative_to(top):
                        continue
                    size = 0
                    for f in folder.rglob("*"):
                        with contextlib.suppress(OSError):
                            if f.is_file() and not f.is_symlink():
                                size += f.stat().st_size
                    shutil.rmtree(folder)
                    removed += size
                except OSError as error:
                    logger.warning("could not delete the Kit cache %s: %s", name, error)
    except Exception as error:  # never replace the episode's result or error
        logger.warning("Kit cache cleanup failed: %s", error)
    return removed


def _next_attempt(folder: Path) -> Path:
    k = 1
    while (folder / f"attempt-{k}").exists():
        k += 1
    return folder / f"attempt-{k}"


def _json_or_none(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _model_use(run_folder: Path, bridge_log: Path) -> dict:
    """Arm C's robot-model use (A12) and WALL-OSS memory restarts (D15, A9)."""
    # Each actor_act call that passes its argument checks gets one actor_sessions/<id>/ folder,
    # and summary.json is written when the call ends, even after an error (fork
    # tools/hybrid/runner.py:48-53, :162-165). chunks_executed counts the chunks whose
    # execution started (runner.py:137). A missing summary leaves the chunk count unknown.
    sessions = sorted(p for p in (run_folder / "actor_sessions").glob("*") if p.is_dir())
    summaries = [_json_or_none(session / "summary.json") for session in sessions]
    chunks = None if None in summaries else sum(s.get("chunks_executed", 0) for s in summaries)
    log = bridge_log.read_text(errors="replace") if bridge_log.is_file() else ""
    reasons = [m.group(1) for m in map(MEMORY_START.search, log.splitlines()) if m]
    return {
        "robot_model_calls": len(sessions),
        "robot_model_chunks": chunks,
        "robot_model_errors": sum(1 for s in summaries if s and _model_failed(s)),
        "memory_restarts": max(len(reasons) - 1, 0),
        "memory_restart_reasons": reasons[1:],
    }


def _model_failed(summary: Mapping) -> bool:
    """Whether one actor_act call failed on the model side (MODEL_ERROR_TYPES)."""
    if summary.get("stop_reason") != "error" or summary.get("error_stage") != "actor":
        return False
    kind = summary.get("error_type")
    message = str(summary.get("error") or "")
    return kind in MODEL_ERROR_TYPES or (
        kind == "RuntimeError" and any(text in message for text in MODEL_RUNTIME_ERRORS)
    )


def _tool_calls(run_folder: Path) -> int | None:
    # The harness writes the agent's tool-call count only in the trajectory's SessionEnd record
    # (fork session.py:911-916, events/core.py:58, events/subscribers.py:206), not result.json.
    path = run_folder / "trajectory.jsonl"
    count = None
    if path.is_file():
        with open(path, errors="replace") as lines:
            for line in lines:
                if '"SessionEnd"' in line:  # cheap filter; most lines are tool output
                    with contextlib.suppress(json.JSONDecodeError):
                        record = json.loads(line)
                        if record.get("type") == "SessionEnd":
                            count = record.get("tool_calls")
    return count


def _descriptives(run_folder: Path, wall_s: float) -> dict:
    """Section 4's descriptive fields; None where the harness wrote nothing."""
    result = _json_or_none(run_folder / "result.json") or {}
    supervisor = _json_or_none(run_folder / "supervisor.json") or {}
    elapsed = result.get("elapsed_s")  # agent time, without start-up (fork artifacts/run.py:67)
    return {
        "agent_minutes": None if elapsed is None else round(elapsed / 60, 2),
        "wall_minutes": round(wall_s / 60, 2),
        "planner_turns": result.get("turns_used"),  # artifacts/run.py:62
        "tool_calls": _tool_calls(run_folder),
        "planner_model": result.get("model"),  # artifacts/run.py:42, the --model given
        "planner_models_reported": _reported_models(run_folder, result.get("provider_log_path")),
        "agent_backend": result.get("agent_backend"),  # artifacts/run.py:41
        # artifacts/run.py:64; always "none" for Claude planners, whose level is another option
        "reasoning_effort": result.get("reasoning_effort"),
        "reasoning_effort_sent": _effort_sent(run_folder, result.get("provider_log_path")),
        "supervisor_state": supervisor.get("state"),  # outcomes.py reads the same file
    }


def _reported_models(run_folder: Path, log: str | None) -> list[str] | None:
    """The model names the provider put in its replies, from the harness's archived exchanges.

    The harness's model gateway keeps each exchange's response body in
    `<provider_log_path>/exchange_<n>/response.training.body.gz` (fork
    provider/recording/exchanges.py:113-128, 237-238); `provider_log_path` is in result.json
    (`claude_messages` or `codex_responses`). The name is `message.model` in a Messages
    `message_start` event, `response.model` in a Responses event, or `model` in a JSON body.
    None if nothing was archived.
    """
    if not log:
        return None
    names: set[str] = set()
    for exchange in sorted((run_folder / log).glob("exchange_*")):
        for file in ("response.training.body.gz", "response.body.gz"):
            path = exchange / file
            if path.is_file():
                with contextlib.suppress(OSError, EOFError, gzip.BadGzipFile):
                    names.update(_models_in(gzip.decompress(path.read_bytes())))
                break
    return sorted(names) or None


def _effort_sent(run_folder: Path, log: str | None) -> list[str] | None:
    """The thinking levels the planner's requests asked for (D69); None if nothing shows one.

    Claude: `output_config.effort` in the requests the harness archived. Codex: `effort` in the
    turn_context events of its own session log.
    """
    levels = set()
    for exchange in sorted((run_folder / log).glob("exchange_*")) if log else ():
        with contextlib.suppress(OSError, EOFError, ValueError):
            body = json.loads(gzip.decompress((exchange / "request.provider.json.gz").read_bytes()))
            config = body.get("output_config") if isinstance(body, dict) else None
            levels.add(config.get("effort") if isinstance(config, dict) else None)
    for event in _codex_events(run_folder):
        if event.get("type") == "turn_context":
            levels.add(event["payload"].get("effort"))
    return sorted(level for level in levels if isinstance(level, str)) or None


def _models_in(body: bytes) -> set[str]:
    text = body.decode(errors="replace")
    try:
        events = [json.loads(text)]
    except ValueError:  # a server-sent event stream
        events = []
        for line in text.splitlines():
            if line.startswith("data:"):
                with contextlib.suppress(ValueError):
                    events.append(json.loads(line[5:]))
    names = set()
    for event in events:
        if isinstance(event, dict):
            for part in (event, event.get("message"), event.get("response")):
                if isinstance(part, dict) and isinstance(part.get("model"), str):
                    names.add(part["model"])
    return names


class WallXServer:
    """Arm C's WallX model server: started once, checked before each episode, restarted after
    an episode that did not end normally."""

    def __init__(self, executor: PlannerExecutor):
        self.x = executor
        self.process = None
        self.wallx = None  # the checked setup, once started
        self.port: int | None = None
        self.starts = 0
        self.log = ""  # the current server's log, relative to the run folder

    @property
    def url(self) -> str:
        return f"ws://{LOCALHOST}:{self.port}"

    def answers(self) -> bool:
        # A WebSocket server answers a plain HTTP request with an error status (426): any
        # status means it is up. Its port opens only after the model has loaded.
        return (
            self.process is not None
            and self.process.poll() is None
            and self.x.http_status(f"http://{LOCALHOST}:{self.port}/") is not None
        )

    def ensure(self) -> None:
        """Start the server if none runs; stop the run if it does not answer."""
        if self.process is None:
            self._start()
        elif not self.answers():
            self.stop()
            raise ConfigError(f"the WallX server stopped answering; see {self.log}")

    def _start(self) -> None:
        x = self.x
        wallx = self.wallx = wallx_setup(x.cfg, x.machine, x.run)
        self.starts += 1
        self.port = x.free_port()
        self.log = f"wallx_server/server-{self.starts}.log"
        (x.run_dir / "wallx_server").mkdir(parents=True, exist_ok=True)
        atexit.register(self.stop)  # backstop if close() is never called; first, so it covers
        command = [
            "bash", "setup_eval_policy_server.sh",
            BENCHMARK, SERVER_TASK, CKPT_LABEL, ENV_CFG, ACTION_TYPE, str(SEED),
            str(wallx.gpu), wallx.policy_env, str(self.port), LOCALHOST,
        ]  # fmt: skip
        with open(x.run_dir / self.log, "wb") as log:
            self.process = x.popen(
                command,
                cwd=wallx.policy_dir,
                env=wallx.environment(),
                stdin=subprocess.DEVNULL,  # a prompt fails at once, never hangs (D56)
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        deadline = x.clock() + x.settings["server_start_timeout_s"]
        while not self.answers():
            if self.process.poll() is not None or x.clock() >= deadline:
                self.stop()
                raise ConfigError(f"the WallX server did not start; see {self.log}")
            x.sleep(1)

    def stop(self) -> None:
        """Stop the server's process group; the handle is kept until that has finished."""
        if self.process is not None:
            x = self.x
            stop_group(self.process, x.settings["stop_grace_s"], clock=x.clock, sleep=x.sleep)
            self.process = None
        atexit.unregister(self.stop)


class PlannerExecutor:
    """An executor for planner conditions (arms B and C). `cfg` is configs/study.yaml."""

    def __init__(self, cfg, sealed, machine: Machine, run_dir, **hooks):
        self.cfg, self.sealed, self.machine = cfg, sealed, machine
        self.run_dir = Path(run_dir)
        self.arms = {c["id"]: c["arm"] for c in cfg["conditions"]}
        self.settings = {**DEFAULTS, **machine.planner}
        if not self.settings.get("harness"):
            raise ConfigError("machine file: planner needs ['harness']")
        if self.settings["harness_guard_s"] < GUARD_S and not machine.day1_check:
            raise ConfigError(f"planner.harness_guard_s below {GUARD_S} needs day1_check: true")
        self.popen = hooks.get("popen", subprocess.Popen)
        self.run = hooks.get("run", subprocess.run)  # git, for the WALL-OSS setup check
        self.clock = hooks.get("clock", time.monotonic)
        self.sleep = hooks.get("sleep", time.sleep)
        self.http_status = hooks.get("http_status", http_status)
        self.port_free = hooks.get("port_free", port_free)
        self.free_port = hooks.get("free_port", free_port)
        self.template = Path(hooks.get("bridge_template", BRIDGE_TEMPLATE))
        self.server = WallXServer(self)
        self.places = machine_places(machine, self.run_dir)  # to keep paths out of messages

    def close(self) -> None:
        """Stop arm C's WallX server, if one runs."""
        self.server.stop()

    def __call__(self, job: Job) -> dict:
        arm = self.arms.get(job.condition)
        if arm not in ARM_PROFILE:
            raise ValueError(f"{job.condition} is not a planner condition (arm {arm})")
        hybrid = ARM_PROFILE[arm] == "hybrid"
        if hybrid and not self.settings.get("bridge_python"):
            raise ConfigError("machine file: planner needs ['bridge_python'] for arm C")
        normal = False
        try:
            row = self._episode(job, hybrid)
            normal = not row.get("time_limit")
            return row
        finally:
            if hybrid and not normal:
                self.server.stop()  # a fresh server for the next episode

    def _episode(self, job: Job, hybrid: bool) -> dict:
        # Check everything that needs no process before any folder exists.
        layout, sha = layout_file(self.machine.assets_dir, self.sealed, job.task, job.layout_id)
        check_environment(
            PLANNER_ENV + (WALLX_ENV if hybrid else ()), PLANNER_ENV_PREFIXES, PLANNER_ENV_ALLOWED
        )
        require_kit_eula()
        episode = self.run_dir / "episodes" / job.condition / job.task / str(job.layout_id)
        attempt = _next_attempt(episode)
        options = list(self.settings["options"])
        env_host = _option(options, "--host") or LOCALHOST
        env_port = int(_option(options, "--env-port") or ENV_PORT)
        if not self.port_free(env_host, env_port):
            raise ConfigError(f"port {env_port} is taken: stop leftover environment processes")
        bridge_text = url = None
        if hybrid:
            if _option(options, "--action-model-url") is not None:
                raise ConfigError("machine file: the executor sets --action-model-url for arm C")
            template = bridge_template(self.template, self.cfg)
            port = self.settings["bridge_port"]
            url = f"http://{LOCALHOST}:{port}"
            if self.http_status(f"{url}/healthz") is not None:
                raise ConfigError(f"something already answers at {url}: stop the old bridge")
            options += ["--action-model-url", url]
        args = planner_command(
            self.cfg, job.condition, job.task, layout, sha, attempt, extra=options
        )
        if hybrid:
            self.server.ensure()
            xpolicylab = self.server.wallx.root / "XPolicyLab"
            bridge_text = bridge_config(template, job.task, xpolicylab, self.server.url, port)
        attempt.mkdir(parents=True)
        where = attempt.relative_to(self.run_dir)
        try:
            row, folder = self._run(
                args, attempt, url, bridge_text, job.layout_id, env_host, env_port
            )
            if hybrid:
                row |= _model_use(folder, attempt / "bridge.log")
                if errors := row["robot_model_errors"]:
                    raise InfraError(
                        f"{errors} robot-model call(s) failed on the model side; not a valid "
                        "arm C episode (see actor_sessions/*/summary.json)"
                    )
        except (InfraError, ConfigError, UsageLimitPause) as error:
            raise type(error)(f"{where}: {scrub(str(error), self.places)}") from error
        finally:
            trim_kit_caches(attempt)  # the processes are stopped by now (_run)
        row["attempt_dir"] = str(where)
        return row

    def _run(self, args, attempt, url, bridge_text, layout_id, env_host, env_port):
        """Run the bridge (arm C) and the harness; the result row and the run folder."""
        grace = self.settings["stop_grace_s"]
        stop = {"clock": self.clock, "sleep": self.sleep}
        start = self.clock()
        bridge = harness = None
        try:  # every process started here is stopped, also after an interrupt
            if bridge_text is not None:
                with open(attempt / "bridge.log", "wb") as log:
                    bridge = self.popen(self._bridge_command(attempt, bridge_text), stdout=log,
                                        stdin=subprocess.DEVNULL,
                                        stderr=subprocess.STDOUT, start_new_session=True,
                                        env=child_environment())  # fmt: skip
                self._wait_for_bridge(bridge, attempt / "bridge_identity.json", url)
            with open(attempt / "harness.log", "wb") as log:
                harness = self.popen([self.settings["harness"], *args], stdout=log,
                                     stdin=subprocess.DEVNULL,
                                     stderr=subprocess.STDOUT, start_new_session=True,
                                     env=child_environment())  # fmt: skip
                code = harness.wait(timeout=self.settings["harness_guard_s"])
        except subprocess.TimeoutExpired:
            raise InfraError(
                f"harness still running after {self.settings['harness_guard_s']} s; stopped"
            ) from None
        finally:
            for process in (harness, bridge):
                if process is not None:
                    stop_group(process, grace, **stop)
        wall_s = self.clock() - start
        if not self.port_free(env_host, env_port):  # the next episode's check stops the run
            logger.warning("port %s still taken after the harness stopped", env_port)

        # D47 step 1. No run folder: argparse refused the command (exit 2) or the harness
        # failed before starting the episode; outcomes.planner_result counts this as a setup
        # error too. run_local makes exactly one folder, so several mean the attempt folder
        # was shared or the harness is not the pinned one: also the study's error.
        folders = sorted(attempt.glob("robodojo_*"))
        if not folders:
            why = "the harness refused the command" if code == 2 else "no run folder"
            raise ConfigError(f"{why} (exit code {code}); see harness.log")
        if len(folders) > 1:
            raise ConfigError(f"{len(folders)} run folders in one attempt folder")
        folder = folders[0]

        # planner_result's setup errors first (step 1), then the usage limit (step 2), then
        # its faults (step 3) and result (step 4).
        fault = None
        try:
            row = planner_result(folder, layout_id)
        except InfraError as error:
            fault = error
        if usage_limit_reached(folder):
            self.sleep(self.settings["usage_limit_wait_s"])
            raise UsageLimitPause("plan usage limit reached; waited for it to reset")
        if fault is not None:
            raise fault
        row |= _descriptives(folder, wall_s)
        # D67: no turn, no tool call and time to spare means the planner never answered (login,
        # plan or endpoint). The harness reports it as a planner that stopped early, and as a
        # result it would be a false zero. A rerun would end the same way, so the run stops.
        if row["planner_turns"] == 0 and not row["tool_calls"] and not row["time_limit"]:
            raise ConfigError("the planner never answered (0 turns, 0 tool calls); see harness.log")
        return row, folder

    def _bridge_command(self, attempt: Path, text: str) -> list[str]:
        config = attempt / "wallx_bridge.toml"
        config.write_text(text)
        return [self.settings["bridge_python"], "-m", BRIDGE_MODULE, "--config", str(config),
                "--identity-output", str(attempt / "bridge_identity.json")]  # fmt: skip

    def _wait_for_bridge(self, bridge, identity: Path, url: str) -> None:
        # The identity file is written just before the bridge serves (fork actor/server.py:
        # 103-107), so a health reply after it comes from this bridge, not an old one.
        deadline = self.clock() + self.settings["bridge_start_timeout_s"]
        while not (identity.is_file() and self.http_status(f"{url}/healthz") == 200):
            if bridge.poll() is not None:  # it never served: its setup is wrong
                raise ConfigError(f"bridge exited with code {bridge.returncode}; see bridge.log")
            if self.clock() >= deadline:
                raise InfraError(
                    f"bridge not healthy within {self.settings['bridge_start_timeout_s']} s; "
                    "see bridge.log"
                )
            self.sleep(1)


def make_planner_executor(
    cfg: Mapping, sealed: Mapping, machine: Machine, run_dir: str | Path, **hooks
) -> PlannerExecutor:
    """An executor for planner conditions (arms B and C). `cfg` is configs/study.yaml.

    `hooks` replace popen, run, clock, sleep, http_status, port_free, free_port or
    bridge_template in tests. Call `close()` when done: it stops arm C's WallX server.
    """
    return PlannerExecutor(cfg, sealed, machine, run_dir, **hooks)
