"""The arm B and C executor, with fake processes that write what the fork would write."""

import atexit
import gzip
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

from planner_study.executors import machine, planner
from planner_study.executors.machine import Machine
from planner_study.executors.planner import (
    BRIDGE_TEMPLATE,
    bridge_config,
    bridge_template,
    make_planner_executor,
)
from planner_study.runner import ConfigError, InfraError, Job, UsageLimitPause

ROOT = Path(__file__).resolve().parents[1]
STUDY = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
OUTCOME = {"task_success": True, "native_score": 1.0, "complete": True, "steps": 288,
           "stop_reason": "completion_claimed", "native_unstable": False,
           "native_physx_broken": False, "layout_id": 13}  # fmt: skip
RESULT = {"accepted": True, "retryable": False, "failure_category": None, "error": None,
          "agent_stop_reason": None, "turns_used": 93, "elapsed_s": 810.0}  # fmt: skip
MEMORY = "[uni-robot-agent] WALL-OSS keyframe memory start {n} (ura-abc) at step {s}: {why}\n"
SERVER_PORT = 19000


class Proc:
    """A fake process: `code` None means it runs until a signal reaches its group."""

    by_pid: dict = {}
    last_pid = 90_000_000

    def __init__(self, code=None, interrupt=False):
        Proc.last_pid += 1
        self.pid, self.returncode, self.signals = Proc.last_pid, code, []
        self.interrupt = interrupt  # Ctrl-C arrives while the study waits for it
        Proc.by_pid[self.pid] = self

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            if self.interrupt and timeout is not None:
                raise KeyboardInterrupt
            if timeout is not None:
                raise subprocess.TimeoutExpired("process", timeout)
            self.returncode = -signal.SIGKILL
        return self.returncode

    @property
    def terminated(self):
        return signal.SIGTERM in self.signals


@pytest.fixture(autouse=True)
def fake_signals(monkeypatch):
    """Process-group signals reach only fake processes; any other group fails the test."""

    def killpg(group, sig):
        process = Proc.by_pid[group]
        if process.returncode is not None:
            raise ProcessLookupError
        if sig:
            process.signals.append(sig)
            process.returncode = -sig

    monkeypatch.setattr(machine, "killpg", killpg)
    machine._checked.clear()
    refused = planner.PLANNER_ENV + machine.WALLX_ENV
    for name in os.environ:  # e.g. a Claude Code session running these tests sets some
        if name in refused or name.startswith(planner.PLANNER_ENV_PREFIXES):
            monkeypatch.delenv(name)


def finished(output: Path, supervisor="finished", sessions=(), result=None, summaries=True):
    """What `uni-robot-agent run --deploy local` leaves: one robodojo_* run folder."""
    run = output / "robodojo_1765900000_0a1b2c3d"
    run.mkdir()
    (run / "supervisor.json").write_text(json.dumps({"state": supervisor}))
    (run / "result.json").write_text(json.dumps(result or RESULT))
    (run / "native_outcome.json").write_text(json.dumps(OUTCOME))
    (run / "trajectory.jsonl").write_text(
        json.dumps({"type": "ToolCall", "tool_name": "move"}) + "\n"
        + json.dumps({"type": "SessionEnd", "turns": 93, "tool_calls": 41}) + "\n"
    )  # fmt: skip
    for i, chunks in enumerate(sessions):  # chunk counts, or whole summaries
        folder = run / "actor_sessions" / f"s{i}"
        folder.mkdir(parents=True)
        summary = chunks if isinstance(chunks, dict) else {"chunks_executed": chunks}
        if summaries:
            (folder / "summary.json").write_text(json.dumps(summary))
    return 0


class Machines:
    """Fake popen, http_status and port_free: a WallX server, bridges and the harness."""

    def __init__(self, harness=finished, bridge_log="", bridge_starts=True, hang=False):
        self.harness, self.bridge_log = harness, bridge_log
        self.bridge_starts, self.hang = bridge_starts, hang
        self.interrupt, self.envs = False, {}
        self.server_starts = True
        self.commands, self.servers, self.bridges, self.run = [], [], [], None
        self.env_port_taken = self.env_left_behind = self.bridge_port_taken = False
        self.server_env = None

    @property
    def server(self):
        return self.servers[-1] if self.servers else None

    @property
    def bridge(self):
        return self.bridges[-1] if self.bridges else None

    def popen(self, command, *, stdin, stdout, stderr, start_new_session, cwd=None, env=None):
        assert stderr == subprocess.STDOUT and start_new_session
        assert stdin == subprocess.DEVNULL  # a prompt must never wait (D56)
        self.commands.append(command)
        if command[:2] == ["bash", "setup_eval_policy_server.sh"]:
            assert cwd.parts[-3:] == ("XPolicyLab", "policy", "WallX")
            self.server_env = self.envs["server"] = env
            self.servers.append(Proc(None if self.server_starts else 1))
            return self.server
        if "-m" in command:
            if self.bridge_starts:
                Path(command[command.index("--identity-output") + 1]).write_text("{}")
            stdout.write(self.bridge_log.encode())
            self.envs["bridge"] = env
            self.bridges.append(Proc(None if self.bridge_starts else 1))
            return self.bridge
        output = Path(command[command.index("--output-dir") + 1])
        self.envs["harness"] = env
        code = None if self.hang or self.interrupt else self.harness(output)
        self.run = Proc(code, interrupt=self.interrupt)
        return self.run

    def http_status(self, url):
        if url == f"http://127.0.0.1:{SERVER_PORT}/":
            alive = self.server is not None and self.server.poll() is None
            return 426 if alive else None  # a WebSocket server refuses plain HTTP
        assert url == "http://127.0.0.1:8601/healthz"
        if self.bridge_port_taken:
            return 200
        return 200 if self.bridge is not None and self.bridge.poll() is None else None

    def port_free(self, host, port):
        assert (host, port) == ("127.0.0.1", 18760)
        if self.run is not None and self.run.poll() is not None and self.env_left_behind:
            return False
        return not self.env_port_taken


