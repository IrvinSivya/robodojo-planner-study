"""RoboDojo end-effector actor (WALL-OSS) and plan-login changes; no simulator needed.

The keyframe-memory tests load XPolicyLab's own client state class and need
XPOLICYLAB_ROOT pointing at XPolicyLab e17e8b0; they are skipped otherwise.
"""

import os
import tempfile
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from uni_robot_agent.integrations.robodojo.action_binding import (
    X5EEBinding,
    create_binding,
    encode_native_ee_state,
)
from uni_robot_agent.integrations.robodojo.actor_profiles import (
    validate_x5_ee_profile,
    x5_ee_profile,
    x5_joint_profile,
)
from uni_robot_agent.integrations.robodojo.environment.kinematics import grasp_pose, native_pose
from uni_robot_agent.services.actor.contracts import ActorInfo, HistoryFrame, NumericChunk
from uni_robot_agent.services.actor.images import encode_image
from uni_robot_agent.services.environment.contracts import (
    ArmControlCapabilities,
    ArmDescription,
    CameraDescription,
    EnvironmentDescription,
    PoseCommand,
)
from uni_robot_agent.tools.hybrid.adapters.arm_gripper import correction_descriptions
from uni_robot_agent.tools.hybrid.observations import HistoryImage, ObservationInputs

XPOLICYLAB_ROOT = os.environ.get("XPOLICYLAB_ROOT")
NATIVE = {
    "left": [0.25, 0.20, 0.95, 0.70710678, 0.0, 0.70710678, 0.0],
    "right": [0.25, -0.20, 0.95, 0.70710678, 0.0, 0.70710678, 0.0],
}


def description(history_frames=17):
    arms = [
        ArmDescription(
            name=name,
            control_frame="x5_grasp_site",
            grasp_site_description="site",
            rotation_radius_m=0.1,
            joint_names=[f"joint{i}" for i in range(1, 7)],
            control=ArmControlCapabilities(
                commands=["joints", "pose"], pose_solver="dls", joint_preview=True
            ),
        )
        for name in ("left", "right")
    ]
    metadata = {}
    if history_frames:
        metadata["camera_history"] = {"head": {"max_frames": history_frames, "period_ticks": 1}}
    environment = EnvironmentDescription(
        arms=arms,
        cameras=[CameraDescription(name=n) for n in ("head", "left_wrist", "right_wrist")],
        control_frequency_hz=25,
        max_episode_steps=1000,
        action_binding="robodojo_pi05",
        metadata=metadata,
    )
    return SimpleNamespace(integration="robodojo", environment=environment)


def actor_info(profile=None):
    return ActorInfo(
        model="wall-oss-1.0-lite-robodojo",
        runtime="xpolicylab_ws",
        model_id="m" * 8,
        checkpoint_sha256="0" * 64,
        model_config_name="WallX",
        profile=profile or x5_ee_profile(),
    )


def state(step=0, gripper=0.8):
    arms = {}
    for arm, native in NATIVE.items():
        site = grasp_pose(np.asarray(native))
        arms[arm] = {
            "control_pose": {"position": site["position"], "quaternion": site["quaternion_wxyz"]},
            "joints": [0.0] * 6,
            "gripper": gripper,
            "gripper_command": gripper,
            "metadata": {"gripper_applied_command": gripper},
        }
    return {"arms": arms, "state_version": step, "native_steps": step}


def binding():
    return create_binding("robodojo_x5_ee", None, description(), actor_info())


def test_profile_shape_and_validation():
    profile = x5_ee_profile()
    assert profile.name == "robodojo_x5_ee" and len(profile.action_fields) == 16
    assert profile.action_horizon == 32 and profile.history["head"].max_frames == 17
    validate_x5_ee_profile(profile)
    with pytest.raises(ValueError):
        validate_x5_ee_profile(x5_joint_profile(["head"], 32))


