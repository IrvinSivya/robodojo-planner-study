import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from planner_study.recorder import filters
from planner_study.recorder.convert import actions_for, convert
from planner_study.recorder.raw import RawEpisode, RawEpisodeWriter, step_from_robodojo_obs
from planner_study.recorder.schema import (
    CAMERAS,
    IMAGE_HEIGHT,
    IMAGE_WIDTH,
    EpisodeMeta,
    Step,
    features,
)

FIXTURES = Path(__file__).parent / "fixtures"
OFFICIAL_INFO = json.loads((FIXTURES / "official_ee_v30_info.json").read_text())
OFFICIAL_EP_COLUMNS = json.loads((FIXTURES / "official_ee_v30_episode_columns.json").read_text())
IDENTITY_QUAT = [1.0, 0.0, 0.0, 0.0]


def pose_vec(t: float) -> np.ndarray:
    left = [0.1 * t, 0.0, 0.2, *IDENTITY_QUAT, 0.5]
    right = [0.3, 0.1 * t, 0.2, *IDENTITY_QUAT, 0.5]
    return np.array(left + right, dtype=np.float32)


def fake_step(t: float, sub: str = "") -> Step:
    img = np.full((IMAGE_HEIGHT, IMAGE_WIDTH, 3), int(t) % 256, dtype=np.uint8)
    return Step(
        state=pose_vec(t),
        action=pose_vec(t + 1),
        images={c: img for c in CAMERAS},
        sub_instruction=sub,
    )


def write_episode(folder: Path, n: int, success: bool, instruction: str = "Do it.") -> Path:
    w = RawEpisodeWriter(folder)
    for t in range(n):
        w.add(fake_step(t, sub=f"step {t}"))
    w.close(
        EpisodeMeta(
            task="make_toast",
            instruction=instruction,
            layout_id=3,
            condition="C-P1",
            success=success,
            score=1.0 if success else 0.2,
        )
    )
    return folder


def test_features_match_official_info():
    assert features() == OFFICIAL_INFO["features"]


def test_step_validation():
    s = fake_step(0)
    s.validate()
    s.state = np.zeros(14, dtype=np.float32)
    with pytest.raises(ValueError):
        s.validate()


def test_step_from_robodojo_obs_order():
    img = np.zeros((IMAGE_HEIGHT, IMAGE_WIDTH, 3), dtype=np.uint8)
    obs = {
        "state": {
            "left_ee_pose": [1, 2, 3, 1, 0, 0, 0],
            "left_ee_joint_state": [0.4],
            "right_ee_pose": [4, 5, 6, 0, 1, 0, 0],
            "right_ee_joint_state": [0.9],
        },
        "vision": {c: {"color": img} for c in ("cam_head", "cam_left_wrist", "cam_right_wrist")},
    }
    step = step_from_robodojo_obs(obs, obs["state"], "pick")
    step.validate()
    np.testing.assert_allclose(step.state[:8], [1, 2, 3, 1, 0, 0, 0, 0.4])
    np.testing.assert_allclose(step.state[8:], [4, 5, 6, 0, 1, 0, 0, 0.9])
    assert set(step.images) == set(CAMERAS)


def test_raw_roundtrip(tmp_path):
    folder = write_episode(tmp_path / "ep", 4, success=True)
    ep = RawEpisode(folder)
    assert len(ep) == 4
    np.testing.assert_allclose(ep.state[2], pose_vec(2))
    assert ep.frames("cam_high")[3, 0, 0, 0] == 3
    assert ep.sub_instructions[1] == "step 1"
    with pytest.raises(FileExistsError):
        RawEpisodeWriter(folder)


def test_idle_filter_cuts_long_runs():
    moving = [pose_vec(t) for t in range(3)]
    still = [pose_vec(2)] * 15
    actions = np.array(moving + still + [pose_vec(5)])
    keep = filters.keep_mask(actions)
    # frames 0-2 move; frames 3-17 are idle (15 > 10) so only frame 3 is kept; frame 18 moves
    assert keep[:4].all()
    assert not keep[4:18].any()
    assert keep[18]