def git(cmd, **kwargs):
    path = cmd[2]
    if cmd[3:] == ["status", "--porcelain"]:
        return subprocess.CompletedProcess(cmd, 0, stdout="")
    name = "xpolicylab" if path.endswith("XPolicyLab") else "robodojo"
    name = "wallx_serving" if path.endswith("wall-x") else name
    return subprocess.CompletedProcess(cmd, 0, stdout=STUDY["upstream"][name] + "\n")


@pytest.fixture
def setup(tmp_path):
    cfg = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    cfg["planners"]["claude_opus"]["model"] = "claude-opus-5-5"
    sha = hashlib.sha256(b"weights").hexdigest()
    cfg["upstream"]["wallx_checkpoint_sha256"] = sha
    folder = tmp_path / "Assets/Eval_Layout/RoboDojo/arx_x5/0"
    folder.mkdir(parents=True)
    (folder / "make_kong_13.json").write_bytes(b"{}")
    sealed = {
        "layout_set": "Assets/Eval_Layout/RoboDojo/arx_x5/0",
        "layouts": {"make_kong": [13]},
        "sha256": {"make_kong": {13: hashlib.sha256(b"{}").hexdigest()}},
    }
    root = tmp_path / "RoboDojo"
    root.mkdir()
    (root / "Assets").symlink_to(tmp_path / "Assets")
    (tmp_path / "checkpoint").mkdir()
    (tmp_path / "checkpoint/model.safetensors").write_bytes(b"weights")
    template = tmp_path / "bridge.toml"
    template.write_text(
        BRIDGE_TEMPLATE.read_text().replace(STUDY["upstream"]["wallx_checkpoint_sha256"], sha)
    )
    wallx = {
        "robodojo_root": str(root),
        "policy_env": "wallx",
        "wallx_checkpoint": str(tmp_path / "checkpoint"),
        "wallx_repo": str(root / "wall-x"),
    }
    settings = {
        "harness": "/opt/ura/bin/uni-robot-agent",
        "options": ["--env-gpu", "0", "--startup-timeout-s=1200"],
        "bridge_python": "/opt/ura/bin/python",
    }  # fmt: skip
    machine_args = {"assets_dir": tmp_path / "Assets", "wallx": wallx, "planner": settings}
    return {"cfg": cfg, "sealed": sealed, "machine": machine_args, "run_dir": tmp_path / "run",
            "template": template, "tmp": tmp_path}  # fmt: skip


@pytest.fixture
def executor(setup):
    made = []

    def make(machines, **kwargs):
        clock = iter(range(0, 100_000, 30))
        hooks = {"popen": machines.popen, "run": git, "clock": lambda: next(clock),
                 "sleep": lambda s: None, "http_status": machines.http_status,
                 "port_free": machines.port_free, "free_port": lambda: SERVER_PORT,
                 "bridge_template": setup["template"]}  # fmt: skip
        mach = Machine(**{**setup["machine"], **kwargs.pop("machine", {})})
        made.append(make_planner_executor(setup["cfg"], setup["sealed"], mach, setup["run_dir"],
                                          **{**hooks, **kwargs}))  # fmt: skip
        return made[-1]

    yield make
    for execute in made:
        execute.close()


def test_direct_episode_returns_the_result_row(setup, executor):
    machines = Machines()
    row = executor(machines)(Job("B-P3", "make_kong", 13))
    assert row["success"] is True and row["score"] == 100.0 and row["steps"] == 288
    assert row["agent_minutes"] == 13.5 and row["planner_turns"] == 93
    assert row["tool_calls"] == 41 and row["wall_minutes"] > 0
    assert row["attempt_dir"] == "episodes/B-P3/make_kong/13/attempt-1"
    assert "robot_model_calls" not in row
    assert not row.keys() & {"key", "condition", "task", "layout_id", "attempt", "status"}
    [command] = machines.commands
    assert command[0] == "/opt/ura/bin/uni-robot-agent" and command[1] == "run"
    i = command.index("--deploy")
    assert command[i : i + 2] == ["--deploy", "local"]
    assert command[-3:] == ["--env-gpu", "0", "--startup-timeout-s=1200"]
    assert "--action-model-url" not in command
    assert (setup["run_dir"] / row["attempt_dir"] / "harness.log").is_file()
    assert machines.servers == []  # arm B needs no model server


