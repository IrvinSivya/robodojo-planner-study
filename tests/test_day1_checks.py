"""The day-1 check runner, with a fake machine: no GPU, no simulator, no network."""

import copy
import hashlib
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from planner_study.executors import machine as machine_module
from planner_study.executors import planner

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("day1_checks", ROOT / "scripts/day1_checks.py")
day1 = importlib.util.module_from_spec(spec)
sys.modules["day1_checks"] = day1  # dataclasses look the module up
spec.loader.exec_module(day1)

STUDY = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
UPSTREAM = STUDY["upstream"]
TOKEN = "sk-plan-secret-0123456789"
FORK_INFO = json.dumps({"files": day1.FORK_FILES, "name": "uni-robot-agent", "version": "0.2.0"})
ARM_A_ROWS = ("arm-a-executor", "wallx-adapter", "camera-arm-a", "gpu-memory-a")


def with_models(model=lambda name: f"model-{name}") -> dict:
    cfg = copy.deepcopy(STUDY)
    for name, settings in cfg["planners"].items():
        settings["model"] = model(name)
    return cfg


def healthy(words: list[str], line: str, tmp: Path) -> tuple[int, str]:
    """What a machine that passes every check prints."""
    if "--query-gpu=driver_version" in line:
        return 0, "580.65.06, NVIDIA RTX 6000 Ada Generation, 49140 MiB\n"
    if words[0] == "vulkaninfo":
        return 0, "GPU0:\n\tdeviceType = PHYSICAL_DEVICE_TYPE_DISCRETE_GPU\n\tdeviceName = RTX\n"
    if words[0] == "df":
        return 0, "Filesystem 1024-blocks Used Available Capacity Mounted\n/a 9 1 500000000 1% /\n"
    if "HEAD:Assets" in line:
        return 0, f"{day1.ASSETS_COMMIT}\n{day1.ASSETS_TREE}\n"
    if "rev-parse HEAD" in line:
        return 0, ("abc123\n" if str(ROOT) in line else UPSTREAM["robodojo"] + "\n")
    if "submodule status" in line:
        return 0, (
            f" {UPSTREAM['xpolicylab']} XPolicyLab (heads/main)\n"
            " afca7b09aaaa third_party/IsaacLab (v2)\n d17b54cebbbb third_party/cuRobo (v1)\n"
        )
    if words[0] == "readlink":
        return 0, f"{(tmp / 'RoboDojo/.cache/robodojo_assets_repo/Assets').resolve()}\n"
    if words[0] == "cat":
        return 0, '{"version": "2026.12.01"}\n'
    if words[0] == "grep":
        return 0, "3\n"
    if words[0] == "sha256sum":
        return 0, "".join(f"{sha}  {name}\n" for name, sha in day1.ASSET_SHA256.items())
    if words[0] == "ps":
        return 0, "    1 /sbin/init\n   42 python scripts/day1_checks.py\n"
    if "--query-gpu=memory.used" in line:
        return 0, "30000, 49140\n"
    if "import uni_robot_agent" in line:
        return 0, FORK_INFO + "\n"
    return 0, ""  # git status and diff, python -c imports, the fork's check, GPU processes


class Fake:
    """A machine for the tests: answers commands, never starts a process."""

    gpu_sample_s = 0.01

    def __init__(self, tmp: Path, environ=None, free=True, **answers):
        self.tmp, self.answers, self.free = tmp, answers, free
        self.environ = {"OMNI_KIT_ACCEPT_EULA": "YES", **(environ or {})}  # the checklist's shell
        self.calls: list[str] = []
        self.graces: list[float] = []
        self.ticks = 0

    def run(self, argv, *, cwd=None, timeout=None, log=None, env=None, grace=None):
        words = [str(a) for a in argv]
        line = " ".join(words)
        self.calls.append(line)
        self.graces.append(grace)
        for key, answer in self.answers.items():
            if key in line:
                return answer(words) if callable(answer) else answer
        return healthy(words, line, self.tmp)

    def port_free(self, host, port):
        return self.free

    def http_status(self, url):
        return None

    def now(self):
        return datetime(2026, 12, 17, 9, 0, tzinfo=UTC)

    def monotonic(self):
        self.ticks += 60
        return float(self.ticks)

    def sleep(self, seconds):
        self.slept = getattr(self, "slept", 0) + seconds

    def own_pids(self):
        return {42}


@pytest.fixture
def machine(tmp_path) -> Path:
    for folder in ("RoboDojo/wall-x", "Assets/Eval_Layout/RoboDojo/arx_x5/0", "ckpt", "rt/bin"):
        (tmp_path / folder).mkdir(parents=True)
    data = {
        "assets_dir": str(tmp_path / "Assets"),
        "wallx": {
            "robodojo_root": str(tmp_path / "RoboDojo"),
            "policy_env": "wallx",
            "wallx_checkpoint": str(tmp_path / "ckpt"),
            "wallx_repo": str(tmp_path / "RoboDojo/wall-x"),
        },
        "model_alone": {"eval_env": "RoboDojo"},
        "planner": {"harness": str(tmp_path / "rt/bin/uni-robot-agent"), "options": []},
    }
    path = tmp_path / "machine.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