def test_native_and_grasp_site_frames_round_trip():
    native = np.asarray(NATIVE["left"])
    site = grasp_pose(native)
    back = native_pose(site["position"], site["quaternion_wxyz"])
    np.testing.assert_allclose(back[:3], native[:3], atol=1e-9)
    unit = native[3:] / np.linalg.norm(native[3:])
    assert abs(abs(np.dot(back[3:], unit)) - 1) < 1e-9


def test_observation_state_is_native_ee_pose_and_applied_gripper():
    values = encode_native_ee_state(state(gripper=0.3))
    np.testing.assert_allclose(values[:3], NATIVE["left"][:3], atol=1e-9)
    assert values[7] == 0.3 and values[15] == 0.3
    assert len(values) == 16


def test_binding_requires_head_history():
    with pytest.raises(ValueError, match="head-history"):
        X5EEBinding(None, description(history_frames=0), actor_info())


def test_binding_runs_at_most_one_replan_window():
    b = binding()
    assert b.capabilities.default_actions == 16 and b.capabilities.max_actions == 16


def test_decode_converts_native_targets_and_uses_native_solver():
    b = binding()
    target = np.asarray(NATIVE["left"]) + [0.01, 0, 0, 0, 0, 0, 0]
    row = [
        *target,
        1.02,
        *NATIVE["right"],
        0.0,
    ]  # gripper slightly above 1 is clipped like RoboDojo
    chunk = NumericChunk(actions=[row] * 32)
    scope = {"active_groups": ["left", "right"], "openings": {}, "opening_requests": {}}
    manifest = {"state": state()}
    proposal = b.decode_prediction(chunk, manifest, {}, scope)
    assert proposal.metadata["native_ee_actions"][0][0] == pytest.approx(target[0])
    command = b.compile_row(
        proposal.rows[0], SimpleNamespace(model_dump=lambda mode: manifest["state"])
    )
    assert isinstance(command, PoseCommand) and command.solver == "native"
    left = command.arms["left"]
    expected = grasp_pose(target)
    np.testing.assert_allclose(left.pose.position, expected["position"], atol=1e-9)
    assert left.gripper == 1.0


def test_one_active_arm_keeps_the_other_at_its_measured_pose():
    # Found in the 2026-12-16 smoke: actor_act with active_groups ["left"] failed with
    # KeyError 'position' before any step, because the idle arm got a joint target.
    b = binding()
    assert all(control.commands == ["pose"] for control in b.controls.values())
    # What the planner is told about the actor still follows the environment's controls.
    declared = {name: arm.control for name, arm in b.arms.items()}
    assert b.capabilities.corrections == correction_descriptions(declared, edit=True)
    target = np.asarray(NATIVE["left"]) + [0.01, 0, 0, 0, 0, 0, 0]
    shifted_right = np.asarray(NATIVE["right"]) + [0.05, 0, 0, 0, 0, 0, 0]
    chunk = NumericChunk(actions=[[*target, 1.0, *shifted_right, 0.0]] * 32)
    scope = {"active_groups": ["left"], "openings": {}, "opening_requests": {}}
    manifest = {"state": state()}
    proposal = b.decode_prediction(chunk, manifest, {}, scope)
    command = b.compile_row(
        proposal.rows[0], SimpleNamespace(model_dump=lambda mode: manifest["state"])
    )
    assert isinstance(command, PoseCommand) and command.solver == "native"
    measured = manifest["state"]["arms"]["right"]
    np.testing.assert_allclose(
        command.arms["right"].pose.position, measured["control_pose"]["position"], atol=1e-9
    )
    assert command.arms["right"].gripper == measured["gripper_command"]


