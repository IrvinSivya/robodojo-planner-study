"""Arm A executor against a fake RoboDojo: no simulator, no real processes."""

import hashlib
import json
import os
import signal
import subprocess
from pathlib import Path

import pytest
import yaml

from planner_study.executors import machine
from planner_study.executors.machine import Machine
from planner_study.executors.model_alone import ARM_A_ENV, make_model_alone_executor
from planner_study.runner import ConfigError, InfraError, Job, plan_jobs, run

ROOT = Path(__file__).resolve().parents[1]
LAYOUT_SET = "Assets/Eval_Layout/RoboDojo/arx_x5/0"
COUNTS = {"make_kong": 6, "fill_pen_holder": 5}
SEALED_IDS = {"make_kong": [1, 3, 4], "fill_pen_holder": [0, 2]}
PINS = {"robodojo": "a" * 40, "xpolicylab": "b" * 40, "wallx_serving": "c" * 40}
RESULTS = (
    "eval_result/RoboDojo/{task}/WallX/arx_x5/0_ckpt_name=wall-oss-1.0-lite-robodojo,action_type=ee"
)


@pytest.fixture(autouse=True)
def signals(monkeypatch):
    """Process-group signals go to a list, never to a real process group."""
    sent = []

    def killpg(group, sig):
        sent.append((group, sig))
        if sig == 0:
            raise ProcessLookupError  # the fake group is gone once signalled

    monkeypatch.setattr(machine, "killpg", killpg)
    machine._checked.clear()
    for name in [n for n in os.environ if n in ARM_A_ENV or n.startswith("ROBODOJO_")]:
        monkeypatch.delenv(name)  # the refused variables, whatever runs these tests
    return sent


def git(cmd, **kwargs):
    path = cmd[2]
    if cmd[3:] == ["status", "--porcelain"]:
        return subprocess.CompletedProcess(cmd, 0, stdout="")
    name = "xpolicylab" if path.endswith("XPolicyLab") else "robodojo"
    name = "wallx_serving" if path.endswith("wall-x") else name
    return subprocess.CompletedProcess(cmd, 0, stdout=PINS[name] + "\n")


class Proc:
    def __init__(self, code, hang=False, interrupt=False):
        self.pid, self.code, self.hang, self.returncode = 99_999_999, code, hang, None
        self.interrupt = interrupt  # Ctrl-C arrives while the study waits for it

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.interrupt and timeout is not None:
            raise KeyboardInterrupt
        if self.hang and timeout is not None:
            raise subprocess.TimeoutExpired("robodojo.sh", timeout)
        self.returncode = -signal.SIGTERM if self.hang else self.code
        return self.returncode