def run(machine: Path, fake: Fake, *ids: str, **hooks) -> dict:
    """Run the given checks; the report's checks by id, and the report as `_report`."""
    run_dir = machine.parent / "run"
    argv = ["--machine", str(machine), "--run-dir", str(run_dir), "--only", *ids]
    code = day1.main(argv, fake, **hooks)
    report = json.loads((run_dir / "day1_report.json").read_text())
    return {r["id"]: r for r in report["checks"]} | {"_report": report, "_code": code}


def earlier(machine: Path, *ids: str, status="pass", revision="abc123", **extra) -> None:
    """A report from an earlier run in which these checks had `status`; `extra` sets fields
    per id, e.g. data."""
    run_dir = machine.parent / "run"
    run_dir.mkdir(exist_ok=True)
    report = run_dir / "day1_report.json"
    checks = json.loads(report.read_text())["checks"] if report.exists() else []
    for i in ids:
        checks.append({**day1.EMPTY_RESULT, "id": i, "status": status, "revision": revision,
                       "machine_file": "machine.yaml", "observed": ["earlier evidence"],
                       **extra.get(i.replace("-", "_"), {})})  # fmt: skip
    report.write_text(json.dumps({"checks": checks}))


def fake_planner(episode):
    """A planner-executor factory whose episodes run `episode(run_dir, job)`."""

    class Executor:
        def __init__(self, run_dir):
            self.run_dir = Path(run_dir)

        def __call__(self, job):
            return episode(self.run_dir, job)

        def close(self):
            pass

    def make(cfg, sealed, machine, run_dir):
        make.machines.append(machine)
        return Executor(run_dir)

    make.machines = []
    return make


def write_layout(machine: Path, task: str, lid: int) -> str:
    path = machine.parent / f"Assets/Eval_Layout/RoboDojo/arx_x5/0/{task}_{lid}.json"
    path.write_text(json.dumps({"task": task, "id": lid}))
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- The checks and the checklist -----------------------------------------------------------


def test_every_check_has_its_row_id_in_the_checklist_and_needs_only_earlier_checks():
    names = {}
    for line in (ROOT / "docs/day1_checklist.md").read_text().splitlines():
        if line.startswith("| `"):
            cells = line.split(" | ")
            for check_id in re.findall(r"`([a-z0-9-]+)`", cells[0]):
                names[check_id] = cells[1].replace("`", "")
    seen = set()
    for check in day1.CHECKS:
        if not check.row.startswith("(not a row)"):
            row_name = re.sub(r" \(.*\)$", "", check.row.split(" / ", 1)[1])
            assert names.get(check.id) == row_name, check.id
        assert set(check.needs) <= seen, check.id
        seen.add(check.id)
    assert len(seen) == len(day1.CHECKS)


def test_the_fork_file_hashes_are_those_of_the_pinned_fork_commit():
    fork = ROOT / "third_party/uni-robot-agent"
    commit = UPSTREAM["uni_robot_agent_fork_commit"]
    probe = subprocess.run(["git", "-C", fork, "cat-file", "-t", commit], capture_output=True)
    if probe.returncode != 0:
        pytest.skip("the fork checkout (scripts/setup_uni_robot_agent.sh) is not here")
    for rel, sha in day1.FORK_FILES.items():
        blob = subprocess.run(
            ["git", "-C", fork, "show", f"{commit}:uni_robot_agent/{rel}"],
            capture_output=True,
            check=True,
        ).stdout
        assert hashlib.sha256(blob).hexdigest() == sha, rel


def test_a_check_passes_or_fails_on_the_checklist_values(machine):
    results = run(machine, Fake(machine.parent), "machine-driver", "machine-disk")
    assert results["machine-driver"]["status"] == "pass"
    assert results["machine-disk"]["status"] == "pass"

    old_driver = (0, "550.54.15, NVIDIA RTX 6000, 49140 MiB\n")
    fake = Fake(machine.parent, **{"--query-gpu=driver_version": old_driver})
    results = run(machine, fake, "machine-driver", "machine-disk")
    assert results["machine-driver"]["status"] == "fail"
    assert "570 or 580" in results["machine-driver"]["reason"]
    assert results["machine-disk"]["status"] == "pass"  # nothing needs the driver check


def test_rows_for_a_person_are_manual_never_pass(machine):
    results = run(machine, Fake(machine.parent), "model-names", "gripper", cfg=with_models())
    assert results["model-names"]["status"] == "manual"  # even with every string set
    assert not results["model-names"]["partial"]
    assert "planners.claude_opus.model: model-claude_opus" in results["model-names"]["observed"]
    assert results["gripper"]["status"] == "manual"
    assert "0 closed to 1 open" in results["gripper"]["todo"][0]
    assert "To do (a person)" in (machine.parent / "run/day1_report.md").read_text()


def test_installs_that_are_not_the_fork_fail(machine):
    other = dict(day1.FORK_FILES, **{"services/deployment/manager.py": "0" * 64})
    info = json.dumps({"files": other, "name": "uni-robot-agent", "version": "0.2.0"})
    fake = Fake(machine.parent, **{"import uni_robot_agent": (0, info)})
    result = run(machine, fake, "harness-install")["harness-install"]
    assert result["status"] == "fail"
    assert "services/deployment/manager.py" in result["reason"]