def test_encode_observation_carries_head_history(tmp_path):
    b = binding()
    paths, history = {}, []
    for name in ("head", "left_wrist", "right_wrist"):
        paths[name] = str(tmp_path / f"{name}.png")
        Image.fromarray(np.zeros((8, 8, 3), np.uint8)).save(paths[name])
    for step in range(3):
        path = tmp_path / f"h{step}.png"
        Image.fromarray(np.full((8, 8, 3), step, np.uint8)).save(path)
        history.append(HistoryImage(f"e:head:{step}", 1.0 + step, step / 25, step, str(path)))
    inputs = ObservationInputs(
        manifest={"state": state(2)}, images=paths, history={"head": history}
    )
    observation = b.encode_observation(inputs, "pick up the pen")
    assert [f.state_version for f in observation.history["head"]] == [0, 1, 2]
    assert len(observation.state) == 16


# --- keyframe memory -------------------------------------------------------


class FakeWallX:
    """Enforces the request rules of wall-x wall_x/serving/robodojo/memory_protocol.py."""

    MAX_ADVANCE, REPLAN = 48, 16

    def __init__(self):
        self.requests, self.resets = [], 0

    def call(self, func_name, obs=None):
        if func_name == "reset":
            self.resets += 1
            return {"version": 1, "prev_sim_frame": None, "mem_frame_ids": [], "rng_state": None}
        assert func_name == "infer"
        now, raw = obs["sim_frame"], obs["kfmem_client_state_v1"]
        previous = raw["prev_sim_frame"]
        history = [f["sim_frame"] for f in obs["kfmem_history"]]
        if previous is None:
            assert now <= self.MAX_ADVANCE and history == list(range(1, now + 1))
        else:
            assert 0 < now - previous <= self.REPLAN, "advance beyond one replan window"
            assert history == list(range(previous + 1, now + 1))
        ring = [f["sim_frame"] for f in raw["ring"]]
        assert ring == list(range(max(0, now - 60), now + 1))
        assert obs["task_id"] == "fill_pen_holder"
        self.requests.append(now)
        return {
            "actions": [{}] * 32,
            "kfmem_state": {
                "version": 1,
                "prev_sim_frame": now,
                "mem_frame_ids": [0] if now > 0 else [],
                "mem_boxes": {},
                "last_sel_frame": 0,
                "consec_skip": 0,
                "dump_count": 0,
                "rng_state": None,
            },
        }


def history_observation(steps):
    image = encode_image(np.zeros((4, 4, 3), np.uint8))
    frames = [
        HistoryFrame(
            frame_id=f"e:head:{s}",
            captured_at=1.0 + s,
            simulation_time_s=s / 25,
            state_version=s,
            image=image,
        )
        for s in steps
    ]
    return SimpleNamespace(history={"head": frames})


@pytest.fixture
def memory():
    if not XPOLICYLAB_ROOT:
        pytest.skip("set XPOLICYLAB_ROOT to XPolicyLab e17e8b0")
    from uni_robot_agent.services.actor.backends.xpolicylab.kfmem import (
        MemorySession,
        load_state_type,
    )

    server = FakeWallX()
    session = MemorySession(
        server,
        load_state_type(Path(XPOLICYLAB_ROOT)),
        task_id="fill_pen_holder",
        camera="head",
        replan_steps=16,
        context_key="ura-test",
    )
    return server, session


def ask(session, steps):
    request = session.prepare(history_observation(steps), {"instruction": "x"})
    session.accept(session.client.call("infer", request))
    return request["sim_frame"]


def test_memory_kept_across_uninterrupted_chunks(memory):
    server, session = memory
    assert ask(session, [0]) == 0
    assert ask(session, range(0, 17)) == 16
    assert ask(session, range(16, 33)) == 32
    assert server.resets == 1 and session.restarts == 1


def test_memory_restarts_after_planner_moves_the_arm(memory):
    server, session = memory
    ask(session, [100])
    ask(session, range(100, 117))
    # The planner moved the arm for 40 steps; only the last 17 frames are available.
    assert ask(session, range(140, 157)) == 0
    assert server.resets == 2 and server.requests == [0, 16, 0]


def test_memory_restarts_when_no_step_ran(memory):
    server, session = memory
    ask(session, [5])
    assert ask(session, [5]) == 0
    assert server.resets == 2