class FakeRoboDojo:
    """Does what RoboDojo's evaluator does with a resume manifest, minus the simulation."""

    def __init__(self, root: Path, layouts: Path, **options):
        self.root, self.layouts = root, layouts
        self.unstable = set(options.get("unstable", ()))
        self.extra, self.errors = options.get("extra", ()), set(options.get("errors", ()))
        self.rc, self.hang = options.get("rc", 0), options.get("hang", False)
        self.resume_line, self.twice = options.get("resume_line", True), options.get("twice")
        self.log, self.error = options.get("log", ""), options.get("error", "Boom: x")
        self.interrupt, self.envs = options.get("interrupt", False), []
        self.launches = []  # (task, targets, run id, manifest as written by the executor)
        self.commands = []

    def __call__(self, cmd, *, cwd, env, stdin, stdout, stderr, start_new_session):
        assert stderr == subprocess.STDOUT and start_new_session and cwd == self.root
        assert stdin == subprocess.DEVNULL  # a prompt must never wait (D56)
        assert env["WALLX_CHECKPOINT"] and env["WALLX_REPO"].endswith("wall-x")
        self.commands.append(cmd)
        self.envs.append(env)
        task = cmd[cmd.index("--task") + 1]
        run_id = env["ROBODOJO_RUN_ID"]
        manifest_path = self.root / RESULTS.format(task=task) / f"_resume_{run_id}.json"
        manifest = json.loads(manifest_path.read_text())
        if self.resume_line:  # main.py:186, relative path as RoboDojo prints it
            relative = manifest_path.relative_to(self.root)
            stdout.write(f"[main] resuming from manifest {relative} (success=0 fail=0)\n")
        stdout.write(self.log)
        # seed_manager.init_eval: files by sorted position, minus completed|abandoned|unstable.
        count = len(list(self.layouts.glob(f"{task}_*.json")))
        excluded = set(manifest["abandoned_layout_ids"]) | set(manifest["unstable_layout_ids"])
        targets = [i for i in range(count) if i not in excluded]
        assert int(cmd[cmd.index("--eval-num") + 1]) == len(targets)
        self.launches.append((task, targets, run_id, manifest))
        ran = [lid for lid in targets if lid not in self.unstable] + list(self.extra)
        if self.rc or self.hang:
            ran = []
        if self.twice:
            ran.append(ran[0])
        details = {}
        for index, lid in enumerate(ran):
            record = {
                "layout_id": lid,
                "success": lid % 2 == 0,
                "score": 1.0 if lid % 2 == 0 else 0.25,
            }
            if lid in self.errors:
                record = {"layout_id": lid, "success": False, "score": 0.0, "error": self.error}
            details[str(index)] = record
        if details:
            save_dir = self.root / manifest["save_dir"]
            save_dir.mkdir(parents=True)
            (save_dir / "_result.json").write_text(json.dumps({"details": details}))
            (save_dir / "episode_0000001_cam_head.mp4").write_bytes(b"video")
        if self.rc or self.hang:  # a failed run leaves its manifest, with what it marked
            manifest["unstable_layout_ids"] = sorted(self.unstable)
            manifest_path.write_text(json.dumps(manifest))
        else:
            manifest_path.unlink()  # main.py deletes the manifest when the evaluation completes
        self.unstable.clear()  # unstable once: a rerun of the same layout works
        return Proc(self.rc, self.hang, self.interrupt)


@pytest.fixture
def setup(tmp_path):
    assets = tmp_path / "Assets"
    layouts = assets / "Eval_Layout/RoboDojo/arx_x5/0"
    layouts.mkdir(parents=True)
    sha = {}
    for task, count in COUNTS.items():
        sha[task] = {}
        for i in range(count):
            (layouts / f"{task}_{i}.json").write_text(json.dumps({"task": task, "id": i}))
            sha[task][i] = hashlib.sha256((layouts / f"{task}_{i}.json").read_bytes()).hexdigest()
    root = tmp_path / "RoboDojo"
    root.mkdir()
    (root / "Assets").symlink_to(assets)
    checkpoint = tmp_path / "checkpoint"
    checkpoint.mkdir()
    (checkpoint / "model.safetensors").write_bytes(b"weights")
    cfg = {"upstream": {**PINS, "wallx_checkpoint_sha256": hashlib.sha256(b"weights").hexdigest()}}
    sealed = {
        "layout_set": LAYOUT_SET,
        "candidates": COUNTS,
        "layouts": SEALED_IDS,
        "sha256": {t: {i: sha[t][i] for i in ids} for t, ids in SEALED_IDS.items()},
    }
    wallx = {
        "robodojo_root": str(root),
        "policy_env": "wallx",
        "wallx_checkpoint": str(checkpoint),
        "wallx_repo": str(root / "wall-x"),
    }
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    state = {"model_alone": {"eval_env": "RoboDojo"}, "day1_check": False}

    def make(**fake_options):
        fake = FakeRoboDojo(root, layouts, **fake_options)
        mach = Machine(assets_dir=assets, wallx=wallx, **state)
        executor = make_model_alone_executor(cfg, sealed, mach, run_dir, popen=fake, run=git)
        return executor, fake

    return {"make": make, "run_dir": run_dir, "layouts": layouts, "root": root, "cfg": cfg,
            "sealed": sealed, "state": state, "tmp": tmp_path}  # fmt: skip