def test_hybrid_episode_counts_model_use_and_memory_restarts(setup, executor):
    log = "".join([
        MEMORY.format(n=1, s=40, why="first request"),
        "INFO: 127.0.0.1 POST /predict 200\n",
        MEMORY.format(n=2, s=120, why="64 steps since the last request (limit 16)"),
        MEMORY.format(n=3, s=300, why="head frames missing since the last request"),
    ])  # fmt: skip
    machines = Machines(harness=lambda out: finished(out, sessions=[3, 1]), bridge_log=log)
    row = executor(machines)(Job("C-P3", "make_kong", 13))
    assert row["success"] is True
    assert row["robot_model_calls"] == 2 and row["robot_model_chunks"] == 4
    assert row["memory_restarts"] == 2
    assert row["memory_restart_reasons"][0].startswith("64 steps")
    server, bridge, harness = machines.commands
    attempt = setup["run_dir"] / row["attempt_dir"]
    assert bridge[1:3] == ["-m", "uni_robot_agent.services.actor.server"]
    assert bridge[bridge.index("--config") + 1] == str(attempt / "wallx_bridge.toml")
    config = tomllib.loads((attempt / "wallx_bridge.toml").read_text())
    assert config["memory_task_id"] == "make_kong"
    assert config["upstream_url"] == f"ws://127.0.0.1:{SERVER_PORT}"
    assert config["xpolicylab_root"] == str(setup["tmp"] / "RoboDojo/XPolicyLab")
    assert config["http"] == {"host": "127.0.0.1", "port": 8601}
    assert harness[harness.index("--action-model-url") + 1] == "http://127.0.0.1:8601"
    assert machines.bridge.terminated and not machines.server.terminated


def test_wallx_server_is_the_one_arm_a_launches(setup, executor):
    machines = Machines()
    executor(machines)(Job("C-P3", "make_kong", 13))
    [server] = [c for c in machines.commands if c[0] == "bash"]
    # setup_eval_policy_server.sh: bench task ckpt env_cfg action_type seed gpu env port host
    assert server[2:] == ["RoboDojo", "uni-robot-agent", "wall-oss-1.0-lite-robodojo", "arx_x5",
                          "ee", "0", "0", "wallx", str(SERVER_PORT), "127.0.0.1"]  # fmt: skip
    assert machines.server_env["WALLX_CHECKPOINT"] == str(setup["tmp"] / "checkpoint")
    assert machines.server_env["WALLX_REPO"] == str(setup["tmp"] / "RoboDojo/wall-x")
    assert (setup["run_dir"] / "wallx_server/server-1.log").is_file()


def test_one_server_serves_every_episode_until_closed(setup, executor):
    machines = Machines()
    execute = executor(machines)
    execute(Job("C-P3", "make_kong", 13))
    execute(Job("C-P3", "make_kong", 13))
    assert len(machines.servers) == 1 and len(machines.bridges) == 2
    execute.close()
    assert machines.server.terminated
    execute.close()  # a second close does nothing
    assert machines.server.signals == [signal.SIGTERM]


def test_server_restarts_after_an_infrastructure_fault(setup, executor):
    machines = Machines(harness=lambda out: finished(out, "environment_failed"))
    execute = executor(machines)
    with pytest.raises(InfraError, match="environment_failed"):
        execute(Job("C-P3", "make_kong", 13))
    assert machines.server.terminated
    machines.harness = finished
    execute(Job("C-P3", "make_kong", 13))
    assert len(machines.servers) == 2 and not machines.server.terminated
    assert (setup["run_dir"] / "wallx_server/server-2.log").is_file()


def test_server_restarts_after_an_episode_the_time_limit_cut_off(setup, executor):
    result = {**RESULT, "agent_stop_reason": "wall_time_limit"}
    machines = Machines(harness=lambda out: finished(out, result=result))
    row = executor(machines)(Job("C-P3", "make_kong", 13))
    assert row["time_limit"] is True and machines.server.terminated