def test_memory_logs_every_start_with_its_reason(memory, capsys):
    # Decision D15: memory restarts per arm C episode are counted from these lines.
    _, session = memory
    ask(session, [100])
    ask(session, range(100, 117))
    ask(session, range(140, 157))
    ask(session, [156])
    lines = [x for x in capsys.readouterr().err.splitlines() if "keyframe memory start" in x]
    assert len(lines) == session.restarts == 3
    assert lines[0].endswith("at step 100: first request")
    assert lines[1].endswith("at step 156: 40 steps since the last request (limit 16)")
    assert lines[2].endswith("at step 156: no step since the last request")


def test_memory_requires_state_in_reply(memory):
    _, session = memory
    session.prepare(history_observation([0]), {"instruction": "x"})
    with pytest.raises(ValueError):
        session.accept({"actions": []})


def test_memory_config_requires_task_id():
    from uni_robot_agent.services.actor.backends.xpolicylab.config import (
        XPOLICYLAB_REVISION,
        XPolicyLabConfig,
    )

    base = dict(
        upstream_url="ws://127.0.0.1:1",
        xpolicylab_root="/x",
        upstream_revision=XPOLICYLAB_REVISION,
        model="w",
        model_config_name="c",
        checkpoint_sha256="0" * 64,
        profile=x5_ee_profile(),
        camera_mapping={
            "cam_head": "head",
            "cam_left_wrist": "left_wrist",
            "cam_right_wrist": "right_wrist",
        },
        observation_mapping={"a": [f.name for f in x5_ee_profile().observation_fields]},
        action_mapping={"a": [f.name for f in x5_ee_profile().action_fields]},
        language_conditioned=True,
        fresh_observation_predictions=True,
        exclusive_upstream=True,
        keyframe_memory=True,
    )
    with pytest.raises(ValueError, match="memory_task_id"):
        XPolicyLabConfig.model_validate(base)
    assert (
        XPolicyLabConfig.model_validate({**base, "memory_task_id": "make_kong"}).memory_camera_slot
        == "cam_head"
    )


# --- environment head history ----------------------------------------------


def test_adapter_records_one_head_frame_per_step():
    from uni_robot_agent.integrations.robodojo.environment.adapter import Adapter

    adapter = object.__new__(Adapter)
    adapter.head_history, adapter.episode_id, adapter.slot = deque(maxlen=3), "e", 0
    adapter.env = SimpleNamespace(take_action_cnt=[0])
    for step in range(5):
        adapter.env.take_action_cnt[0] = step
        adapter._record_head(
            {"vision": {"cam_head": {"color": np.full((4, 4, 3), step, np.uint8)}}}
        )
    adapter._record_head({"vision": {"cam_head": {"color": np.full((4, 4, 3), 9, np.uint8)}}})
    assert [f.state_version for f in adapter.head_history] == [2, 3, 4]
    assert (
        adapter.head_history[-1].frame.rgb[0, 0, 0] == 9
    )  # same tick re-observed keeps the latest render


def test_adapter_finish_creates_the_video_folder(tmp_path):

    saved = []

    def save_video(slot, path, tag):
        assert Path(path).parent.is_dir()
        saved.append((slot, path, tag))

    adapter = finishing_adapter(tmp_path, save_video)
    outcome = adapter.finish("stopped")
    assert saved == [(0, str(tmp_path / "videos" / "episode.mp4"), "stopped")]
    assert outcome["native_unstable"] is False
    assert outcome["video_error"] is None


def finishing_adapter(tmp_path, save_video):
    from uni_robot_agent.integrations.robodojo.environment.adapter import Adapter

    adapter = object.__new__(Adapter)
    adapter.output, adapter.slot, adapter.sealed, adapter.started = tmp_path, 0, False, False
    adapter.stop_reason, adapter.finish_request = None, None
    adapter.layout_id, adapter.video_error = 13, None
    adapter.env = SimpleNamespace(
        save_video=save_video,
        success=[False],
        end_flag=[False],
        take_action_cnt=[0],
        step_lim=10,
        unstable_envs=set(),
    )
    return adapter