def test_options_must_point_at_the_checked_folders(machine, tmp_path):
    data = yaml.safe_load(machine.read_text())
    data["planner"]["options"] = ["--native-root", str(tmp_path / "other"), "--assets-dir",
                                  str(tmp_path / "Assets")]  # fmt: skip
    machine.write_text(yaml.safe_dump(data))
    results = run(machine, Fake(machine.parent), "robodojo-checkout", "assets")
    assert results["robodojo-checkout"]["status"] == "fail"
    assert "--native-root" in results["robodojo-checkout"]["reason"]
    assert results["assets"]["status"] == "pass"

    near = (0, f"{tmp_path}/elsewhere/.cache/robodojo_assets_repo/Assets\n")
    result = run(machine, Fake(machine.parent, readlink=near), "assets")["assets"]
    assert result["status"] == "fail"  # the same ending is not enough


def test_planner_checks_skip_while_the_models_are_null(machine):
    def never(*args):
        raise AssertionError("no episode may start while the models are null")

    fake = Fake(
        machine.parent,
        environ={"CLAUDE_CODE_OAUTH_TOKEN": TOKEN},
        **{"check_claude_plan_login.py": (0, "model: x\nlive check: PASS\n")},
    )
    earlier(machine, *day1.BASE, "harness-install")
    results = run(machine, fake, "login-claude", "episode-end", make_planner=never,
                  cfg=with_models(lambda name: None))  # fmt: skip
    assert results["login-claude"]["status"] == "pass"
    assert results["login-claude.leftovers"]["status"] == "pass"
    assert results["episode-end"]["status"] == "skipped"
    assert "planners.claude_opus.model is null" in results["episode-end"]["reason"]
    assert "episode-end.leftovers" not in results  # nothing started, nothing to look for


def test_a_failed_check_stops_the_checks_that_need_it(machine):
    fake = Fake(machine.parent, **{"RoboDojo rev-parse HEAD": (0, "0" * 40 + "\n")})
    ids = ("robodojo-checkout", "assets", "layout-files", "arm-a-executor")
    results = run(machine, fake, *ids)
    assert results["robodojo-checkout"]["status"] == "fail"
    assert "not at 1c17559" in results["robodojo-checkout"]["reason"]
    for later in ids[1:]:
        assert results[later]["status"] == "skipped"
        assert "stopped after robodojo-checkout" in results[later]["reason"]
    assert results["_report"]["stopped_after"] == "robodojo-checkout"
    assert not any("run_study.py" in call for call in fake.calls)


def test_dry_run_prints_the_commands_and_runs_nothing(machine, capsys):
    write_layout(machine, "swap_blocks", 0)
    fake = Fake(machine.parent)
    run_dir = machine.parent / "run"
    argv = ["--machine", str(machine), "--run-dir", str(run_dir), "--dry-run"]
    day1.main(argv, fake, cfg=with_models())
    out = capsys.readouterr().out
    assert "vulkaninfo --summary" in out
    assert "scripts/run_study.py --run-dir <run_dir>/executors" in out
    assert "--sealed <repo>/configs/check_layouts.yaml --conditions A --tasks make_kong" in out
    assert "--machine <machine-file>" in out
    assert "then arm-a-executor.leftovers: ps -eo" in out
    assert "git -C <robodojo_root>/XPolicyLab rev-parse HEAD" in out  # wallx-setup
    assert re.search(r"<harness_runtime>/bin/uni-robot-agent run .*--task swap_blocks", out)
    assert re.search(
        r"--output-dir '<run_dir>/time-limit/attempt-<k>'.*--episode-timeout-s 300", out
    )
    assert fake.calls == []
    assert not run_dir.exists()


# --- The report -----------------------------------------------------------------------------


def test_the_report_is_written_after_each_check(machine):
    report = machine.parent / "run/day1_report.json"
    seen = {}

    def df(words):
        seen.update({r["id"]: r["status"] for r in json.loads(report.read_text())["checks"]})
        return healthy(words, " ".join(words), machine.parent)

    fake = Fake(machine.parent, **{"df -Pk": df})
    results = run(machine, fake, "machine-driver", "machine-disk")
    assert seen == {"machine-driver": "pass"}  # on disk before the next check started
    assert results["_report"]["machine_file"] == "machine.yaml"
    assert results["_report"]["study_revision"] == "abc123"
    assert results["machine-disk"]["revision"] == "abc123"


def test_a_run_dir_inside_the_repo_is_refused(machine):
    run_dir = ROOT / "results" / "day1-test-refused"
    with pytest.raises(SystemExit, match="inside the study repo"):
        day1.main(["--machine", str(machine), "--run-dir", str(run_dir)], Fake(machine.parent))
    assert not run_dir.exists()