def test_server_that_cannot_start_stops_the_run(setup, executor):
    machines = Machines()
    machines.server_starts = False
    with pytest.raises(ConfigError, match="WallX server did not start; see wallx_server"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.bridges == [] and machines.run is None
    assert not (setup["run_dir"] / "episodes").exists()


def test_server_that_stopped_answering_stops_the_run(setup, executor):
    machines = Machines()
    execute = executor(machines)
    execute(Job("C-P3", "make_kong", 13))
    machines.server.returncode = -9  # died between episodes
    with pytest.raises(ConfigError, match="stopped answering"):
        execute(Job("C-P3", "make_kong", 13))
    assert len(machines.bridges) == 1


def test_wallx_setup_is_checked_before_the_server_starts(setup, executor):
    setup["cfg"]["upstream"]["wallx_serving"] = "0" * 40
    machines = Machines()
    with pytest.raises(ConfigError, match="pinned"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.commands == []


def test_server_is_stopped_at_interpreter_exit_if_never_closed(setup, executor, monkeypatch):
    registered = []
    monkeypatch.setattr(atexit, "register", registered.append)
    monkeypatch.setattr(
        atexit, "unregister", lambda f: registered.remove(f) if f in registered else None
    )
    machines = Machines()
    execute = executor(machines)
    execute(Job("C-P3", "make_kong", 13))
    assert len(registered) == 1
    registered[0]()
    assert machines.server.terminated and registered == []


def test_hybrid_episode_without_model_calls_has_no_restarts(setup, executor):
    row = executor(Machines())(Job("C-P3", "make_kong", 13))
    assert row["robot_model_calls"] == 0 and row["robot_model_chunks"] == 0
    assert row["memory_restarts"] == 0 and row["memory_restart_reasons"] == []


def test_missing_summary_leaves_the_chunk_count_unknown(setup, executor):
    machines = Machines(harness=lambda out: finished(out, sessions=[3], summaries=False))
    row = executor(machines)(Job("C-P3", "make_kong", 13))
    assert row["robot_model_calls"] == 1 and row["robot_model_chunks"] is None


def test_every_attempt_gets_a_fresh_folder(setup, executor):
    machines = Machines(harness=lambda out: finished(out, "environment_failed"))
    with pytest.raises(InfraError, match="attempt-1: .*environment_failed"):
        executor(machines)(Job("B-P3", "make_kong", 13))
    machines = Machines()
    row = executor(machines)(Job("B-P3", "make_kong", 13))
    assert row["attempt_dir"].endswith("attempt-2")
    command = machines.commands[0]
    assert command[command.index("--output-dir") + 1].endswith("attempt-2")


def test_changed_layout_stops_before_any_process(setup, executor):
    layout = setup["tmp"] / "Assets/Eval_Layout/RoboDojo/arx_x5/0/make_kong_13.json"
    layout.write_bytes(b"[]")
    machines = Machines()
    with pytest.raises(ConfigError, match="SHA-256"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.commands == [] and not (setup["run_dir"] / "episodes").exists()


@pytest.mark.parametrize(
    "old, new, match",
    [
        ("checkpoint_sha256 = ", "checkpoint_sha256 = '0' #", "checkpoint_sha256"),
        ("upstream_revision = ", "upstream_revision = 'x' #", "upstream_revision"),
        ("keyframe_memory = true", "keyframe_memory = false", "keyframe_memory"),
        ("backend =", 'memory_task_id = "x"\nbackend =', "leave out"),
    ],
)
def test_bridge_template_that_differs_stops_the_run(setup, executor, old, new, match):
    setup["template"].write_text(setup["template"].read_text().replace(old, new, 1))
    machines = Machines()
    with pytest.raises(ConfigError, match=match):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.commands == []  # not even the WallX server


def test_committed_bridge_template_matches_study_yaml():
    template = bridge_template(BRIDGE_TEMPLATE, STUDY)
    text = bridge_config(template, "fill_pen_holder", Path("/x/XPolicyLab"),
                         "ws://127.0.0.1:19000", 8601)  # fmt: skip
    config = tomllib.loads(text)
    assert config["upstream_revision"] == STUDY["upstream"]["xpolicylab"]
    assert config["checkpoint_sha256"] == STUDY["upstream"]["wallx_checkpoint_sha256"]
    assert config["memory_task_id"] == "fill_pen_holder" and config["keyframe_memory"] is True
    assert config["profile"]["name"] == STUDY["upstream"]["wallx_robodojo_binding"]
    assert config["batching"]["max_batch_size"] == 1 and config["sessions"]["max_sessions"] == 1


def test_refused_command_is_a_setup_error(setup, executor):
    with pytest.raises(ConfigError, match="refused the command"):
        executor(Machines(harness=lambda out: 2))(Job("B-P3", "make_kong", 13))


def test_no_run_folder_after_another_exit_is_a_setup_error(setup, executor):
    with pytest.raises(ConfigError, match="no run folder .exit code 1"):
        executor(Machines(harness=lambda out: 1))(Job("B-P3", "make_kong", 13))


def test_several_run_folders_are_a_setup_error(setup, executor):
    def two(output):
        finished(output)
        (output / "robodojo_1765900001_ffffffff").mkdir()
        return 1

    with pytest.raises(ConfigError, match="2 run folders"):
        executor(Machines(harness=two))(Job("B-P3", "make_kong", 13))


def test_bridge_that_exits_early_is_a_setup_error(setup, executor):
    machines = Machines(bridge_starts=False)
    with pytest.raises(ConfigError, match="bridge exited with code 1"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.run is None and machines.server.terminated  # restarted for the next one


def test_unhealthy_bridge_is_stopped_and_the_harness_never_starts(setup, executor):
    machines = Machines()
    machines.http_status = lambda url: 426 if url.endswith(f"{SERVER_PORT}/") else None
    with pytest.raises(InfraError, match="not healthy"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.run is None and machines.bridge.terminated


def test_something_on_the_bridge_port_stops_the_run(setup, executor):
    machines = Machines()
    machines.bridge_port_taken = True
    with pytest.raises(ConfigError, match="already answers at http://127.0.0.1:8601"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.commands == []


def test_executor_sets_the_action_model_url_itself(setup, executor):
    setup["machine"]["planner"]["options"] = ["--action-model-url=http://127.0.0.1:9"]
    machines = Machines()
    with pytest.raises(ConfigError, match="--action-model-url"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.commands == []


def test_taken_environment_port_stops_the_run(setup, executor):
    machines = Machines()
    machines.env_port_taken = True
    with pytest.raises(ConfigError, match="port 18760 is taken"):
        executor(machines)(Job("B-P3", "make_kong", 13))
    assert machines.commands == []


def test_environment_left_behind_keeps_the_result_and_stops_the_next_episode(
    setup, executor, caplog
):
    machines = Machines()
    machines.env_left_behind = True
    execute = executor(machines)
    assert execute(Job("C-P3", "make_kong", 13))["success"] is True  # never dropped
    assert "port 18760 still taken" in caplog.text and machines.bridge.terminated
    with pytest.raises(ConfigError, match="port 18760 is taken"):
        execute(Job("C-P3", "make_kong", 13))


def test_environment_left_behind_by_a_hung_harness_keeps_the_fault(setup, executor):
    setup["machine"]["planner"]["harness_guard_s"] = 50
    machines = Machines(hang=True)
    machines.env_left_behind = True
    with pytest.raises(InfraError, match="still running after 50 s"):
        executor(machines, machine={"day1_check": True})(Job("C-P3", "make_kong", 13))


def test_interrupt_while_the_harness_runs_stops_every_group(setup, executor):
    machines = Machines()
    machines.interrupt = True
    with pytest.raises(KeyboardInterrupt):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.run.terminated and machines.bridge.terminated and machines.server.terminated


def test_server_handle_is_kept_until_its_group_is_stopped(setup, executor, monkeypatch):
    machines = Machines()
    execute = executor(machines)
    execute(Job("C-P3", "make_kong", 13))
    stopping = machine.killpg

    def interrupted(group, sig):
        raise KeyboardInterrupt

    monkeypatch.setattr(machine, "killpg", interrupted)
    with pytest.raises(KeyboardInterrupt):
        execute.close()
    assert execute.server.process is machines.server  # a later stop still finds it
    monkeypatch.setattr(machine, "killpg", stopping)
    execute.close()
    assert execute.server.process is None and machines.server.terminated


def test_children_keep_local_addresses_off_proxies(setup, executor, monkeypatch):
    monkeypatch.setenv("NO_PROXY", "example.org")
    monkeypatch.delenv("no_proxy", raising=False)
    machines = Machines()
    executor(machines)(Job("C-P3", "make_kong", 13))
    for name in ("server", "bridge", "harness"):
        env = machines.envs[name]
        assert env["NO_PROXY"] == env["no_proxy"] == "example.org,127.0.0.1,localhost", name


def model_failure(error_type, error="Actor failed: x", stage="actor"):
    return {"chunks_executed": 0, "stop_reason": "error", "error_type": error_type,
            "error_stage": stage, "error": error}  # fmt: skip


@pytest.mark.parametrize(
    "summary",
    [
        model_failure("HttpCallError", "Actor failed: HttpCallError: HTTP 409: inference_failed"),
        model_failure("ActorUncertain"),
        model_failure("RuntimeError", "Actor failed: RuntimeError: Actor session failed; ..."),
    ],
)
def test_robot_model_failure_makes_the_episode_invalid(setup, executor, summary):
    machines = Machines(harness=lambda out: finished(out, sessions=[2, summary]))
    with pytest.raises(InfraError, match="1 robot-model call.s. failed on the model side"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.server.terminated  # a fresh server for the next episode


@pytest.mark.parametrize(
    "summary",
    [
        model_failure("EnvironmentRequestError"),  # the simulator, not the model
        model_failure("RequestRejected", "Actor failed: RequestRejected: The episode is not ..."),
        model_failure("RuntimeError", "Actor failed: RuntimeError: something else"),
        model_failure("HttpCallError", stage="reviewer"),
        {"chunks_executed": 1, "stop_reason": "max_chunks", "error": None},
    ],
)
def test_other_failed_calls_are_the_planners_to_handle(setup, executor, summary):
    machines = Machines(harness=lambda out: finished(out, sessions=[summary]))
    row = executor(machines)(Job("C-P3", "make_kong", 13))
    assert row["robot_model_errors"] == 0 and row["robot_model_calls"] == 1


def test_upstream_error_text_loses_machine_paths(setup, executor):
    run_dir = setup["run_dir"]
    home = Path.home()
    result = {**RESULT, "error": f"crash in {run_dir}/episodes/x and {home}/.claude/y"}
    machines = Machines(harness=lambda out: finished(out, result=result))
    with pytest.raises(InfraError) as error:
        executor(machines)(Job("B-P3", "make_kong", 13))
    message = str(error.value)
    assert "<run_dir>/episodes/x" in message and "~/.claude/y" in message
    assert str(setup["tmp"]) not in message and str(home) not in message


def write_exchange(run, index, body):
    folder = run / "claude_messages" / f"exchange_{index:04d}"
    folder.mkdir(parents=True)
    (folder / "response.training.body.gz").write_bytes(gzip.compress(body.encode()))


def test_row_records_the_planner_as_the_harness_reports_it(setup, executor):
    def run_with_exchanges(output):
        finished(output, result={**RESULT, "model": "claude-opus-5-5", "agent_backend":
                                 "claude_code", "reasoning_effort": "high",
                                 "provider_log_path": "claude_messages"})  # fmt: skip
        run = output / "robodojo_1765900000_0a1b2c3d"
        start = {"type": "message_start", "message": {"model": "claude-opus-5-5-20261201"}}
        stream = f"event: message_start\ndata: {json.dumps(start)}\n\n" + (
            'event: content_block_delta\ndata: {"type": "content_block_delta", '
            '"delta": {"text": "{\\"model\\": \\"not this\\"}"}}\n\n'
        )
        write_exchange(run, 0, stream)
        write_exchange(run, 1, json.dumps({"model": "claude-opus-5-5-20261201", "content": []}))
        return 0

    row = executor(Machines(harness=run_with_exchanges))(Job("B-P3", "make_kong", 13))
    assert row["planner_model"] == "claude-opus-5-5"
    assert row["planner_models_reported"] == ["claude-opus-5-5-20261201"]
    assert row["agent_backend"] == "claude_code" and row["reasoning_effort"] == "high"
    assert row["supervisor_state"] == "finished"


def test_row_fields_are_none_when_the_harness_wrote_nothing(setup, executor):
    row = executor(Machines())(Job("B-P3", "make_kong", 13))
    assert row["planner_models_reported"] is None and row["planner_model"] is None
    assert row["reasoning_effort_sent"] is None


def test_row_records_the_thinking_level_sent(setup, executor, monkeypatch, tmp_path):
    def claude(output):  # result.json says "none" for every Claude planner (D69)
        finished(output, result={**RESULT, "reasoning_effort": "none",
                                 "provider_log_path": "claude_messages"})  # fmt: skip
        for index, body in enumerate([{"output_config": {"effort": "medium"}}, {"model": "x"}]):
            folder = output / f"robodojo_1765900000_0a1b2c3d/claude_messages/exchange_{index:04d}"
            folder.mkdir(parents=True)
            (folder / "request.provider.json.gz").write_bytes(
                gzip.compress(json.dumps(body).encode())
            )
        return 0

    row = executor(Machines(harness=claude))(Job("B-P3", "make_kong", 13))
    assert (row["reasoning_effort"], row["reasoning_effort_sent"]) == ("none", ["medium"])

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    codex_log(tmp_path / "home", None)
    row = executor(Machines(harness=codex_run))(Job("B-P2", "make_kong", 13))
    assert row["reasoning_effort_sent"] == ["max"]


def test_bridge_is_stopped_when_the_harness_fails(setup, executor):
    machines = Machines(harness=lambda out: finished(out, "deployment_failed"))
    with pytest.raises(InfraError, match="deployment_failed"):
        executor(machines)(Job("C-P3", "make_kong", 13))
    assert machines.bridge.terminated


def test_harness_past_its_guard_is_stopped(setup, executor):
    setup["machine"]["planner"]["harness_guard_s"] = 50
    machines = Machines(hang=True)
    with pytest.raises(ConfigError, match="day1_check"):
        executor(machines)
    execute = executor(machines, machine={"day1_check": True})
    with pytest.raises(InfraError, match="still running after 50 s"):
        execute(Job("C-P3", "make_kong", 13))
    assert machines.run.terminated and machines.bridge.terminated


@pytest.mark.parametrize(
    "name, condition",
    [
        ("ANTHROPIC_API_KEY", "B-P3"),
        ("ANTHROPIC_MODEL", "B-P3"),
        ("OPENAI_API_KEY", "B-P3"),
        ("CODEX_API_KEY", "B-P3"),
        ("CODEX_HOME", "B-P3"),
        ("UNI_ROBOT_AGENT_API_KEY", "B-P3"),
        ("CLAUDE_CODE_USE_BEDROCK", "B-P3"),
        ("CLAUDE_CODE_MAX_OUTPUT_TOKENS", "B-P3"),
        ("MAX_THINKING_TOKENS", "B-P3"),
        ("CUDA_VISIBLE_DEVICES", "B-P3"),
        ("ROBODOJO_USD_ASSET_PREFIX", "B-P3"),
        ("WALLX_TRAIN_CONFIG", "C-P3"),
    ],
)
def test_variables_that_change_the_run_are_refused(setup, executor, monkeypatch, name, condition):
    monkeypatch.setenv(name, "secret-value")
    machines = Machines()
    with pytest.raises(ConfigError, match=name) as error:
        executor(machines)(Job(condition, "make_kong", 13))
    assert "secret-value" not in str(error.value) and machines.commands == []


def test_the_claude_plan_token_is_allowed(setup, executor, monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "plan-token")
    assert executor(Machines())(Job("B-P3", "make_kong", 13))["success"] is True


def test_usage_limit_on_a_provider_fault_pauses(setup, executor, monkeypatch):
    # The harness reports a usage limit like a provider fault (D47 step 2).
    monkeypatch.setattr(planner, "usage_limit_reached", lambda folder: True)
    result = {**RESULT, "retryable": True, "failure_category": "provider_transport"}
    waits = []
    machines = Machines(harness=lambda out: finished(out, result=result))
    with pytest.raises(UsageLimitPause, match="attempt-1: plan usage limit"):
        executor(machines, sleep=waits.append)(Job("B-P3", "make_kong", 13))
    assert waits == [3600]


THREAD = "01a29255-4123-77c2-87ab-305ccb638fcc"


def codex_log(home: Path, error, thread=THREAD):
    """Codex's own session log, ending as the pilot's C-P2 episode did on 2026-12-20 (D68)."""
    folder = home / ".codex/sessions/2026/12/20"
    folder.mkdir(parents=True)
    done = {"type": "task_complete", "last_agent_message": None, "error": error}
    lines = [{"type": "turn_context", "payload": {"effort": "max"}},
             {"type": "event_msg", "payload": {"type": "token_count"}},
             {"type": "response_item", "payload": {"text": "usage_limit_exceeded"}},
             {"type": "event_msg", "payload": done}]  # fmt: skip
    text = "".join(json.dumps(line) + "\n" for line in lines)
    (folder / f"rollout-2026-12-20T07-23-11-{thread}.jsonl").write_text(text + '{"cut')


def codex_run(output, **result):
    finished(output, result={**RESULT, "failure_category": "agent_stopped_early", **result})
    trajectory = output / "robodojo_1765900000_0a1b2c3d/trajectory.jsonl"
    with open(trajectory, "a") as file:
        file.write(json.dumps({"type": "AgentActivity", "kind": "failed", "agent_id": THREAD}))
    return 1


LIMIT = {"message": "You've hit your usage limit.", "codex_error_info": "usage_limit_exceeded"}


@pytest.mark.parametrize("turns", [3, 0])  # in the middle of an episode, or before its first turn
def test_a_codex_usage_limit_pauses(setup, executor, monkeypatch, tmp_path, turns):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    codex_log(tmp_path / "home", LIMIT)
    waits = []
    machines = Machines(harness=lambda out: codex_run(out, turns_used=turns))
    with pytest.raises(UsageLimitPause, match="plan usage limit"):
        executor(machines, sleep=waits.append)(Job("B-P2", "make_kong", 13))
    assert waits == [3600]


@pytest.mark.parametrize(
    ("error", "thread"),
    [
        (None, THREAD),
        ({"message": "stream lost", "codex_error_info": "other"}, THREAD),
        (LIMIT, "01a29239-2058-7d42-8884-8d1518f59f58"),  # another run's limit
    ],
)
def test_other_codex_endings_are_not_a_usage_limit(tmp_path, error, thread):
    codex_log(tmp_path, error, thread)
    out = tmp_path / "out"
    out.mkdir()
    codex_run(out)
    run = out / "robodojo_1765900000_0a1b2c3d"
    assert planner.usage_limit_reached(run, tmp_path / ".codex/sessions") is False
    assert planner.usage_limit_reached(run, tmp_path / "missing") is False


def test_setup_error_comes_before_the_usage_limit(setup, executor, monkeypatch):
    monkeypatch.setattr(planner, "usage_limit_reached", lambda folder: True)

    def mismatch(output):
        finished(output, "environment_failed")
        supervisor = output / "robodojo_1765900000_0a1b2c3d/supervisor.json"
        supervisor.write_text(json.dumps({"state": "environment_failed",
                                          "error": "Layout SHA256 mismatch"}))  # fmt: skip
        return 1

    with pytest.raises(ConfigError, match="Layout SHA256 mismatch"):
        executor(Machines(harness=mismatch))(Job("B-P3", "make_kong", 13))


def no_answer(output, **result):
    """What the pilot's GPT episodes left on 2026-12-20: Codex had no login (D67)."""
    finished(output, result={**RESULT, "turns_used": 0, "elapsed_s": 5.0,
                             "failure_category": "agent_stopped_early", **result})  # fmt: skip
    trajectory = output / "robodojo_1765900000_0a1b2c3d/trajectory.jsonl"
    trajectory.write_text(json.dumps({"type": "SessionEnd", "turns": 0, "tool_calls": 0}) + "\n")
    return 1


def test_a_planner_that_never_answered_stops_the_run(setup, executor):
    with pytest.raises(ConfigError, match="attempt-1: the planner never answered"):
        executor(Machines(harness=no_answer))(Job("B-P3", "make_kong", 13))


def test_no_answer_until_the_time_limit_is_a_result(setup, executor):
    def slow(output):
        return no_answer(output, agent_stop_reason="wall_time_limit")

    row = executor(Machines(harness=slow))(Job("B-P3", "make_kong", 13))
    assert row["time_limit"] is True and row["planner_turns"] == 0


def test_model_alone_is_refused(setup, executor):
    with pytest.raises(ValueError, match="not a planner condition"):
        executor(Machines())(Job("A", "make_kong", 13))


def with_kit(status="finished", outside=None):
    """A harness that also leaves Isaac Sim's Kit caches in its run folder."""

    def harness(output: Path):
        code = finished(output, status)
        kit = output / "robodojo_1765900000_0a1b2c3d/environment/kit"
        for name in planner.KIT_CACHES:
            (kit / name / "sub").mkdir(parents=True)
            (kit / name / "sub/blob.bin").write_bytes(b"x" * 1000)
        (kit / "kit.log").write_text("[Info] kit started\n")
        if outside is not None:  # a cache folder that is a link to a folder elsewhere
            shutil.rmtree(kit / "cache")
            (kit / "cache").symlink_to(outside, target_is_directory=True)
        return code

    return harness


def test_kit_caches_are_deleted_after_an_episode_and_kit_log_stays(setup, executor):
    row = executor(Machines(harness=with_kit()))(Job("B-P3", "make_kong", 13))
    kit = setup["run_dir"] / row["attempt_dir"] / "robodojo_1765900000_0a1b2c3d/environment/kit"
    assert sorted(p.name for p in kit.iterdir()) == ["kit.log"]
    assert row["success"] is True


def test_kit_caches_are_deleted_after_a_fault_and_the_fault_stays(setup, executor):
    with pytest.raises(InfraError, match="environment_failed"):
        executor(Machines(harness=with_kit("environment_failed")))(Job("C-P3", "make_kong", 13))
    [kit] = setup["run_dir"].glob("episodes/C-P3/make_kong/13/attempt-1/robodojo_*/environment/kit")
    assert sorted(p.name for p in kit.iterdir()) == ["kit.log"]


def test_a_linked_kit_cache_is_left_alone(setup, executor):
    outside = setup["tmp"] / "shared_cache"
    (outside / "keep").mkdir(parents=True)
    row = executor(Machines(harness=with_kit(outside=outside)))(Job("B-P3", "make_kong", 13))
    kit = setup["run_dir"] / row["attempt_dir"] / "robodojo_1765900000_0a1b2c3d/environment/kit"
    assert (kit / "cache").is_symlink() and (outside / "keep").is_dir()
    assert not (kit / "global_cache").exists() and not (kit / "derived_data").exists()


def test_trim_kit_caches_counts_the_bytes_and_touches_nothing_else(tmp_path):
    kit = tmp_path / "robodojo_1_a/environment/kit"
    (kit / "cache").mkdir(parents=True)
    (kit / "cache/a.bin").write_bytes(b"x" * 300)
    (kit / "other").mkdir()
    (tmp_path / "robodojo_1_a/environment/images").mkdir()
    assert planner.trim_kit_caches(tmp_path) == 300
    assert sorted(p.name for p in kit.iterdir()) == ["other"]
    assert (tmp_path / "robodojo_1_a/environment/images").is_dir()
    assert planner.trim_kit_caches(tmp_path) == 0  # nothing left to remove


@pytest.mark.parametrize("linked", ["environment", "environment/kit"])
def test_a_linked_parent_keeps_a_shared_kit_cache(tmp_path, linked):
    shared = tmp_path / "shared"
    for name in planner.KIT_CACHES:
        (shared / "kit" / name).mkdir(parents=True)
        (shared / "kit" / name / "a.bin").write_bytes(b"x" * 10)
    attempt = tmp_path / "attempt"
    run = attempt / "robodojo_1_a"
    run.mkdir(parents=True)
    if linked == "environment":
        (run / "environment").symlink_to(shared, target_is_directory=True)
    else:
        (run / "environment").mkdir()
        (run / "environment/kit").symlink_to(shared / "kit", target_is_directory=True)
    assert planner.trim_kit_caches(attempt) == 0
    assert all((shared / "kit" / name / "a.bin").is_file() for name in planner.KIT_CACHES)


def test_a_cleanup_error_never_replaces_the_episode_error(setup, executor, monkeypatch):
    def broken(folder, *args, **kwargs):
        raise FileNotFoundError("vanished")

    monkeypatch.setattr(planner.shutil, "rmtree", broken)
    with pytest.raises(InfraError, match="environment_failed"):
        executor(Machines(harness=with_kit("environment_failed")))(Job("B-P3", "make_kong", 13))
    row = executor(Machines(harness=with_kit()))(Job("B-P3", "make_kong", 13))
    assert row["success"] is True  # the result stands though nothing could be deleted


def test_cleanup_never_raises_even_on_an_unexpected_error(tmp_path, monkeypatch):
    monkeypatch.setattr(planner.Path, "glob", lambda self, pattern: 1 / 0)
    assert planner.trim_kit_caches(tmp_path) == 0