def test_adapter_finish_keeps_the_outcome_when_the_video_fails(tmp_path):
    def save_video(slot, path, tag):
        raise OSError("disk full")

    outcome = finishing_adapter(tmp_path, save_video).finish("stopped")
    assert outcome["video_error"] == "OSError: disk full"
    assert outcome["complete"] is False and outcome["layout_id"] == 13


def test_adapter_resets_with_the_layout_id_as_seed(tmp_path):
    """Arm A seeds each episode with its layout id; the planner arms must do the same."""
    from uni_robot_agent.integrations.robodojo.environment.adapter import Adapter

    layout = tmp_path / "make_kong_13.json"
    layout.write_text("{}")
    resets = []

    class Stop(Exception):
        pass

    def reset(seed):
        resets.append((seed, dict(env.seed_manager.seed_info)))
        raise Stop  # the rest of start() needs the simulator

    env = SimpleNamespace(
        seed_manager=SimpleNamespace(task_name="make_kong", seed_info={}), reset=reset
    )
    adapter = object.__new__(Adapter)
    adapter.started, adapter.env, adapter.layout, adapter.layout_id = False, env, layout, None
    with pytest.raises(Stop):
        adapter.start()
    assert resets == [([13], {13: {"scene_layout": str(layout)}})]
    assert adapter.layout_id == 13

    for name in ("make_kong.json", "swap_blocks_13.json", "make_kong_13.json.bak"):
        adapter = object.__new__(Adapter)
        adapter.started, adapter.env, adapter.layout = False, env, tmp_path / name
        with pytest.raises(ValueError, match="<task>_<id>.json"):
            adapter.start()


def test_adapter_outcome_flags_native_unstable_without_changing_score():
    from uni_robot_agent.integrations.robodojo.environment.adapter import Adapter

    adapter = object.__new__(Adapter)
    adapter.slot = 0
    adapter.stop_reason, adapter.finish_request = None, None
    adapter.layout_id, adapter.video_error = 4, None
    adapter.env = SimpleNamespace(
        success=[False],
        end_flag=[True],
        take_action_cnt=[3],
        step_lim=10,
        unstable_envs={0},
        get_score=lambda: None,
        reward_manager=SimpleNamespace(get_score=lambda: [40.0]),
    )
    outcome = adapter.outcome()
    assert outcome["native_unstable"] is True
    assert outcome["native_physx_broken"] is False
    assert outcome["native_score"] == 0.4
    adapter.env.unstable_envs = set()
    assert adapter.outcome()["native_unstable"] is False
    assert adapter.outcome()["native_score"] == 0.4

    broken, fatal = set(), [False]
    adapter.env.physx_monitor_enabled = True
    adapter.env._physx_get_monitor = lambda: SimpleNamespace(
        get_broken_envs=lambda: set(broken), is_fatal=lambda: fatal[0]
    )
    assert adapter.outcome()["native_physx_broken"] is False
    broken.add(0)
    assert adapter.outcome()["native_physx_broken"] is True
    broken.clear()
    fatal[0] = True
    assert adapter.outcome()["native_physx_broken"] is True
    assert adapter.outcome()["native_score"] == 0.4


# --- Claude plan login ------------------------------------------------------


def run_claude_agent(monkeypatch, api_key):
    import claude_agent_sdk as sdk
    from uni_robot_agent.agents.claude_code.agent import ClaudeCodeAgent

    captured = {}

    def fake_query(*, prompt, options):
        captured["env"] = dict(options.env)

        async def nothing():
            return
            yield

        return nothing()

    monkeypatch.setattr(sdk, "query", fake_query)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "plan-token")
    agent = ClaudeCodeAgent(model="claude-sonnet-5-5", api_key=api_key)
    with tempfile.TemporaryDirectory() as folder:
        agent.run(
            prompt=SimpleNamespace(system="s", user="u", images=[]),
            task="u",
            toolkit=None,
            executor=SimpleNamespace(get_tool_schemas=lambda: []),
            session_dir=Path(folder),
            model_endpoint="http://127.0.0.1:9/v1",
        )
    return {**os.environ, **captured["env"]}