def test_idle_filter_keeps_short_runs_and_gripper_changes():
    still = np.array([pose_vec(0)] * 8)
    assert filters.keep_mask(still).all()
    grip = np.array([pose_vec(0)] * 15)
    grip[:, 7] = np.linspace(0, 1, 15)
    assert filters.keep_mask(grip).all()


def test_next_state_actions(tmp_path):
    ep = RawEpisode(write_episode(tmp_path / "ep", 3, success=True))
    a = actions_for(ep, "next_state")
    np.testing.assert_allclose(a[0], ep.state[1])
    np.testing.assert_allclose(a[-1], ep.state[-1])
    np.testing.assert_allclose(actions_for(ep, "commanded"), ep.action)


def test_convert_matches_official_layout(tmp_path):
    raws = [
        write_episode(tmp_path / "raw0", 5, success=True, instruction="Do it."),
        write_episode(tmp_path / "raw1", 4, success=False),
        write_episode(tmp_path / "raw2", 6, success=True, instruction="New task."),
    ]
    encoded = {}

    def fake_encoder(frames, path, fps):
        encoded[path.parent.parent.name] = sum(1 for _ in frames)
        path.write_bytes(b"")

    out = tmp_path / "ds"
    info = convert(
        raws, out, encode_video=fake_encoder, drop_idle=False, tasks=["Official.", "Do it."]
    )

    assert info["total_episodes"] == 2 and info["total_frames"] == 11
    assert info["features"] == OFFICIAL_INFO["features"]
    for k in ("codebase_version", "robot_type", "fps", "data_path", "video_path", "chunks_size"):
        assert info[k] == OFFICIAL_INFO[k]
    assert encoded == {f"observation.images.{c}": 11 for c in CAMERAS}

    data = pq.read_table(out / "data/chunk-000/file-000.parquet")
    assert data.schema.field("observation.state").type == pa.list_(pa.float32(), 16)
    assert data.schema.names == [
        "observation.state",
        "action",
        "timestamp",
        "frame_index",
        "episode_index",
        "index",
        "task_index",
    ]
    assert data.column("index").to_pylist() == list(range(11))
    assert data.column("task_index").to_pylist() == [1] * 5 + [2] * 6
    assert data.column("timestamp").to_pylist()[1] == pytest.approx(0.04)

    eps = pq.read_table(out / "meta/episodes/chunk-000/file-000.parquet")
    assert [c for c in eps.schema.names if not c.startswith("__")] == OFFICIAL_EP_COLUMNS
    assert eps.column("dataset_to_index").to_pylist() == [5, 11]
    assert eps.column("videos/observation.images.cam_high/from_timestamp").to_pylist() == [
        0.0,
        pytest.approx(0.2),
    ]

    import pandas as pd

    tasks = pd.read_parquet(out / "meta/tasks.parquet")
    assert list(tasks.index) == ["Official.", "Do it.", "New task."]
    assert list(tasks["task_index"]) == [0, 1, 2]

    stats = json.loads((out / "meta/stats.json").read_text())
    assert set(stats) == set(OFFICIAL_INFO["features"])
    assert stats["observation.state"]["count"] == [11]
    assert np.shape(stats["observation.images.cam_high"]["mean"]) == (3, 1, 1)

    study = [json.loads(x) for x in (out / "meta/study_episodes.jsonl").open()]
    assert [s["layout_id"] for s in study] == [3, 3]
    assert study[0]["sub_instructions"][0] == "step 0"

    with pytest.raises(FileExistsError):
        convert(raws, out, encode_video=fake_encoder)


def test_convert_judges_idle_on_the_commanded_action(tmp_path):
    """A gripper that is told to move but does not is not idle (analysis plan section 9)."""
    w = RawEpisodeWriter(tmp_path / "raw")
    for t in range(40):
        step = fake_step(0)
        step.action = pose_vec(0)
        step.action[7] = t / 39
        w.add(step)
    w.close(
        EpisodeMeta(
            task="make_toast",
            instruction="Do it.",
            layout_id=3,
            condition="C-P1",
            success=True,
            score=1.0,
        )
    )
    info = convert([tmp_path / "raw"], tmp_path / "ds", encode_video=lambda *a: None)
    assert info["total_frames"] == 40