def write_log(run_dir, rows):
    (run_dir / "episodes.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_one_launch_per_task_and_later_jobs_read_the_cache(setup, signals):
    execute, fake = setup["make"]()
    rows = [execute(Job("A", "make_kong", lid)) for lid in (1, 3, 4)]
    assert [t for t, *_ in fake.launches] == ["make_kong"]
    assert fake.launches[0][1] == [1, 3, 4]
    assert [(r["success"], r["score"]) for r in rows] == [
        (False, 25.0),
        (False, 25.0),
        (True, 100.0),
    ]
    launch = setup["run_dir"] / "model_alone/make_kong/launch-1"
    assert rows[0]["launch_dir"] == "model_alone/make_kong/launch-1"  # relative: no machine path
    assert (launch / "_result.json").is_file()
    assert (launch / "eval.log").is_file() and (launch / "manifest_start.json").is_file()
    execute(Job("A", "fill_pen_holder", 2))
    assert fake.launches[1][:2] == ("fill_pen_holder", [0, 2])
    assert [s for _, s in signals if s] == [signal.SIGTERM, signal.SIGTERM]  # each group stopped
    execute.close()


def test_command_is_robodojos_own_launcher(setup):
    execute, fake = setup["make"]()
    execute(Job("A", "make_kong", 1))
    [command] = fake.commands
    assert command[:3] == ["bash", "scripts/robodojo.sh", "eval"]
    i = command.index
    assert command[i("--policy-gpu") + 1] == "0" and command[i("--policy-env") + 1] == "wallx"
    assert command[i("--eval-env") + 1] == "RoboDojo"


def test_manifest_abandons_exactly_the_other_ids(setup):
    execute, fake = setup["make"]()
    execute(Job("A", "make_kong", 3))
    _, _, run_id, manifest = fake.launches[0]
    assert manifest["abandoned_layout_ids"] == [0, 2, 5]
    assert manifest["unstable_layout_ids"] == [] and manifest["details"] == {}
    assert manifest["run_id"] == run_id and manifest["save_dir"].endswith(run_id)
    assert manifest["save_dir"].startswith(RESULTS.format(task="make_kong") + "/")
    assert (manifest["config_name"], manifest["eval_seed"], manifest["policy_name"]) == (
        "arx_x5",
        0,
        "WallX",
    )


def test_unstable_layout_is_rerun_alone_with_a_fresh_run_id(setup):
    execute, fake = setup["make"](unstable=[3])
    rows = run(plan_jobs(["A"], ["make_kong"], SEALED_IDS), setup["run_dir"], execute)
    assert [r["status"] for r in rows if r["layout_id"] == 3] == ["infra_error", "done"]
    assert "no result for layout 3" in rows[1]["error"]
    assert str(setup["tmp"]) not in rows[1]["error"]
    assert [targets for _, targets, *_ in fake.launches] == [[1, 3, 4], [3]]
    assert fake.launches[1][3]["abandoned_layout_ids"] == [0, 1, 2, 4, 5]
    assert fake.launches[0][2] != fake.launches[1][2]
    assert len({r["robodojo_run_id"] for r in rows if r["status"] == "done"}) == 2


def test_unstable_ids_from_a_failed_run_are_named(setup):
    execute, fake = setup["make"](unstable=[1], rc=1)
    with pytest.raises(InfraError, match="marked layout 1 unstable"):
        execute(Job("A", "make_kong", 1))
    with pytest.raises(InfraError, match="exited with code 1"):  # 3 has no result: relaunched
        execute(Job("A", "make_kong", 3))
    assert len(fake.launches) == 2


def test_recorded_error_is_an_infrastructure_failure(setup):
    execute, _ = setup["make"](errors=[4])
    with pytest.raises(InfraError, match="Boom"):
        execute(Job("A", "make_kong", 4))


def test_error_on_another_layout_fails_only_that_layout(setup):
    execute, fake = setup["make"](errors=[4])
    rows = run(plan_jobs(["A"], ["make_kong"], SEALED_IDS), setup["run_dir"], execute)
    assert [(r["layout_id"], r["status"]) for r in rows] == [
        (1, "done"),
        (3, "done"),
        (4, "infra_error"),
        (4, "infra_error"),
        (4, "infra_error"),
    ]
    assert "error on layout 4: Boom" in rows[2]["error"]
    assert [targets for _, targets, *_ in fake.launches] == [[1, 3, 4], [4], [4]]


def test_layout_outside_the_targets_is_a_setup_error(setup):
    execute, _ = setup["make"](extra=[0])
    with pytest.raises(ConfigError, match="ran layout 0"):
        execute(Job("A", "make_kong", 1))


def test_layout_recorded_twice_is_a_setup_error(setup):
    execute, _ = setup["make"](twice=True)
    with pytest.raises(ConfigError, match="layout 1 twice"):
        execute(Job("A", "make_kong", 1))


def test_launch_without_the_resume_line_is_a_setup_error(setup):
    execute, _ = setup["make"](resume_line=False)
    with pytest.raises(ConfigError, match="resuming from manifest") as error:
        execute(Job("A", "make_kong", 1))
    assert str(setup["tmp"]) not in str(error.value)


def test_refused_arguments_are_a_setup_error(setup):
    execute, _ = setup["make"](rc=2)
    with pytest.raises(ConfigError, match="refused its arguments"):
        execute(Job("A", "make_kong", 1))


def test_process_failure_fails_the_job_and_relaunches_its_batch_mates(setup):
    execute, fake = setup["make"](rc=1)
    with pytest.raises(InfraError, match="exited with code 1"):
        execute(Job("A", "make_kong", 1))
    fake.rc = 0
    assert execute(Job("A", "make_kong", 3))["score"] == 25.0
    assert [targets for _, targets, *_ in fake.launches] == [[1, 3, 4], [1, 3, 4]]


def test_killed_launch_reports_its_exit_code(setup):
    execute, _ = setup["make"](rc=137)
    with pytest.raises(
        InfraError, match="exited with code 137 .see model_alone/make_kong/launch-1"
    ):
        execute(Job("A", "make_kong", 1))


def test_launch_past_its_timeout_is_stopped_with_its_group(setup, signals):
    execute, _ = setup["make"](hang=True)
    with pytest.raises(InfraError, match="timed out after 14400 s"):
        execute(Job("A", "make_kong", 1))
    assert (99_999_999, signal.SIGTERM) in signals


def faults(execute, task, ids):
    """The InfraError each job raises, in order."""
    found = []
    for lid in ids:
        with pytest.raises(InfraError) as error:
            execute(Job("A", task, lid))
        found.append(error.value)
    return found


def test_faults_of_one_launch_share_its_source(setup):
    execute, fake = setup["make"](errors=[1, 4], unstable=[3])
    found = faults(execute, "make_kong", [1, 3, 4])
    assert {e.source for e in found} == {"model_alone/make_kong/launch-1"}
    assert len(fake.launches) == 1
    execute, _ = setup["make"](rc=1)
    assert faults(execute, "make_kong", [1])[0].source == "model_alone/make_kong/launch-2"


@pytest.mark.parametrize(
    "line",
    [
        "\x1b[0;31m[ERROR] Policy server (PID=4242) exited before opening port 50123.\x1b[0m\n",
        "\x1b[0;31m[ERROR] Policy server timed out after 600s waiting for port 50123.\x1b[0m\n",
    ],
)
def test_wallx_server_that_never_started_is_a_setup_error(setup, line):
    execute, _ = setup["make"](rc=1, resume_line=False, log=line)
    with pytest.raises(ConfigError, match="WallX server did not start"):
        execute(Job("A", "make_kong", 1))


def test_recorded_error_text_loses_machine_paths(setup):
    root, home = setup["root"], Path.home()
    error = f"FileNotFoundError: {root}/Assets/x.usd and {home}/.cache/y"
    execute, _ = setup["make"](errors=[1], error=error)
    message = str(faults(execute, "make_kong", [1])[0])
    assert "<robodojo_root>/Assets/x.usd" in message and "~/.cache/y" in message
    assert str(setup["tmp"]) not in message and str(home) not in message


def test_interrupt_during_a_launch_stops_its_group(setup, signals):
    execute, _ = setup["make"](interrupt=True)
    with pytest.raises(KeyboardInterrupt):
        execute(Job("A", "make_kong", 1))
    assert (99_999_999, signal.SIGTERM) in signals


def test_launch_keeps_local_addresses_off_proxies(setup, monkeypatch):
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.setenv("no_proxy", "example.org")
    execute, fake = setup["make"]()
    execute(Job("A", "make_kong", 1))
    env = fake.envs[0]
    assert env["NO_PROXY"] == env["no_proxy"] == "example.org,127.0.0.1,localhost"


def test_short_timeout_needs_the_day1_flag(setup):
    setup["state"]["model_alone"] = {"eval_env": "RoboDojo", "timeout_s": 600}
    with pytest.raises(ConfigError, match="day1_check"):
        setup["make"]()
    setup["state"]["day1_check"] = True
    execute, _ = setup["make"](hang=True)
    with pytest.raises(InfraError, match="timed out after 600 s"):
        execute(Job("A", "make_kong", 1))


@pytest.mark.parametrize(
    "name",
    [
        "WALLX_TRAIN_CONFIG",
        "EVAL_ENV_TYPE",
        "ROBODOJO_MAX_BASH_RETRIES",
        "ROBODOJO_USD_ASSET_PREFIX",
        "CUDA_VISIBLE_DEVICES",
    ],
)
def test_variables_that_change_the_run_are_refused(setup, monkeypatch, name):
    monkeypatch.setenv(name, "x")
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match=name):
        execute(Job("A", "make_kong", 1))
    assert fake.launches == []