def test_the_report_holds_no_paths_secrets_or_variable_values(machine):
    home_path = f"{Path.home()}/somewhere/scipy"
    root_path = f"{machine.parent}/RoboDojo/env"
    error = f"ModuleNotFoundError at {home_path} in {root_path}; token {TOKEN}\n"

    def crash(*args):
        raise RuntimeError(f"crashed in {machine.parent}/run/x and {home_path} with {TOKEN}")

    write_layout(machine, "swap_blocks", 0)
    earlier(machine, *day1.PLANNER_BASE)
    fake = Fake(
        machine.parent,
        environ={"CLAUDE_CODE_OAUTH_TOKEN": TOKEN, "ANTHROPIC_BASE_URL": "http://10.1.2.3:9"},
        **{"import scipy": (1, error)},
    )
    results = run(machine, fake, "episode-end", make_planner=crash, cfg=with_models())
    assert results["episode-end"]["reason"].startswith("RuntimeError: crashed in <run_dir>/x")
    results = run(machine, fake, "harness-install")
    assert results["harness-install"]["status"] == "fail"
    assert any(
        "<harness_runtime>/bin/python -c" in c for c in results["harness-install"]["commands"]
    )
    assert run(machine, fake, "shell-variables")["shell-variables"]["status"] == "fail"
    run_dir = machine.parent / "run"
    for name in ("day1_report.md", "day1_report.json"):
        text = (run_dir / name).read_text()
        assert "ANTHROPIC_BASE_URL" in text  # the name only
        for secret in (TOKEN, "10.1.2.3", str(Path.home()), str(machine.parent)):
            assert secret not in text, (name, secret)
        assert "<robodojo_root>/env" in text and "~/somewhere/scipy" in text


def test_an_unreadable_earlier_report_is_kept_aside(machine):
    run_dir = machine.parent / "run"
    run_dir.mkdir()
    (run_dir / "day1_report.json").write_text("{not json")
    results = run(machine, Fake(machine.parent), "machine-driver")
    assert results["machine-driver"]["status"] == "pass"
    assert "could not be read" in results["_report"]["notes"][0]
    assert list(run_dir.glob("day1_report.unreadable-*.json"))


def df_free(**gib):
    """A df fake: free GiB by the last folder name of the path asked about (D54)."""

    def df(words):
        free = gib[Path(words[-1]).name] * 1024**2
        return 0, f"Filesystem 1024-blocks Used Available Capacity Mounted\n/a 9 1 {free} 1% /\n"

    return df


def test_disk_needs_room_for_outputs_not_for_a_fresh_install(machine):
    """The VM on 2026-12-16: 28 GB free everywhere passes; 150 GB is no longer asked (D54)."""
    fake = Fake(machine.parent, **{"df -Pk": df_free(RoboDojo=28, Assets=28, run=28)})
    result = run(machine, fake, "machine-disk")["machine-disk"]
    assert result["status"] == "pass"
    assert "run_dir: 28 GB free (needs 20)" in json.dumps(result)


def test_disk_fails_when_the_run_folder_has_too_little_room(machine):
    fake = Fake(machine.parent, **{"df -Pk": df_free(RoboDojo=12, Assets=12, run=19)})
    result = run(machine, fake, "machine-disk")["machine-disk"]
    assert result["status"] == "fail"
    assert "the disk of run_dir has less than 20 GB free" in json.dumps(result)
    assert "robodojo_root has less" not in json.dumps(result)


def test_disk_fails_when_robodojo_has_too_little_room(machine):
    fake = Fake(machine.parent, **{"df -Pk": df_free(RoboDojo=9, Assets=9, run=40)})
    result = run(machine, fake, "machine-disk")["machine-disk"]
    assert result["status"] == "fail"
    assert "the disk of robodojo_root has less than 10 GB free" in json.dumps(result)


# --- Dependencies, reruns and stale results ------------------------------------------------


def test_a_rerun_keeps_the_other_results(machine):
    run(machine, Fake(machine.parent), "machine-driver")
    results = run(machine, Fake(machine.parent), "machine-disk")
    assert results["machine-driver"]["status"] == "pass"
    assert results["machine-disk"]["status"] == "pass"


def test_a_rerun_or_failure_marks_the_dependent_results_stale(machine):
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup", "arm-a-executor", "wallx-adapter")
    bad_head = {"RoboDojo rev-parse HEAD": (0, "0" * 40 + "\n")}
    results = run(machine, Fake(machine.parent, **bad_head), "robodojo-checkout")
    assert "robodojo-checkout failed" in results["arm-a-executor"]["stale"]
    assert "robodojo-checkout failed" in results["wallx-adapter"]["stale"]
    assert "stale" not in results["assets"]  # does not need the checkout
    results = run(machine, Fake(machine.parent), "wallx-adapter")
    assert results["wallx-adapter"]["status"] == "skipped"
    assert "stale" in results["wallx-adapter"]["reason"]


def test_results_from_another_commit_do_not_count(machine):
    earlier(machine, "arm-a-executor", revision="def456")
    result = run(machine, Fake(machine.parent), "wallx-adapter")["wallx-adapter"]
    assert result["status"] == "skipped"
    assert "another study commit" in result["reason"]


