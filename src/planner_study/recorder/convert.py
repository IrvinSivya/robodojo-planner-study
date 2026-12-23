"""Convert raw recorded episodes into a LeRobot v3.0 dataset.

The output matches the layout of data/RoboDojo_ee_lerobot_v30_video in the official
dataset: data/, videos/<key>/, meta/info.json, meta/stats.json, meta/tasks.parquet and
meta/episodes/. Study facts that LeRobot does not know about (condition, layout id,
success, step instructions) go in meta/study_episodes.jsonl, which LeRobot ignores.

Skeleton limits (to finish before phase 2):
- All episodes go into one data file and one video file per camera (chunk 0, file 0).
  The official dataset rolls files at about 100 MB (data) and 200 MB (video).
- Video encoding is passed in as a function. The official videos are AV1, yuv420p; the
  real encoder needs ffmpeg with an AV1 encoder and is not part of this package.
- stats.json quantiles are a frame-weighted mean of per-episode quantiles (an
  approximation, as in LeRobot's own aggregation).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from . import filters
from .raw import RawEpisode
from .schema import (
    CAMERAS,
    CHUNKS_SIZE,
    CODEBASE_VERSION,
    DATA_FILES_SIZE_IN_MB,
    DATA_PATH,
    FPS,
    ROBOT_TYPE,
    STATE_DIM,
    VIDEO_FILES_SIZE_IN_MB,
    VIDEO_PATH,
    features,
    video_key,
)

# encode(frames, out_path, fps): frames is an iterable of (H, W, 3) uint8 arrays.
VideoEncoder = Callable[[Iterable[np.ndarray], Path, int], None]

QUANTILES = (0.01, 0.10, 0.50, 0.90, 0.99)
IMAGE_STATS_EVERY = 10  # use every 10th frame for image statistics


def no_encoder(frames: Iterable[np.ndarray], out_path: Path, fps: int) -> None:
    raise NotImplementedError("pass an AV1 video encoder (needs ffmpeg) to convert()")


def actions_for(ep: RawEpisode, action_source: str) -> np.ndarray:
    """Action column for an episode.

    "next_state": action[k] = state[k + 1], last frame repeats its own state. This is how
    wall-x builds end-effector actions from RoboDojo poses (wall-x
    wall_x/data/backends/lerobot/robodojo/poses.py); not confirmed for the official export.
    "commanded": the action the robot model or planner actually sent.
    """
    if action_source == "commanded":
        return ep.action
    if action_source == "next_state":
        return np.concatenate([ep.state[1:], ep.state[-1:]], axis=0)
    raise ValueError(f"unknown action_source {action_source!r}")


def _vector_stats(x: np.ndarray) -> dict[str, list]:
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    out = {
        "min": x.min(0).tolist(),
        "max": x.max(0).tolist(),
        "mean": x.mean(0).tolist(),
        "std": x.std(0).tolist(),
        "count": [len(x)],
    }
    for q in QUANTILES:
        out[f"q{round(q * 100):02d}"] = np.quantile(x, q, axis=0).tolist()
    return out


def _image_stats(frames: np.ndarray) -> dict[str, list]:
    """Per-channel stats on 0-1 pixel values, shaped [3][1][1] like the official dataset."""
    x = frames[::IMAGE_STATS_EVERY].astype(np.float32) / 255.0
    flat = x.reshape(-1, 3)
    s = _vector_stats(flat)
    s["count"] = [len(x)]
    return {k: (v if k == "count" else [[[c]] for c in v]) for k, v in s.items()}


def _aggregate(per_ep: list[dict[str, list]]) -> dict[str, list]:
    counts = np.array([s["count"][0] for s in per_ep], dtype=np.float64)
    w = counts / counts.sum()

    def arr(k: str) -> np.ndarray:
        return np.array([s[k] for s in per_ep], dtype=np.float64)

    mean = np.tensordot(w, arr("mean"), axes=1)
    var = np.tensordot(w, arr("std") ** 2 + (arr("mean") - mean) ** 2, axes=1)
    out = {
        "min": arr("min").min(0).tolist(),
        "max": arr("max").max(0).tolist(),
        "mean": mean.tolist(),
        "std": np.sqrt(var).tolist(),
        "count": [int(counts.sum())],
    }
    for q in QUANTILES:
        k = f"q{round(q * 100):02d}"
        out[k] = np.tensordot(w, arr(k), axes=1).tolist()
    return out


def _data_schema() -> pa.Schema:
    vec = pa.list_(pa.float32(), STATE_DIM)
    return pa.schema(
        [
            ("observation.state", vec),
            ("action", vec),
            ("timestamp", pa.float32()),
            ("frame_index", pa.int64()),
            ("episode_index", pa.int64()),
            ("index", pa.int64()),
            ("task_index", pa.int64()),
        ]
    )


def convert(
    raw_folders: Sequence[str | Path],
    out_root: str | Path,
    encode_video: VideoEncoder = no_encoder,
    action_source: str = "next_state",
    success_only: bool = True,
    drop_idle: bool = True,
    tasks: Sequence[str] = (),
) -> dict:
    """Write a LeRobot v3.0 dataset from raw episode folders. Returns meta/info.json.

    tasks: optional fixed task list (for example the official one) so task_index values
    match the official dataset. New instructions are appended after it.
    """
    out = Path(out_root)
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"{out} is not empty")
    task_list = list(tasks)

    tables: list[pa.Table] = []
    episodes: list[dict] = []
    study_rows: list[dict] = []
    stats_by_key: dict[str, list[dict]] = {}
    frames_by_cam: dict[str, list[np.ndarray]] = {c: [] for c in CAMERAS}
    video_t0 = 0.0
    global_index = 0

    for folder in raw_folders:
        ep = RawEpisode(folder)
        meta = ep.meta
        if success_only and not filters.keep_episode(meta):
            continue
        action = actions_for(ep, action_source)
        # Idle is judged on what was commanded, whichever action is stored (plan section 9).
        keep = filters.keep_mask(ep.action) if drop_idle else np.ones(len(ep), dtype=bool)
        idx = np.flatnonzero(keep)
        n = len(idx)
        if n == 0:
            continue

        instruction = meta["instruction"]
        if instruction not in task_list:
            task_list.append(instruction)
        task_index = task_list.index(instruction)
        ep_index = len(episodes)

        state = ep.state[idx]
        act = action[idx]
        frame_index = np.arange(n, dtype=np.int64)
        timestamp = (frame_index / FPS).astype(np.float32)
        index = np.arange(global_index, global_index + n, dtype=np.int64)
        cols = {
            "observation.state": state,
            "action": act,
            "timestamp": timestamp,
            "frame_index": frame_index,
            "episode_index": np.full(n, ep_index, dtype=np.int64),
            "index": index,
            "task_index": np.full(n, task_index, dtype=np.int64),
        }
        tables.append(
            pa.table(
                {
                    "observation.state": pa.FixedSizeListArray.from_arrays(
                        pa.array(state.reshape(-1)), STATE_DIM
                    ),
                    "action": pa.FixedSizeListArray.from_arrays(
                        pa.array(act.reshape(-1)), STATE_DIM
                    ),
                    "timestamp": timestamp,
                    "frame_index": frame_index,
                    "episode_index": cols["episode_index"],
                    "index": index,
                    "task_index": cols["task_index"],
                },
                schema=_data_schema(),
            )
        )

        ep_row: dict = {
            "episode_index": ep_index,
            "tasks": [instruction],
            "length": n,
            "data/chunk_index": 0,
            "data/file_index": 0,
            "dataset_from_index": global_index,
            "dataset_to_index": global_index + n,
        }
        duration = n / FPS
        for cam in CAMERAS:
            key = video_key(cam)
            ep_row[f"videos/{key}/chunk_index"] = 0
            ep_row[f"videos/{key}/file_index"] = 0
            ep_row[f"videos/{key}/from_timestamp"] = video_t0
            ep_row[f"videos/{key}/to_timestamp"] = video_t0 + duration
        ep_stats: dict[str, dict] = {k: _vector_stats(v) for k, v in cols.items()}
        for cam in CAMERAS:
            frames = np.asarray(ep.frames(cam)[idx])
            frames_by_cam[cam].append(frames)
            ep_stats[video_key(cam)] = _image_stats(frames)
        for key, s in ep_stats.items():
            stats_by_key.setdefault(key, []).append(s)
            for stat_name, value in s.items():
                ep_row[f"stats/{key}/{stat_name}"] = value
        ep_row["meta/episodes/chunk_index"] = 0
        ep_row["meta/episodes/file_index"] = 0
        episodes.append(ep_row)

        study_rows.append(
            {
                "episode_index": ep_index,
                "source": str(folder),
                "kept_frames": idx.tolist(),
                "sub_instructions": [ep.sub_instructions[i] for i in idx],
                **{k: v for k, v in meta.items() if k not in ("n_steps",)},
            }
        )
        video_t0 += duration
        global_index += n

    if not episodes:
        raise ValueError("no episodes left after filtering")

    data_file = out / DATA_PATH.format(chunk_index=0, file_index=0)
    data_file.parent.mkdir(parents=True)
    pq.write_table(pa.concat_tables(tables), data_file)

    for cam in CAMERAS:
        path = out / VIDEO_PATH.format(video_key=video_key(cam), chunk_index=0, file_index=0)
        path.parent.mkdir(parents=True)
        encode_video((f for block in frames_by_cam[cam] for f in block), path, FPS)

    meta_dir = out / "meta"
    (meta_dir / "episodes" / "chunk-000").mkdir(parents=True)
    pd.DataFrame(episodes).to_parquet(meta_dir / "episodes" / "chunk-000" / "file-000.parquet")
    pd.DataFrame({"task_index": range(len(task_list))}, index=pd.Index(task_list)).to_parquet(
        meta_dir / "tasks.parquet"
    )
    stats = {key: _aggregate(per_ep) for key, per_ep in stats_by_key.items()}
    (meta_dir / "stats.json").write_text(json.dumps(stats, indent=4))
    info = {
        "codebase_version": CODEBASE_VERSION,
        "robot_type": ROBOT_TYPE,
        "total_episodes": len(episodes),
        "total_frames": global_index,
        "total_tasks": len(task_list),
        "chunks_size": CHUNKS_SIZE,
        "data_files_size_in_mb": DATA_FILES_SIZE_IN_MB,
        "video_files_size_in_mb": VIDEO_FILES_SIZE_IN_MB,
        "fps": FPS,
        "splits": {"train": f"0:{len(episodes)}"},
        "data_path": DATA_PATH,
        "video_path": VIDEO_PATH,
        "features": features(),
    }
    (meta_dir / "info.json").write_text(json.dumps(info, indent=4))
    with open(meta_dir / "study_episodes.jsonl", "w") as f:
        for row in study_rows:
            f.write(json.dumps(row) + "\n")
    return info