def test_physx_monitor_follows_robodojo_rule(tmp_path):
    # Decision D37: the PhysX monitor is on for the same tasks as in arm A's evaluator.
    from uni_robot_agent.integrations.robodojo.environment.native_compat import (
        physx_monitor_needed,
    )

    config = tmp_path / "task/RoboDojo/config"
    config.mkdir(parents=True)
    (config / "fill_egg_holder.yml").write_text("Articulation:\n  egg_holder: {}\n")
    (config / "make_kong.yml").write_text("Articulation: {}\nRigidObject:\n  tile: {}\n")
    assert physx_monitor_needed("fill_egg_holder", root=tmp_path)
    assert not physx_monitor_needed("make_kong", root=tmp_path)
    assert physx_monitor_needed("not_a_task", root=tmp_path)


def test_claude_plan_token_reaches_claude_code(monkeypatch):
    assert run_claude_agent(monkeypatch, None)["CLAUDE_CODE_OAUTH_TOKEN"] == "plan-token"


def test_claude_api_key_still_wins(monkeypatch):
    env = run_claude_agent(monkeypatch, "sk-test")
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "" and env["ANTHROPIC_AUTH_TOKEN"] == "sk-test"


# --- frozen skill library (amendment A5) -------------------------------------


def test_installed_skills_match_the_frozen_manifest():
    import hashlib

    import uni_robot_agent
    import yaml

    manifest = yaml.safe_load(
        (Path(__file__).parents[2] / "configs/skills_manifest.yaml").read_text()
    )
    root = Path(uni_robot_agent.__file__).parent / "resources/skills"
    found = {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for d in ("general", "robodojo")
        for p in (root / d).rglob("*")
        if p.is_file()
    }
    assert found == manifest["files"]


@pytest.mark.parametrize(
    "reason", ["agent_stopped_early", "session_finished", "cancelled", "agent_error"]
)
def test_every_episode_end_runs_the_final_check(tmp_path, reason):
    """RoboDojo's evaluator runs the final check whenever a policy returns; so must the fork."""
    checks = []

    def get_reward(final_check):
        checks.append(final_check)
        return [1.0]

    adapter = finishing_adapter(tmp_path, lambda *a: None)
    adapter.started = True
    adapter.env.reward_manager = SimpleNamespace(get_reward=get_reward, get_score=lambda: [0.0])
    outcome = adapter.finish(reason)
    assert checks == [True]
    assert outcome["task_success"] is True and outcome["complete"] is True

    unstable = finishing_adapter(tmp_path, lambda *a: None)
    unstable.started, unstable.env.unstable_envs = True, {0}
    unstable.env.reward_manager = SimpleNamespace(get_reward=get_reward, get_score=lambda: [0.0])
    assert unstable.finish(reason)["task_success"] is None

    broken = finishing_adapter(tmp_path, lambda *a: None)
    broken.started, broken.env.physx_monitor_enabled = True, True
    broken.env._physx_get_monitor = lambda: SimpleNamespace(
        get_broken_envs=lambda: {0}, is_fatal=lambda: False
    )
    broken.env.reward_manager = SimpleNamespace(get_reward=get_reward, get_score=lambda: [0.0])
    outcome = broken.finish(reason)
    assert outcome["task_success"] is None and outcome["native_physx_broken"] is True
    assert checks == [True]