def test_partly_manual_checks_satisfy_their_dependents_and_manual_ones_do_not(machine):
    earlier(machine, "arm-a-executor", status="manual", arm_a_executor={"partial": True})
    assert run(machine, Fake(machine.parent), "camera-arm-a")["camera-arm-a"]["status"] == "fail"

    (machine.parent / "run/day1_report.json").unlink()
    earlier(machine, "arm-a-executor", status="manual", arm_a_executor={"partial": False})
    result = run(machine, Fake(machine.parent), "camera-arm-a")["camera-arm-a"]
    assert result["status"] == "skipped" and "manual" in result["reason"]


def test_after_a_stop_later_checks_keep_their_earlier_evidence(machine):
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup", "arm-a-executor")
    bad_head = {"RoboDojo rev-parse HEAD": (0, "0" * 40 + "\n")}
    ids = ("robodojo-checkout", "layout-files", "arm-a-executor")
    results = run(machine, Fake(machine.parent, **bad_head), *ids)
    for kept in ("layout-files", "arm-a-executor"):
        assert results[kept]["status"] == "pass"
        assert results[kept]["observed"] == ["earlier evidence"]
        assert "not run on 2026-12-17: stopped after robodojo-checkout" in results[kept]["notes"]
    assert "stale" in results["arm-a-executor"]
    assert "stale" not in results["layout-files"]


def test_existing_executor_rows_keep_the_earlier_result(machine):
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup", "arm-a-executor")
    executors = machine.parent / "run/executors"
    executors.mkdir()
    (executors / "episodes.jsonl").write_text(
        json.dumps({"key": "A/make_kong/0", "condition": "A"})
    )
    fake = Fake(machine.parent)
    results = run(machine, fake, "arm-a-executor")
    assert results["arm-a-executor"]["status"] == "pass"
    assert "already has arm A rows" in results["arm-a-executor"]["notes"][0]
    assert "arm-a-executor.leftovers" not in results
    assert not any("run_study.py" in call for call in fake.calls)


def test_an_interrupt_records_the_check_and_stops(machine):
    def interrupt(words):
        raise KeyboardInterrupt

    fake = Fake(
        machine.parent,
        environ={"CLAUDE_CODE_OAUTH_TOKEN": TOKEN},
        **{"check_claude_plan_login.py": interrupt},
    )
    results = run(machine, fake, "login-claude", "arm-a-executor")
    assert results["login-claude"]["status"] == "fail"
    assert results["login-claude"]["reason"] == day1.INTERRUPTED
    assert results["login-claude.leftovers"]["status"] == "pass"  # processes are looked for
    assert results["arm-a-executor"]["reason"] == "stopped after login-claude"
    assert results["_code"] == 1


# --- Runs through the executors ------------------------------------------------------------


def write_arm_a_launch(words: list[str]) -> tuple[int, str]:
    """What run_study.py leaves after a good arm A run on make_kong 0 and 50."""
    run_dir = Path(words[words.index("--run-dir") + 1])
    base = run_dir / "model_alone/make_kong"
    launch = base / f"launch-{len(list(base.glob('launch-*'))) + 1}"
    launch.mkdir(parents=True)
    others = [i for i in range(65) if i not in (0, 50)]
    (launch / "manifest_start.json").write_text(json.dumps({"abandoned_layout_ids": others}))
    (launch / "eval.log").write_text(
        f"[main] resuming from manifest x\n{day1.RENDER_SYNC}\n"
        "INFO websocket policy server listening on ws://127.0.0.1:19001\n"
    )
    details = {"0": {"layout_id": 0, "score": 0.5}, "1": {"layout_id": 50, "score": 1.0}}
    (launch / "_result.json").write_text(json.dumps({"details": details}))
    with open(run_dir / "episodes.jsonl", "a") as log:
        for lid in (0, 50):
            row = {"key": f"A/make_kong/{lid}", "condition": "A", "task": "make_kong",
                   "layout_id": lid, "attempt": 1, "status": "done", "score": 50.0,
                   "launch_dir": f"model_alone/make_kong/{launch.name}"}  # fmt: skip
            log.write(json.dumps(row) + "\n")
    return 0, ""


def test_arm_a_executor_and_the_rows_read_from_it(machine):
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    fake = Fake(machine.parent, **{"run_study.py": write_arm_a_launch})
    results = run(machine, fake, *ARM_A_ROWS)
    arm_a = results["arm-a-executor"]
    assert arm_a["status"] == "manual" and arm_a["partial"]  # seeds are read by a person
    assert "seeds 0 and 50" in arm_a["todo"][0]
    assert fake.graces[fake.calls.index(next(c for c in fake.calls if "run_study" in c))] == 540
    leftovers = results["arm-a-executor.leftovers"]
    assert leftovers["status"] == "pass"
    assert "WallX server port 19001: free" in leftovers["observed"]
    for derived in ARM_A_ROWS[1:]:
        assert results[derived]["status"] == "pass", results[derived]
    assert "headroom 19140 MiB" in results["gpu-memory-a"]["observed"][0]
    assert results["assets"]["status"] == "pass"  # the earlier run's results are kept
    assert "partly manual" in (machine.parent / "run/day1_report.md").read_text()


def test_gpu_memory_fails_near_the_cards_own_total(machine):
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    near_full = {"--query-gpu=memory.used": (0, "47000, 49140\n")}
    fake = Fake(machine.parent, **{"run_study.py": write_arm_a_launch}, **near_full)
    result = run(machine, fake, "arm-a-executor", "gpu-memory-a")["gpu-memory-a"]
    assert result["status"] == "fail"
    assert "above 95% of the card's 49140 MiB" in result["reason"]


