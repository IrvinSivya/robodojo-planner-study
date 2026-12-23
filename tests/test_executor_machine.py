import hashlib
import signal
import subprocess
from pathlib import Path

import pytest

from planner_study.executors import machine
from planner_study.executors.machine import (
    Machine,
    check_environment,
    child_environment,
    layout_file,
    machine_places,
    scrub,
    stop_group,
    wallx_setup,
)
from planner_study.runner import ConfigError

PINS = {"robodojo": "a" * 40, "xpolicylab": "b" * 40, "wallx_serving": "c" * 40}


@pytest.fixture(autouse=True)
def no_real_signals(monkeypatch):
    """No test may signal a real process group; each check starts afresh."""

    def refuse(group, sig):
        raise AssertionError(f"signal {sig} to process group {group}")

    monkeypatch.setattr(machine, "killpg", refuse)
    machine._checked.clear()


def sealed_for(content: bytes) -> dict:
    return {
        "layout_set": "Assets/Eval_Layout/RoboDojo/arx_x5/0",
        "layouts": {"make_kong": [13]},
        "sha256": {"make_kong": {13: hashlib.sha256(content).hexdigest()}},
    }


def test_layout_file_checks_the_sealed_hash(tmp_path):
    folder = tmp_path / "Eval_Layout/RoboDojo/arx_x5/0"
    folder.mkdir(parents=True)
    (folder / "make_kong_13.json").write_bytes(b"{}")
    path, digest = layout_file(tmp_path, sealed_for(b"{}"), "make_kong", 13)
    assert path == folder / "make_kong_13.json" and len(digest) == 64
    with pytest.raises(ConfigError, match="SHA-256") as error:
        layout_file(tmp_path, sealed_for(b"[]"), "make_kong", 13)
    assert str(tmp_path) not in str(error.value)  # no machine paths in messages
    with pytest.raises(ConfigError, match="not a sealed"):
        layout_file(tmp_path, sealed_for(b"{}"), "make_kong", 4)
    (folder / "make_kong_13.json").unlink()
    with pytest.raises(ConfigError, match="missing"):
        layout_file(tmp_path, sealed_for(b"{}"), "make_kong", 13)


def test_machine_file_needs_the_assets_folder_and_known_keys(tmp_path):
    path = tmp_path / "machine.yaml"
    path.write_text("planner: {}\n")
    with pytest.raises(ConfigError, match="assets_dir"):
        Machine.load(path)
    path.write_text("assets_dir: /data/Assets\n")
    loaded = Machine.load(path)
    assert loaded.assets_dir.name == "Assets" and loaded.day1_check is False
    path.write_text("assets_dir: /a\nday1_check: true\nwallx: {policy_gpu: 1}\n")
    assert Machine.load(path).day1_check is True and Machine.load(path).wallx["policy_gpu"] == 1
    for text, match in (
        ("assets_dir: /a\nplanner: {bridge_config: /x.toml}\n", "bridge_config"),
        ("assets_dir: /a\nmodel_alone: {robodojo_root: /r}\n", "robodojo_root"),
        ("assets_dir: /a\nmodel: {}\n", "model"),
        ("assets_dir: /a\nday1_check: 'yes'\n", "day1_check"),
    ):
        path.write_text(text)
        with pytest.raises(ConfigError, match=match):
            Machine.load(path)


class FakeGit:
    """`git rev-parse HEAD` and `git status --porcelain` for three fake checkouts."""

    def __init__(self, heads, changes=None):
        self.heads, self.changes, self.calls = heads, changes or {}, []

    def __call__(self, cmd, **kwargs):
        assert cmd[:2] == ["git", "-C"] and kwargs["capture_output"]
        self.calls.append(cmd)
        path = cmd[2]
        if cmd[3:] == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, stdout=self.heads[path] + "\n")
        assert cmd[3:] == ["status", "--porcelain"]
        return subprocess.CompletedProcess(cmd, 0, stdout="".join(self.changes.get(path, [])))


@pytest.fixture
def wallx_machine(tmp_path):
    root = tmp_path / "RoboDojo"
    (root / "XPolicyLab").mkdir(parents=True)
    assets = tmp_path / "Assets"
    assets.mkdir()
    (root / "Assets").symlink_to(assets)
    checkpoint = tmp_path / "checkpoint"
    checkpoint.mkdir()
    (checkpoint / "model.safetensors").write_bytes(b"weights")
    settings = {
        "robodojo_root": str(root),
        "policy_env": "wallx",
        "wallx_checkpoint": str(checkpoint),
        "wallx_repo": str(root / "wall-x"),
    }
    cfg = {"upstream": {**PINS, "wallx_checkpoint_sha256": hashlib.sha256(b"weights").hexdigest()}}
    heads = {
        str(root): PINS["robodojo"],
        str(root / "XPolicyLab"): PINS["xpolicylab"],
        str(root / "wall-x"): PINS["wallx_serving"],
    }
    return cfg, Machine(assets_dir=assets, wallx=settings), heads, root