def test_changed_layout_file_stops_before_launching(setup):
    (setup["layouts"] / "make_kong_4.json").write_text("{}")
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match="SHA-256"):
        execute(Job("A", "make_kong", 1))
    assert fake.launches == []


def test_wrong_setup_or_layout_count_stop_before_launching(setup):
    setup["cfg"]["upstream"]["wallx_checkpoint_sha256"] = "0" * 64
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match="model.safetensors"):
        execute(Job("A", "make_kong", 1))
    setup["cfg"]["upstream"]["wallx_checkpoint_sha256"] = hashlib.sha256(b"weights").hexdigest()
    setup["cfg"]["upstream"]["robodojo"] = "c" * 40
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match="pinned"):
        execute(Job("A", "make_kong", 1))
    setup["cfg"]["upstream"]["robodojo"] = PINS["robodojo"]
    (setup["layouts"] / "make_kong_6.json").write_text("{}")
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match="not ids 0 to 5"):
        execute(Job("A", "make_kong", 1))
    assert fake.launches == []


def test_assets_link_elsewhere_stops_before_launching(setup):
    (setup["root"] / "Assets").unlink()
    (setup["root"] / "Assets").symlink_to(setup["tmp"])
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match="Assets"):
        execute(Job("A", "make_kong", 1))
    assert fake.launches == []