@pytest.mark.parametrize(
    "trouble, why",
    [({"query-compute-apps": (0, "777, python\n")}, "processes still use the GPU"),
     ({"free": False}, "environment port 18760 is taken")],
)  # fmt: skip
def test_leftovers_fail_on_gpu_processes_and_taken_ports(machine, trouble, why):
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    free = trouble.pop("free", True)
    fake = Fake(machine.parent, free=free, **{"run_study.py": write_arm_a_launch}, **trouble)
    results = run(machine, fake, *ARM_A_ROWS)
    assert results["arm-a-executor.leftovers"]["status"] == "fail"
    assert why in results["arm-a-executor.leftovers"]["reason"]
    assert results["wallx-adapter"]["status"] == "skipped"
    assert results["_report"]["stopped_after"] == "arm-a-executor.leftovers"


def test_leftover_processes_fail_and_stop_the_run(machine):
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    ps = (
        0,
        "  777 /opt/isaac-sim/kit/kit --ext-folder x\n  778 /opt/conda/envs/wallx/bin/python\n",
    )
    fake = Fake(machine.parent, **{"run_study.py": write_arm_a_launch, "ps -eo": ps})
    results = run(machine, fake, *ARM_A_ROWS)
    leftovers = results["arm-a-executor.leftovers"]
    assert leftovers["status"] == "fail"
    assert "pid 777 kit (isaac)" in leftovers["observed"][0]
    assert "pid 778 python (/envs/wallx/)" in leftovers["observed"][0]
    assert results["wallx-adapter"]["status"] == "skipped"


def write_planner_run(chunks_in_row: int):
    """What run_study.py leaves after B-P3 and C-P3 on make_kong 0 and 50."""

    def write(words):
        run_dir = Path(words[words.index("--run-dir") + 1])
        for condition in day1.PLANNER_CONDITIONS:
            for lid in (0, 50):
                attempt = f"episodes/{condition}/make_kong/{lid}/attempt-1"
                folder = run_dir / attempt / "robodojo_1"
                folder.mkdir(parents=True)
                (folder / "service.log").write_text(f"{day1.URA_KIT}\n{day1.RENDER_SYNC}\n")
                row = {"key": f"{condition}/make_kong/{lid}", "condition": condition,
                       "task": "make_kong", "layout_id": lid, "status": "done", "score": 0.0,
                       "planner_turns": 5, "tool_calls": 9, "agent_minutes": 3.0,
                       "wall_minutes": 5.0, "attempt_dir": attempt,
                       "planner_models_reported": ["model-claude_opus"]}  # fmt: skip
                if condition == "C-P3":
                    for n in (1, 2):
                        session = folder / f"actor_sessions/s{n}"
                        session.mkdir(parents=True)
                        (session / "summary.json").write_text(json.dumps({"chunks_executed": n}))
                    starts = "".join(f"{day1.MEMORY_START}{n} (k) at step {n}: x\n" for n in (1, 2))
                    (run_dir / attempt / "bridge.log").write_text(starts)
                    row |= {"robot_model_calls": 2, "robot_model_chunks": chunks_in_row,
                            "memory_restarts": 1}  # fmt: skip
                with open(run_dir / "episodes.jsonl", "a") as log:
                    log.write(json.dumps(row) + "\n")
        (run_dir / "wallx_server").mkdir()
        (run_dir / "wallx_server/server-1.log").write_text(
            "websocket policy server listening on ws://127.0.0.1:19000\n"
        )
        return 0, ""

    return write


PLANNER_ROWS = ("planner-executor", "camera-planner", "gpu-memory-c", "episode-minutes")


def planner_executor_needs(machine: Path) -> None:
    episode_end = machine.parent / "run/episode-end/r"
    episode_end.mkdir(parents=True)
    (episode_end / "service.log").write_text(f"{day1.URA_KIT}\n{day1.RENDER_SYNC}\n")
    earlier(machine, *day1.PLANNER_BASE, "layout-files", "wallx-setup", "arm-a-executor",
            "episode-end", arm_a_executor={"data": {"wall_s": 900}},
            episode_end={"data": {"run_folder": "episode-end/r"}})  # fmt: skip


def test_planner_executor_counts_robot_model_use_from_the_files(machine):
    planner_executor_needs(machine)
    fake = Fake(machine.parent, **{"run_study.py": write_planner_run(chunks_in_row=3)})
    results = run(machine, fake, *PLANNER_ROWS, cfg=with_models())
    for check_id in PLANNER_ROWS:
        assert results[check_id]["status"] == "pass", results[check_id]
    assert "WallX server port 19000: free" in results["planner-executor.leftovers"]["observed"]
    assert len([o for o in results["camera-planner"]["observed"] if "found" in o]) == 5


def test_planner_executor_fails_when_a_row_differs_from_the_files(machine):
    planner_executor_needs(machine)
    fake = Fake(machine.parent, **{"run_study.py": write_planner_run(chunks_in_row=99)})
    result = run(machine, fake, "planner-executor", cfg=with_models())["planner-executor"]
    assert result["status"] == "fail"
    assert "robot_model_chunks" in result["reason"]