def test_wallx_setup_is_checked_once(wallx_machine):
    cfg, mach, heads, root = wallx_machine
    git = FakeGit(heads, {str(root): ["?? wall-x/\n"]})  # wall-x inside RoboDojo, as documented
    wallx = wallx_setup(cfg, mach, git)
    assert wallx.policy_dir == root / "XPolicyLab/policy/WallX" and wallx.gpu == 0
    assert wallx.environment()["WALLX_REPO"] == str(root / "wall-x")
    calls = len(git.calls)
    assert calls == 6
    assert wallx_setup(cfg, mach, git) == wallx and len(git.calls) == calls


@pytest.mark.parametrize(
    "change, match",
    [
        ("pin", "pinned"),
        ("dirty", "local changes"),
        ("submodule", "local changes"),
        ("assets", "Assets"),
        ("checkpoint", "model.safetensors has SHA-256"),
        ("no_weights", "no model.safetensors"),
        ("missing_key", "wallx needs"),
    ],
)
def test_wallx_setup_refuses_any_difference(wallx_machine, tmp_path, change, match):
    cfg, mach, heads, root = wallx_machine
    changes = {}
    if change == "pin":
        heads[str(root / "wall-x")] = "d" * 40
    elif change == "dirty":
        changes = {str(root / "wall-x"): [" M wall_x/serving.py\n"]}
    elif change == "submodule":
        changes = {str(root): [" M XPolicyLab\n"]}
    elif change == "assets":
        (root / "Assets").unlink()
        (root / "Assets").symlink_to(tmp_path)
    elif change == "checkpoint":
        cfg["upstream"]["wallx_checkpoint_sha256"] = "0" * 64
    elif change == "no_weights":
        (tmp_path / "checkpoint/model.safetensors").unlink()
    elif change == "missing_key":
        mach = Machine(assets_dir=mach.assets_dir, wallx={**mach.wallx, "wallx_repo": ""})
    with pytest.raises(ConfigError, match=match) as error:
        wallx_setup(cfg, mach, FakeGit(heads, changes))
    assert str(tmp_path) not in str(error.value)


def test_environment_check_names_variables_but_never_values(monkeypatch):
    monkeypatch.setenv("WALLX_TRAIN_CONFIG", "/secret/path.yml")
    monkeypatch.setenv("UNI_ROBOT_AGENT_API_KEY", "sk-hidden")
    monkeypatch.setenv("EVAL_ENV_TYPE", "")  # empty means unset to the scripts
    with pytest.raises(ConfigError, match="WALLX_TRAIN_CONFIG") as error:
        check_environment(["WALLX_TRAIN_CONFIG", "EVAL_ENV_TYPE"], ("UNI_ROBOT_AGENT_",))
    message = str(error.value)
    assert "UNI_ROBOT_AGENT_API_KEY" in message and "EVAL_ENV_TYPE" not in message
    assert "secret" not in message and "hidden" not in message
    check_environment(["EVAL_ENV_TYPE"])


def test_allowed_names_are_exceptions_to_the_prefixes(monkeypatch):
    monkeypatch.setenv("STUDYTEST_OAUTH_TOKEN", "plan-token")
    check_environment([], ("STUDYTEST_",), ["STUDYTEST_OAUTH_TOKEN"])
    monkeypatch.setenv("STUDYTEST_USE_BEDROCK", "1")
    with pytest.raises(ConfigError, match=r"\['STUDYTEST_USE_BEDROCK'\] before"):
        check_environment([], ("STUDYTEST_",), ["STUDYTEST_OAUTH_TOKEN"])


