"""Write and read one recorded episode in a simple raw folder.

Layout of a raw episode folder:

    meta.json            EpisodeMeta plus fps, image size and step count
    steps.jsonl          one line per step: state, action, sub_instruction
    <camera>.u8          raw uint8 frames, H*W*3 bytes each, appended in step order

Raw frames are large (about 0.9 MB per camera per step). They are kept only until the
episode is converted and its videos are encoded.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .schema import CAMERAS, FPS, IMAGE_HEIGHT, IMAGE_WIDTH, EpisodeMeta, Step

FRAME_BYTES = IMAGE_HEIGHT * IMAGE_WIDTH * 3


def step_from_robodojo_obs(obs: dict, action: dict, sub_instruction: str = "") -> Step:
    """Build a Step from a RoboDojo observation dict and the end-effector action dict sent.

    obs["state"] holds {left,right}_ee_pose as [x, y, z, qw, qx, qy, qz] and
    {left,right}_ee_joint_state as the gripper (0 to 1); obs["vision"][cam]["color"] is RGB.
    RoboDojo calls the head camera cam_head; the dataset calls it cam_high.
    """
    state = obs["state"]

    def vec(src: dict) -> np.ndarray:
        parts = []
        for side in ("left", "right"):
            parts.append(np.asarray(src[f"{side}_ee_pose"], dtype=np.float32).reshape(7))
            parts.append(np.asarray(src[f"{side}_ee_joint_state"], dtype=np.float32).reshape(1))
        return np.concatenate(parts)

    sim_cam = {"cam_high": "cam_head", "cam_left_wrist": "cam_left_wrist"}
    sim_cam["cam_right_wrist"] = "cam_right_wrist"
    images = {c: np.asarray(obs["vision"][sim_cam[c]]["color"], dtype=np.uint8) for c in CAMERAS}
    return Step(
        state=vec(state), action=vec(action), images=images, sub_instruction=sub_instruction
    )


class RawEpisodeWriter:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=False)
        self._steps = open(self.folder / "steps.jsonl", "w")
        self._frames = {c: open(self.folder / f"{c}.u8", "wb") for c in CAMERAS}
        self.n_steps = 0

    def add(self, step: Step) -> None:
        step.validate()
        row = {
            "state": [float(x) for x in step.state],
            "action": [float(x) for x in step.action],
            "sub_instruction": step.sub_instruction,
        }
        self._steps.write(json.dumps(row) + "\n")
        for cam in CAMERAS:
            self._frames[cam].write(np.ascontiguousarray(step.images[cam]).tobytes())
        self.n_steps += 1

    def close(self, meta: EpisodeMeta) -> None:
        self._steps.close()
        for f in self._frames.values():
            f.close()
        info = asdict(meta) | {
            "fps": FPS,
            "image_height": IMAGE_HEIGHT,
            "image_width": IMAGE_WIDTH,
            "n_steps": self.n_steps,
        }
        tmp = self.folder / "meta.json.tmp"
        tmp.write_text(json.dumps(info, indent=2))
        tmp.replace(self.folder / "meta.json")  # meta.json present = episode complete


class RawEpisode:
    def __init__(self, folder: str | Path):
        self.folder = Path(folder)
        self.meta = json.loads((self.folder / "meta.json").read_text())
        rows = [json.loads(line) for line in (self.folder / "steps.jsonl").open()]
        if len(rows) != self.meta["n_steps"]:
            raise ValueError(
                f"{folder}: steps.jsonl has {len(rows)} rows, meta says {self.meta['n_steps']}"
            )
        self.state = np.array([r["state"] for r in rows], dtype=np.float32).reshape(-1, 16)
        self.action = np.array([r["action"] for r in rows], dtype=np.float32).reshape(-1, 16)
        self.sub_instructions = [r["sub_instruction"] for r in rows]

    def __len__(self) -> int:
        return len(self.state)

    def frames(self, camera: str) -> np.ndarray:
        """Memory-mapped (T, H, W, 3) uint8 frames for one camera."""
        return np.memmap(
            self.folder / f"{camera}.u8",
            dtype=np.uint8,
            mode="r",
            shape=(len(self), IMAGE_HEIGHT, IMAGE_WIDTH, 3),
        )


def is_complete(folder: str | Path) -> bool:
    return (Path(folder) / "meta.json").exists()