def test_finished_jobs_are_not_relaunched(setup):
    rows = [{"key": "A/make_kong/1", "status": "done"}]
    rows += [{"key": "A/make_kong/4", "status": "infra_error"}] * 3  # finished: 3 attempts
    write_log(setup["run_dir"], rows)
    execute, fake = setup["make"]()
    execute(Job("A", "make_kong", 3))
    assert fake.launches[0][1] == [3]
    assert fake.launches[0][3]["abandoned_layout_ids"] == [0, 1, 2, 4, 5]


def test_other_conditions_are_refused(setup):
    execute, fake = setup["make"]()
    for condition in ("B-P1", "C-P3"):
        with pytest.raises(ValueError, match="condition A only"):
            execute(Job(condition, "make_kong", 1))
    assert fake.launches == []


def test_restart_takes_back_results_not_yet_used(setup):
    execute, _ = setup["make"]()
    run([Job("A", "make_kong", 1)], setup["run_dir"], execute)  # 3 and 4 wait in memory
    launch = setup["run_dir"] / "model_alone/make_kong/launch-1"
    (launch / "_result.json").unlink()  # stopped before the copy: read RoboDojo's own file
    execute, fake = setup["make"]()  # the study process restarts
    rows = run(plan_jobs(["A"], ["make_kong"], SEALED_IDS), setup["run_dir"], execute)
    assert fake.launches == []
    assert [(r["layout_id"], r["launch_dir"]) for r in rows] == [
        (lid, "model_alone/make_kong/launch-1") for lid in SEALED_IDS["make_kong"]
    ]
    assert len({r["robodojo_run_id"] for r in rows}) == 1


def test_a_logged_result_is_never_used_again(setup):
    execute, _ = setup["make"]()
    run([Job("A", "make_kong", 1)], setup["run_dir"], execute)
    # The study stops; the log holds layout 1's row, and 3 and 4 wait in launch-1.
    execute, fake = setup["make"]()
    execute(Job("A", "make_kong", 3))
    assert set(execute.cache) == {"A/make_kong/4"}  # layout 1's record is not taken back
    assert fake.launches == []