# --- Single planner episodes ----------------------------------------------------------------


def test_the_hung_harness_check_with_the_real_planner_executor(machine, monkeypatch):
    refused = set(planner.PLANNER_ENV)
    for name in list(os.environ):
        if name not in planner.PLANNER_ENV_ALLOWED and (
            name in refused or name.startswith(planner.PLANNER_ENV_PREFIXES)
        ):
            monkeypatch.delenv(name)
    signals = []

    def killpg(pid, sig):
        signals.append(sig)
        if sig == 0:
            raise ProcessLookupError

    monkeypatch.setattr(machine_module, "killpg", killpg)

    class Hanging:
        pid, returncode = 4321, None

        def wait(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired("uni-robot-agent", timeout)
            self.returncode = -15
            return -15

        def poll(self):
            return self.returncode

    sha = write_layout(machine, "make_kong", 0)
    layouts = {"layout_set": "Assets/Eval_Layout/RoboDojo/arx_x5/0", "layouts": {"make_kong": [0]},
               "sha256": {"make_kong": {0: sha}}}  # fmt: skip
    made = []

    def make(cfg, sealed, machine_settings, run_dir):
        made.append(machine_settings)
        return planner.make_planner_executor(
            cfg, layouts, machine_settings, run_dir, popen=lambda *a, **k: Hanging(),
            port_free=lambda host, port: True, http_status=lambda url: None,
        )  # fmt: skip

    earlier(machine, *day1.PLANNER_BASE)
    results = run(machine, Fake(machine.parent), "hung-harness", make_planner=make,
                  cfg=with_models())  # fmt: skip
    assert results["hung-harness"]["status"] == "pass", results["hung-harness"]
    assert results["hung-harness.leftovers"]["status"] == "pass"
    assert made[0].day1_check and made[0].planner["harness_guard_s"] == 120
    assert signal.SIGTERM in signals
    assert any("start-up" in o for o in results["hung-harness"]["observed"])


def test_episode_end_and_the_rows_read_from_its_run_folder(machine):
    write_layout(machine, "swap_blocks", 0)
    runtime = machine.parent / "runtime"
    runtime.mkdir()
    (runtime / "runtime.json").write_text(
        json.dumps({"python": str(runtime / "bin/python"), "package_version": "0.2.0"})
    )

    def episode(run_dir, job):
        run = run_dir / f"episodes/{job.condition}/{job.task}/{job.layout_id}/attempt-1/robodojo_1"
        (run / "environment/videos").mkdir(parents=True)
        (run / "environment/videos/episode_cam_head.mp4").write_bytes(b"")
        outcome = {"native_score": 1.0, "native_unstable": False, "native_physx_broken": False,
                   "layout_id": 0, "video_error": None}  # fmt: skip
        (run / "native_outcome.json").write_text(json.dumps(outcome))
        config = {"depth": False, "no_sam3": True, "skill_writing": False,
                  "include_extra_task_requirements": False}  # fmt: skip
        (run / "result.json").write_text(json.dumps({"config": config}))
        record = {"runtime": "robodojo", "recipe_digest": "d" * 64,
                  "runtime_manifest": str(runtime / "runtime.json")}  # fmt: skip
        (run / "deployment.json").write_text(json.dumps(record))
        return {"success": True, "score": 100.0}

    earlier(machine, *day1.PLANNER_BASE)
    ids = ("episode-end", "run-settings")
    fake = Fake(machine.parent)
    results = run(machine, fake, *ids, make_planner=fake_planner(episode), cfg=with_models())
    for check_id in ids:
        assert results[check_id]["status"] == "pass", results[check_id]
    observed = " ".join(results["episode-end"]["observed"])
    n = len(day1.FORK_FILES)
    assert f"environment runtime: {n} of {n} files" in observed
    assert any(str(runtime / "bin/python") in call for call in fake.calls)


# --- System.run -----------------------------------------------------------------------------


class Proc:
    """A fake process for System.run."""

    pid = 99

    def __init__(self, behaviour):
        self.behaviour, self.returncode = behaviour, None

    def communicate(self, timeout=None):
        if self.behaviour == "timeout":
            raise subprocess.TimeoutExpired("x", timeout)
        if self.behaviour == "interrupt":
            raise KeyboardInterrupt
        self.returncode = 0
        return b"out", None

    def poll(self):
        return self.returncode


@pytest.mark.parametrize("behaviour", ["done", "timeout", "interrupt"])
def test_system_run_stops_the_group_only_when_the_command_did_not_end(behaviour):
    stops = []
    system = day1.System(popen=lambda *a, **k: Proc(behaviour), stop=lambda p, g: stops.append(g))
    if behaviour == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            system.run(["x"], timeout=1, grace=540)
    else:
        code, out = system.run(["x"], timeout=1, grace=540)
        assert (code, out) == ((0, "out") if behaviour == "done" else (None, ""))
    assert stops == ([] if behaviour == "done" else [540])


def test_own_pids_cover_every_ancestor(monkeypatch):
    """On the VM (2026-12-16) the tmux server that ran the checks was taken for a leftover:
    its command line held `--skip login-claude` (D55)."""
    chain = {500: 400, 400: 300, 300: 1}  # checks -> shell -> tmux server -> init
    monkeypatch.setattr(day1.os, "getpid", lambda: 500)
    monkeypatch.setattr(day1, "parent_pid", lambda pid: chain.get(pid, 0))
    assert day1.System().own_pids() == {500, 400, 300}


def test_own_pids_stop_on_a_loop_or_an_unknown_parent(monkeypatch):
    monkeypatch.setattr(day1.os, "getpid", lambda: 7)
    monkeypatch.setattr(day1, "parent_pid", lambda pid: {7: 8, 8: 7}[pid])
    assert day1.System().own_pids() == {7, 8}


def test_parent_pid_reads_the_real_system():
    import os

    assert day1.parent_pid(os.getpid()) == os.getppid()
    assert os.getppid() in day1.System().own_pids()


@pytest.mark.parametrize("value", ["", "no"])
def test_shell_check_fails_without_the_kit_licence_variable(machine, value):
    """On the VM (2026-12-16) arm A's Isaac Sim waited 35 min at its licence question (D56)."""
    fake = Fake(machine.parent, environ={"OMNI_KIT_ACCEPT_EULA": value})
    result = run(machine, fake, "shell-variables")["shell-variables"]
    assert result["status"] == "fail"
    assert "export OMNI_KIT_ACCEPT_EULA=YES" in json.dumps(result)


def test_child_processes_get_no_keyboard_input(machine):
    seen = []

    class Done:
        returncode = 0

        def communicate(self, timeout=None):
            return b"", None

        def poll(self):
            return 0

    def popen(argv, **kwargs):
        seen.append(kwargs.get("stdin"))
        return Done()

    day1.System(popen=popen).run(["true"], timeout=5, grace=1)
    assert seen == [subprocess.DEVNULL]


def test_failed_earlier_launches_do_not_count_and_dependents_read_the_new_one(machine):
    """On the VM (2026-12-16) two tries that logged no rows left launch-1 and launch-2 (D56)."""
    base = machine.parent / "run/executors/model_alone/make_kong"
    for name in ("launch-1", "launch-2"):
        (base / name).mkdir(parents=True)
        (base / name / "eval.log").write_text("setup_eval_policy_server.sh: conda: not found\n")
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    fake = Fake(machine.parent, **{"run_study.py": write_arm_a_launch})
    results = run(machine, fake, *ARM_A_ROWS)
    arm_a = results["arm-a-executor"]
    assert arm_a["status"] == "manual" and arm_a["partial"], arm_a
    assert arm_a["data"]["launch"] == "launch-3"
    assert "launch-3/eval.log" in arm_a["todo"][0]
    for derived in ARM_A_ROWS[1:]:
        assert results[derived]["status"] == "pass", results[derived]


def test_rows_from_two_launches_fail_the_one_launch_check(machine):
    def two_launches(words):
        write_arm_a_launch(words)
        run_dir = Path(words[words.index("--run-dir") + 1])
        (run_dir / "model_alone/make_kong/launch-2").mkdir()
        return 0, ""

    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    fake = Fake(machine.parent, **{"run_study.py": two_launches})
    result = run(machine, fake, "arm-a-executor")["arm-a-executor"]
    assert result["status"] == "fail" and "not exactly one launch" in result["reason"]


def ps_answers(*rounds):
    """A ps fake: each call answers with the next round's lines; the last round repeats."""
    calls = iter(rounds)

    def ps(words):
        lines = next(calls, rounds[-1])
        return 0, "".join(f"{line}\n" for line in lines)

    return ps


def test_a_helper_that_exits_on_its_own_is_not_a_leftover(machine):
    """Isaac Sim's telemetry helper outlived the harness by moments on the VM (D61)."""
    telemetry = "  3658 /isaac-sim/kit/omni.telemetry.transmitter --no-window"
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    fake = Fake(machine.parent, **{"run_study.py": write_arm_a_launch,
                                   "ps -eo": ps_answers([telemetry], [telemetry], [])})  # fmt: skip
    leftovers = run(machine, fake, *ARM_A_ROWS)["arm-a-executor.leftovers"]
    assert leftovers["status"] == "pass", leftovers
    assert fake.slept == 2 * day1.LEFTOVER_POLL_S
    assert "ps: waited 20 s for processes to exit on their own" in leftovers["observed"]


def test_a_process_that_stays_is_a_leftover_after_the_wait(machine):
    stuck = "  4100 /isaac-sim/kit/kit --exec eval_client.py"
    earlier(machine, *day1.BASE, "layout-files", "wallx-setup")
    fake = Fake(machine.parent, **{"run_study.py": write_arm_a_launch,
                                   "ps -eo": ps_answers([stuck])})  # fmt: skip
    leftovers = run(machine, fake, *ARM_A_ROWS)["arm-a-executor.leftovers"]
    assert leftovers["status"] == "fail"
    assert fake.slept == day1.LEFTOVER_WAIT_S
    assert "pid 4100 kit (isaac)" in leftovers["observed"][0]