@pytest.mark.parametrize(
    "upper, lower, expected",
    [
        (None, None, "127.0.0.1,localhost"),
        ("example.org", None, "example.org,127.0.0.1,localhost"),
        (None, "localhost,example.org", "localhost,example.org,127.0.0.1"),
    ],
)
def test_children_keep_local_addresses_off_proxies(monkeypatch, upper, lower, expected):
    for name, value in (("NO_PROXY", upper), ("no_proxy", lower)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    env = child_environment(EXTRA="1")
    assert env["NO_PROXY"] == env["no_proxy"] == expected and env["EXTRA"] == "1"


def test_scrub_replaces_machine_folders_with_labels(tmp_path):
    root = tmp_path / "RoboDojo"
    link = tmp_path / "link"
    root.mkdir()
    link.symlink_to(root)
    places = {"robodojo_root": link, "run_dir": root / "runs/one", "unset": None}
    text = f"{root}/x and {link}/y and {root}/runs/one/z and {Path.home()}/.cache"
    assert (
        scrub(text, places)
        == "<robodojo_root>/x and <robodojo_root>/y and <run_dir>/z and ~/.cache"
    )
    assert scrub("see /", {"bad": Path("/")}) == "see /"  # the bare root folder stays


def test_machine_places_name_each_configured_folder(tmp_path):
    mach = Machine(
        assets_dir=tmp_path / "Assets",
        wallx={"robodojo_root": "/data/RoboDojo", "wallx_repo": "/data/wall-x"},
        planner={"harness": "/opt/ura/.venv/bin/uni-robot-agent",
                 "options": ["--cache-dir", "/data/cache", "--native-root=/data/native"]},
    )  # fmt: skip
    places = machine_places(mach, tmp_path / "run")
    assert places["harness_runtime"] == Path("/opt/ura/.venv")
    assert places["cache-dir"] == "/data/cache" and places["native-root"] == "/data/native"
    assert places["robodojo_root"] == "/data/RoboDojo" and places["run_dir"] == tmp_path / "run"


class Group:
    """A fake process group: `alive` members until a signal it obeys arrives."""

    def __init__(self, leader_exits=True, obeys=(signal.SIGTERM, signal.SIGKILL)):
        self.pid, self.returncode, self.alive = 99_999_999, None, True
        self.leader_exits, self.obeys, self.signals = leader_exits, obeys, []

    def killpg(self, group, sig):
        assert group == self.pid
        if not self.alive:
            raise ProcessLookupError
        if sig:
            self.signals.append(sig)
        if sig in self.obeys:
            self.alive = False
            self.returncode = -sig

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def stop(group, monkeypatch, grace=10):
    monkeypatch.setattr(machine, "killpg", group.killpg)
    clock = iter(range(0, 1000))
    stop_group(group, grace, clock=lambda: next(clock), sleep=lambda s: None)


def test_stop_group_terminates_then_kills_what_is_left(monkeypatch):
    polite = Group()
    stop(polite, monkeypatch)
    assert polite.signals == [signal.SIGTERM]
    stubborn = Group(obeys=(signal.SIGKILL,))
    stop(stubborn, monkeypatch)
    assert stubborn.signals == [signal.SIGTERM, signal.SIGKILL]


def test_stop_group_still_signals_children_after_the_leader_exited(monkeypatch):
    group = Group()
    group.returncode = 0  # leader done, a child still runs in its group
    stop(group, monkeypatch)
    assert group.signals == [signal.SIGTERM] and not group.alive


def test_wallx_setup_stops_when_conda_is_not_on_path(wallx_machine, monkeypatch):
    """The first GPU run of the day-1 checks (2026-12-16): the server script needs conda (D55)."""
    cfg, mach, heads, root = wallx_machine
    monkeypatch.setattr(machine, "find_conda", lambda: None)
    git = FakeGit(heads, {str(root): ["?? wall-x/\n"]})
    with pytest.raises(ConfigError, match="conda is not on PATH"):
        wallx_setup(cfg, mach, git)
    assert git.calls == []  # before any git call or checkpoint hash


def test_find_conda_reads_path(tmp_path, monkeypatch, real_find_conda):
    conda = tmp_path / "bin/conda"
    conda.parent.mkdir()
    conda.write_text("#!/bin/sh\n")
    conda.chmod(0o755)
    monkeypatch.setenv("PATH", str(conda.parent))
    assert real_find_conda() == str(conda)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert real_find_conda() is None


@pytest.mark.parametrize("value, ok", [("YES", True), ("yes", True), ("", False), ("no", False)])
def test_kit_licence_must_be_accepted_in_the_shell(monkeypatch, value, ok):
    monkeypatch.setenv("OMNI_KIT_ACCEPT_EULA", value)
    if ok:
        machine.require_kit_eula()
    else:
        with pytest.raises(ConfigError, match="OMNI_KIT_ACCEPT_EULA is not YES"):
            machine.require_kit_eula()