def recovery_launch(setup, records, abandoned=(0, 2, 5), name="launch-1", resumed=True):
    folder = setup["run_dir"] / "model_alone/make_kong" / name
    folder.mkdir(parents=True)
    run_id = f"study-A_make_kong_{name}_abc"
    start = {"run_id": run_id, "save_dir": f"{RESULTS.format(task='make_kong')}/{run_id}",
             "abandoned_layout_ids": list(abandoned)}  # fmt: skip
    (folder / "manifest_start.json").write_text(json.dumps(start))
    line = f"[main] resuming from manifest {RESULTS.format(task='make_kong')}/_resume_{run_id}.json"
    (folder / "eval.log").write_text(line + "\n" if resumed else "")
    details = {str(i): r for i, r in enumerate(records)}
    (folder / "_result.json").write_text(json.dumps({"details": details}))
    return folder


def test_recovery_skips_errors_finished_jobs_and_unsealed_layouts(setup):
    recovery_launch(
        setup,
        [
            {"layout_id": 0, "success": True, "score": 1.0},  # a target, but not sealed
            {"layout_id": 1, "success": True, "score": 1.0},  # its job is finished
            {"layout_id": 3, "success": False, "score": 0.0, "error": "Boom"},
            {"layout_id": 4, "success": True, "score": 0.5},
        ],
        abandoned=(2, 5),
    )
    write_log(setup["run_dir"], [{"key": "A/make_kong/1", "status": "done"}])
    execute, fake = setup["make"]()
    assert execute(Job("A", "make_kong", 4))["score"] == 50.0  # read back from launch-1
    assert fake.launches == [] and execute.cache == {}  # nothing else was taken back
    rows = run(plan_jobs(["A"], ["make_kong"], SEALED_IDS), setup["run_dir"], execute)
    assert [targets for _, targets, *_ in fake.launches] == [[3, 4]]  # 3's error was not taken
    assert [r["layout_id"] for r in rows[1:]] == [3, 4]


@pytest.mark.parametrize(
    "records, match",
    [
        ([{"layout_id": 0, "success": True, "score": 1.0}], "ran layout 0"),
        ([{"layout_id": 3, "success": True, "score": 1.0}] * 2, "layout 3 twice"),
    ],
)
def test_recovery_is_as_strict_as_a_launch(setup, records, match):
    recovery_launch(setup, records)
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match=match):
        execute(Job("A", "make_kong", 1))
    assert fake.launches == []


def test_recovered_launch_without_the_resume_line_is_a_setup_error(setup):
    recovery_launch(setup, [{"layout_id": 1, "success": True, "score": 1.0}], resumed=False)
    execute, fake = setup["make"]()
    with pytest.raises(ConfigError, match="launch-1: eval.log has no"):
        execute(Job("A", "make_kong", 1))
    assert fake.launches == []


def test_unreadable_recovery_file_names_the_file(setup):
    folder = recovery_launch(setup, [])
    (folder / "_result.json").write_text("{cut short")
    execute, _ = setup["make"]()
    with pytest.raises(ConfigError, match="model_alone/make_kong/launch-1/_result.json") as error:
        execute(Job("A", "make_kong", 1))
    assert str(setup["tmp"]) not in str(error.value)


def test_launch_numbering_continues_after_existing_folders(setup):
    (setup["run_dir"] / "model_alone/make_kong/launch-9").mkdir(parents=True)  # never started
    execute, fake = setup["make"]()
    row = execute(Job("A", "make_kong", 1))
    assert row["launch_dir"].endswith("launch-10") and "launch-10" in fake.launches[0][2]


# Checks against a real RoboDojo checkout, without the simulator: set ROBODOJO_ROOT to a
# RoboDojo 1c17559 checkout with XPolicyLab e17e8b0 (policy/WallX) inside.
STUDY = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
ROBODOJO = Path(os.environ.get("ROBODOJO_ROOT", "/nonexistent"))


def _robodojo_head() -> str:
    done = subprocess.run(["git", "-C", str(ROBODOJO), "rev-parse", "HEAD"],
                          capture_output=True, text=True, check=False)  # fmt: skip
    return done.stdout.strip()