def test_local_episode_deadline_fires_before_the_supervisor(tmp_path, monkeypatch):
    """The session's own deadline ends the episode; the supervisor waits FINISH_GRACE_S more."""
    import json
    import subprocess
    import time

    from uni_robot_agent.services.deployment import manager

    sent = {}

    class Service:
        url, info, record = "http://env", {}, {"runtime": "fake"}
        process = SimpleNamespace(process=SimpleNamespace(poll=lambda: None))

        def __init__(self, *args):
            pass

        def start(self):
            pass

        def close(self):
            pass

    class Child:
        def __init__(self, *args, **kwargs):
            def wait(timeout):
                time.sleep(timeout)
                raise subprocess.TimeoutExpired("child", timeout)

            self.process = SimpleNamespace(wait=wait)

        def start(self, input_data):
            sent.update(json.loads(input_data))

        def close(self, sig):
            pass

    monkeypatch.setattr(manager, "Deployment", Service)
    monkeypatch.setattr(manager, "OwnedProcess", Child)
    monkeypatch.setattr(manager, "adapter_for", lambda args: None)
    monkeypatch.setattr(manager, "FINISH_GRACE_S", 0.5)
    args = SimpleNamespace(
        output_dir=str(tmp_path),
        integration="robodojo",
        episode_timeout_s=0.2,
        shutdown_timeout_s=1,
        monitor=False,
    )
    started = time.time()
    assert manager.run_local(args) == 124
    elapsed = time.time() - started
    assert abs(sent["_episode_deadline"] - (started + 0.2)) < 0.1
    assert elapsed >= 0.7
    status = json.loads(next(tmp_path.glob("*/supervisor.json")).read_text())
    assert status["state"] == "episode_timeout"


def test_the_harness_accepts_every_study_command():
    """The study's planner commands, with every machine option, parse with the fork's own CLI."""
    import argparse
    import importlib.util
    import sys

    import yaml
    from uni_robot_agent import cli

    root = Path(__file__).parents[2]
    spec = importlib.util.spec_from_file_location("study_ura", root / "src/planner_study/ura.py")
    ura = importlib.util.module_from_spec(spec)
    sys.modules["study_ura"] = ura
    spec.loader.exec_module(ura)
    cfg = yaml.safe_load((root / "configs/study.yaml").read_text())
    for planner in cfg["planners"].values():
        planner["model"] = "model-id"
    extra = []
    for flag in ura.MACHINE_FLAGS:
        extra += [f"--{flag}", "1" if flag.endswith(("-s", "-gpu", "-port")) else "INFO"]
    parser = cli.build_parser(cli.load_integration("robodojo").get_integration_spec())
    for condition in cfg["conditions"]:
        if condition["arm"] == "model_alone":
            continue
        args = ura.planner_command(
            cfg,
            condition["id"],
            "make_kong",
            Path("make_kong_13.json"),
            "0" * 64,
            Path("out"),
            extra,
        )
        parsed = parser.parse_args(args)
        assert isinstance(parsed, argparse.Namespace) and parsed.deploy == "local"
        assert parsed.include_extra_task_requirements is False and parsed.max_turns == 0


def test_the_session_gives_the_agent_the_time_left_before_the_deadline(monkeypatch):
    """The deadline the supervisor sends (fork commit 8) becomes the agent's own time budget."""
    import time

    from uni_robot_agent import session as session_module

    budgets = []

    class Stop(Exception):
        pass

    def create_agent(backend, *, model, timeout_s, **options):
        budgets.append(timeout_s)
        raise Stop  # the rest of start() needs a running environment

    monkeypatch.setattr(session_module, "create_agent", create_agent)
    monkeypatch.setattr(
        session_module,
        "get_agent_backend",
        lambda name: SimpleNamespace(config_options=lambda args: {}),
    )
    args = SimpleNamespace(
        agent_backend="claude_code",
        model="m",
        episode_timeout_s=10800,
        _episode_deadline=time.time() + 100,
    )
    with pytest.raises(Stop):
        session_module.Session._from_resolved(args).start()
    assert 99 < budgets[0] <= 100
