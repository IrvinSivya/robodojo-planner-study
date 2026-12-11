"""Episode filters for the flywheel, as fixed in docs/analysis_plan.md section 9."""

from __future__ import annotations

import numpy as np

POS_EPS_M = 1e-3
ROT_EPS_RAD = 1e-2
GRIP_EPS = 1e-2
MAX_IDLE_RUN = 10

# Indices in the 16-dim vector (see schema.EE_NAMES).
_ARMS = ((slice(0, 3), slice(3, 7), 7), (slice(8, 11), slice(11, 15), 15))


def _quat_angle(q1: np.ndarray, q2: np.ndarray) -> np.ndarray:
    """Rotation angle in radians between unit quaternions, row by row."""
    q1 = q1 / np.linalg.norm(q1, axis=-1, keepdims=True)
    q2 = q2 / np.linalg.norm(q2, axis=-1, keepdims=True)
    dot = np.clip(np.abs(np.sum(q1 * q2, axis=-1)), 0.0, 1.0)
    return 2.0 * np.arccos(dot)


def idle_frames(action: np.ndarray) -> np.ndarray:
    """True where a frame's commanded action barely differs from the previous frame's."""
    action = np.asarray(action, dtype=np.float64)
    idle = np.zeros(len(action), dtype=bool)
    if len(action) < 2:
        return idle
    prev, cur = action[:-1], action[1:]
    still = np.ones(len(cur), dtype=bool)
    for pos, quat, grip in _ARMS:
        still &= np.linalg.norm(cur[:, pos] - prev[:, pos], axis=1) < POS_EPS_M
        still &= _quat_angle(cur[:, quat], prev[:, quat]) < ROT_EPS_RAD
        still &= np.abs(cur[:, grip] - prev[:, grip]) < GRIP_EPS
    idle[1:] = still
    return idle


def keep_mask(action: np.ndarray, max_run: int = MAX_IDLE_RUN) -> np.ndarray:
    """Frames to keep: runs of more than max_run idle frames are cut to their first frame."""
    idle = idle_frames(action)
    keep = np.ones(len(idle), dtype=bool)
    i = 0
    while i < len(idle):
        if not idle[i]:
            i += 1
            continue
        j = i
        while j < len(idle) and idle[j]:
            j += 1
        if j - i > max_run:
            keep[i + 1 : j] = False
        i = j
    return keep


def keep_episode(meta: dict) -> bool:
    """Success-only filter."""
    return bool(meta.get("success"))