needs_robodojo = pytest.mark.skipif(
    not ROBODOJO.is_dir() or _robodojo_head() != STUDY["upstream"]["robodojo"],
    reason="ROBODOJO_ROOT is not a RoboDojo checkout at upstream.robodojo",
)


def real_executor(tmp_path):
    wallx = {"robodojo_root": str(ROBODOJO), "policy_env": "wallx",
             "wallx_checkpoint": "/c", "wallx_repo": str(ROBODOJO / "wall-x")}  # fmt: skip
    mach = Machine(assets_dir=tmp_path, wallx=wallx, model_alone={"eval_env": "RoboDojo"})
    return make_model_alone_executor(STUDY, {}, mach, tmp_path)


@needs_robodojo
def test_robodojo_launcher_accepts_the_executors_arguments(tmp_path):
    command = real_executor(tmp_path)._command("make_kong", 3)
    done = subprocess.run([*command, "--dry-run"], cwd=ROBODOJO, capture_output=True, text=True,
                          check=False)  # fmt: skip
    assert done.returncode == 0, done.stderr
    assert "eval_num=3" in done.stdout
    line = next(x for x in done.stdout.splitlines() if "dry-run:" in x)
    words = line.split("dry-run: bash ", 1)[1].split()
    assert words[0].endswith("scripts/internal/run_policy_eval.sh")
    assert words[1].endswith("XPolicyLab/policy/WallX")
    # run_policy_eval.sh's contract: DATASET TASK CKPT ENV_CFG ACTION_TYPE SEED POLICY_GPU
    # ENV_GPU POLICY_ENV EVAL_ENV (WallX's eval.sh takes no expert count).
    assert words[2:] == ["RoboDojo", "make_kong", "wall-oss-1.0-lite-robodojo", "arx_x5", "ee",
                         "0", "0", "0", "wallx", "RoboDojo"]  # fmt: skip


@needs_robodojo
def test_robodojo_accepts_the_manifest_save_dir_and_run_id(setup, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "robodojo_path_utils", ROBODOJO / "src/eval_client/path_utils.py"
    )
    path_utils = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(path_utils)
    safe = path_utils.safe_path_component

    execute, fake = setup["make"]()
    execute(Job("A", "make_kong", 1))
    _, _, run_id, manifest = fake.launches[0]
    assert safe(run_id, "ROBODOJO_RUN_ID") == run_id  # main.py:116
    # The folder eval_env.py:96-110 and main.py:157-176 build from the same fields.
    info = safe(manifest["additional_info"], "additional_info", allow_empty=True)
    parent = Path(
        "eval_result",
        "RoboDojo",
        safe(manifest["task_name"], "task_name"),
        safe(manifest["policy_name"], "policy_name"),
        safe(manifest["config_name"], "config_name"),
        safe(f"{manifest['eval_seed']}_{info}", "eval seed"),
    )
    assert str(parent) == RESULTS.format(task="make_kong")  # where the executor wrote it
    monkeypatch.chdir(ROBODOJO)  # RoboDojo resolves save_dir from its own root
    saved = path_utils.validate_resume_save_dir(manifest["save_dir"], parent)
    assert saved == (ROBODOJO / parent / run_id).resolve()


def test_robodojos_output_and_videos_are_kept_in_the_launch_folder(setup):
    """All data stays retrievable from the run folder (D59); RoboDojo's own copy stays too."""
    execute, fake = setup["make"]()
    execute(Job("A", "make_kong", 1))
    launch = setup["run_dir"] / "model_alone/make_kong/launch-1"
    kept = launch / "robodojo_output"
    assert (kept / "episode_0000001_cam_head.mp4").read_bytes() == b"video"
    assert (kept / "_result.json").is_file()
    manifest = json.loads((launch / "manifest_start.json").read_text())
    assert (setup["root"] / manifest["save_dir"] / "episode_0000001_cam_head.mp4").is_file()


def test_a_failed_output_copy_changes_no_result(setup, monkeypatch):
    from planner_study.executors import model_alone

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(model_alone.shutil, "copytree", broken)
    execute, fake = setup["make"]()
    row = execute(Job("A", "make_kong", 4))
    assert row["success"] is True
