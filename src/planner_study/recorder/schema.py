"""Per-step data schema for recorded episodes.

The target is the end-effector LeRobot v3.0 subset of the official dataset
RoboDojo-Benchmark/RoboDojo (folder data/RoboDojo_ee_lerobot_v30_video, dataset
revision 7289160159f99f9a65d3dc56921b053e14676326, meta/info.json read 2026-12-10).
Feature names, shapes and types below are copied from that file so that recorded
episodes can be merged with the official demos without renaming anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

CODEBASE_VERSION = "v3.0"
ROBOT_TYPE = "unified_robot"
FPS = 25
CHUNKS_SIZE = 1000
DATA_FILES_SIZE_IN_MB = 100
VIDEO_FILES_SIZE_IN_MB = 200

# Left arm then right arm: position (m), quaternion (w, x, y, z), gripper.
EE_NAMES = [
    "l_x", "l_y", "l_z", "l_w", "l_wx", "l_wy", "l_wz", "l_g",
    "r_x", "r_y", "r_z", "r_w", "r_wx", "r_wy", "r_wz", "r_g",
]  # fmt: skip
STATE_DIM = len(EE_NAMES)

CAMERAS = ["cam_high", "cam_left_wrist", "cam_right_wrist"]
IMAGE_HEIGHT = 480
IMAGE_WIDTH = 640

DATA_PATH = "data/chunk-{chunk_index:03d}/file-{file_index:03d}.parquet"
VIDEO_PATH = "videos/{video_key}/chunk-{chunk_index:03d}/file-{file_index:03d}.mp4"


def video_key(camera: str) -> str:
    return f"observation.images.{camera}"


def _video_feature() -> dict:
    return {
        "dtype": "video",
        "shape": [3, IMAGE_HEIGHT, IMAGE_WIDTH],
        "names": ["channels", "height", "width"],
        "info": {
            "video.height": IMAGE_HEIGHT,
            "video.width": IMAGE_WIDTH,
            "video.codec": "av1",
            "video.pix_fmt": "yuv420p",
            "video.is_depth_map": False,
            "video.fps": FPS,
            "video.channels": 3,
            "has_audio": False,
        },
    }


def features() -> dict:
    """The `features` block of meta/info.json, same as the official dataset."""
    vec = {"dtype": "float32", "shape": [STATE_DIM], "names": [EE_NAMES]}
    feats: dict = {"observation.state": dict(vec), "action": dict(vec)}
    for cam in CAMERAS:
        feats[video_key(cam)] = _video_feature()
    feats["timestamp"] = {"dtype": "float32", "shape": [1], "names": None}
    for name in ("frame_index", "episode_index", "index", "task_index"):
        feats[name] = {"dtype": "int64", "shape": [1], "names": None}
    return feats


@dataclass
class Step:
    """One control step, as the recorder sees it.

    state: measured end-effector state before the action, EE_NAMES order.
    action: commanded end-effector target sent to the simulator, EE_NAMES order.
    images: one HxWx3 uint8 array per camera in CAMERAS.
    sub_instruction: the step instruction the robot model was given (arm C), or "".
    """

    state: np.ndarray
    action: np.ndarray
    images: dict[str, np.ndarray]
    sub_instruction: str = ""

    def validate(self) -> None:
        for name, vec in (("state", self.state), ("action", self.action)):
            if np.shape(vec) != (STATE_DIM,):
                raise ValueError(f"{name} must have shape ({STATE_DIM},), got {np.shape(vec)}")
            if not np.all(np.isfinite(vec)):
                raise ValueError(f"{name} has non-finite values")
        missing = set(CAMERAS) - set(self.images)
        if missing:
            raise ValueError(f"missing cameras: {sorted(missing)}")
        for cam in CAMERAS:
            img = self.images[cam]
            if img.shape != (IMAGE_HEIGHT, IMAGE_WIDTH, 3) or img.dtype != np.uint8:
                raise ValueError(f"{cam}: expected uint8 {IMAGE_HEIGHT}x{IMAGE_WIDTH}x3")


@dataclass
class EpisodeMeta:
    """Facts about one episode. Not part of the LeRobot features; kept in a sidecar file."""

    task: str  # RoboDojo task name, e.g. "make_toast"
    instruction: str  # full task instruction given to the system
    layout_id: int
    condition: str  # e.g. "A", "B-P1", "C-P2"
    success: bool
    score: float | None = None
    seed: int | None = None
    extra: dict = field(default_factory=dict)  # planner model, versions, commits, timings
