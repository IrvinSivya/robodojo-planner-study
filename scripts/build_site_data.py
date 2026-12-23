"""Build the results site's data and videos from the pilot's run folders.

For each of the 13 pilot runs this writes, under site/:
  data/site.json        one row per run (score, steps, minutes, ...)
  data/runs/<id>.json   per step: hand heights and gripper openings; who moved the robot; what the
                        planner said
  media/runs/<id>.mp4   the head camera with both wrist cameras beside it
  media/runs/<id>.jpg   the last head-camera frame
  media/start.jpg       the first video frame, which is the same scene in every run
  media/start-wide.jpg  the same moment from the head camera, cropped to 16:9
  media/overview.mp4    all 13 head cameras side by side, each run sped up to the same length

Everything is read from the saved run files; only the names in RUNS are typed in. The videos and
pictures are not in git.

Usage: uv run --no-project --with numpy --with pillow python scripts/build_site_data.py \\
         --runs <folder that holds the pilot run folders>
       --no-video rebuilds only the JSON files, --only-video only the videos and pictures
"""

import argparse
import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
TASK = "store_tools_in_toolbox"
FPS = 25
STEP_LIMIT = 900
TABLE_Z = 0.765  # height of the arms' base on the table in the simulator's world frame, in metres

# From the arm's last link to the point between the fingers, in metres (x5_grasp_site.urdf).
GRASP_X = 0.149335

# id: (condition in episodes.jsonl, run folder, planner, thinking level)
RUNS = {
    "robot": ("A", "pilot-2026-12-19", None, None),
    "astra": ("B-P2", "pilot-gpt-2026-12-20", "GPT-6.3 Astra", "max"),
    "astra-robot": ("C-P2", "pilot-gpt2-2026-12-20", "GPT-6.3 Astra", "max"),
    "luna": ("B-P5", "pilot-gpt2-2026-12-20", "GPT-6 Luna", "extra high"),
    "luna-robot": ("C-P5", "pilot-gpt2-2026-12-20", "GPT-6 Luna", "extra high"),
    "opus56": ("B-P6", "pilot-opus56-2026-12-21", "Claude Opus 5.6", "medium"),
    "opus56-robot": ("C-P6", "pilot-opus56-2026-12-21", "Claude Opus 5.6", "medium"),
    "opus": ("B-P3", "pilot-2026-12-19", "Claude Opus 5.5", "medium"),
    "opus-robot": ("C-P3", "pilot-2026-12-19", "Claude Opus 5.5", "medium"),
    "sonnet": ("B-P1", "pilot-2026-12-19", "Claude Sonnet 5.5", "medium"),
    "sonnet-robot": ("C-P1", "pilot-2026-12-19", "Claude Sonnet 5.5", "medium"),
    "haiku": ("B-P4", "pilot-2026-12-19", "Claude Haiku 5.5", "medium"),
    "haiku-robot": ("C-P4", "pilot-2026-12-19", "Claude Haiku 5.5", "medium"),
}
MOVES = ("move", "grasp", "release", "hold", "actor_act")  # the tools that use up movement steps


def sh(*cmd):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True).stdout


def episode_row(folder, condition):
    """The last finished row of this condition in the run folder's episodes.jsonl."""
    rows = [json.loads(line) for line in (folder / "episodes.jsonl").read_text().splitlines()]
    return [r for r in rows if r["condition"] == condition and r["status"] == "done"][-1]


def snapshots(run):
    """Step -> the robot state (and head picture) saved after that step."""
    out = {}
    for path in (run / "environment" / "artifacts").iterdir():
        if path.suffix == ".json" or path.open("rb").read(1) != b"{":
            continue
        snap = json.loads(path.read_text())
        if snap.get("artifact_type") != "environment_snapshot":
            continue
        if "head" not in snap["cameras"]:  # an extra wrist-only look at the same step
            continue
        step = snap["state_version"]
        if step not in out or snap["captured_at"] > out[step]["captured_at"]:
            out[step] = snap
    return [out[s] for s in sorted(out)]


def small(image):
    return np.asarray(image.convert("L").resize((64, 48)), dtype=np.float32)


def video_frames(video):
    raw = sh(
        "ffmpeg",
        "-v",
        "error",
        "-i",
        video,
        "-vf",
        "scale=64:48,format=gray",
        "-f",
        "rawvideo",
        "-",
    )
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 48, 64).astype(np.float32)


def step_times(run, snaps, video):
    """Seconds into the video at which each step was reached.

    The video has several frames per step. Each step's saved head picture is matched to the video
    frames, in order, with a small pull towards even spacing so that still moments don't drift.
    """
    images = {p.stem: p for p in (run / "environment" / "images").iterdir()}
    frames = video_frames(video)
    n, m = len(snaps), len(frames)
    flat = frames.reshape(m, -1)
    cost = np.zeros((n, m), dtype=np.float32)
    even = np.linspace(0, m - 1, n)
    for i, snap in enumerate(snaps):
        rgb = snap["cameras"]["head"]["rgb"]
        path = images.get(rgb["artifact_id"]) or images.get(rgb["sha256"])
        if path is not None:
            cost[i] = np.abs(flat - small(Image.open(path)).reshape(1, -1)).mean(1)
        cost[i] += 0.0005 * np.abs(np.arange(m) - even[i])
    total, back = cost[0].copy(), np.zeros((n, m), dtype=np.int32)
    for i in range(1, n):  # cheapest path that never goes back in time
        best = np.minimum.accumulate(total)
        where = np.where(total == best, np.arange(m), 0)
        back[i] = np.maximum.accumulate(where)
        total = best + cost[i]
    path = [int(total.argmin())]
    for i in range(n - 1, 0, -1):
        path.append(int(back[i][path[-1]]))
    return [round(f / FPS, 2) for f in reversed(path)]


def clean(text):
    """A planner message as plain text; a table becomes "first cell: other cells" per row."""
    edge = r"[ \t]*"
    text = re.sub(
        rf"^{edge}\|.*\|{edge}\n{edge}\|[-:| ]+\|{edge}$", "", text, flags=re.M
    )  # its header
    text = re.sub(
        rf"^{edge}\|(.+)\|{edge}$",
        lambda row: ": ".join(cell.strip() for cell in row[1].split("|")),
        text,
        flags=re.M,
    )
    text = re.sub(r"[*`#]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def timeline(run):
    """Who moved the robot during which steps, and what the planner said, in order."""
    segments, notes, step = [], [], 0
    for line in (run / "trajectory.jsonl").read_text().splitlines():
        r = json.loads(line)
        if r["type"] == "AssistantText":
            notes.append({"step": step, "kind": "said", "text": clean(r["text"])})
        if (
            r["type"] != "ToolResult"
            or r["tool_name"] not in MOVES
            or not isinstance(r.get("output"), dict)
        ):
            continue
        output = r["output"]
        if "remaining_steps" not in output:
            continue
        now, tool, args = (
            STEP_LIMIT - output["remaining_steps"],
            r["tool_name"],
            r.get("arguments") or {},
        )
        if tool == "actor_act":
            notes.append(
                {"step": step, "kind": "robot", "text": clean(args.get("instruction", ""))}
            )
        elif tool in ("grasp", "release"):
            arms = " and ".join(t["arm"] for t in args.get("targets", []))
            verb = "Closed" if tool == "grasp" else "Opened"
            notes.append({"step": step, "kind": tool, "text": f"{verb} the {arms} gripper"})
        if now > step:
            who = "robot" if tool == "actor_act" else "planner"
            if segments and segments[-1]["who"] == who:
                segments[-1]["to"] = now
            else:
                segments.append({"who": who, "from": step, "to": now})
            step = now
    return segments, notes


def series(snaps):
    arms = ("left", "right")
    pos = {
        a: np.array([s["state"]["arms"][a]["control_pose"]["position"] for s in snaps])
        for a in arms
    }
    out = {
        f"{a}_height_cm": [round(float(z - TABLE_Z) * 100, 1) for z in pos[a][:, 2]] for a in arms
    }
    for a in arms:
        out[f"{a}_open_cm"] = [
            round(s["state"]["arms"][a]["metadata"]["gripper_opening_m"] * 100, 1) for s in snaps
        ]
    path = sum(float(np.linalg.norm(np.diff(pos[a], axis=0), axis=1).sum()) for a in arms)
    return out, round(path, 2)


def arms_back(snaps):
    """Whether both arms ended within RoboDojo's limits of where they started.

    all_robot_back_to_origin() at 1c17559 allows 15 cm on each axis and 20 degrees, measured at
    the arm's last link. The saved position is the point between the fingers, GRASP_X further on.
    """
    for arm in ("left", "right"):
        poses = [s["state"]["arms"][arm]["control_pose"] for s in (snaps[0], snaps[-1])]
        points = []
        for pose in poses:
            w, x, y, z = pose["quaternion"]
            forward = np.array([1 - 2 * (y * y + z * z), 2 * (x * y + z * w), 2 * (x * z - y * w)])
            points.append(np.array(pose["position"]) - GRASP_X * forward)
        turn = min(1.0, abs(float(np.dot(*(p["quaternion"] for p in poses)))))
        if np.abs(points[1] - points[0]).max() > 0.15 or np.degrees(2 * np.arccos(turn)) > 20:
            return False
    return True


def thinking_tokens(run, row, sessions):
    """Thinking tokens the planner used in this run, as its own company counts them."""
    messages = run / "claude_messages"
    if messages.exists():  # one folder per request; its last count is the largest
        total = 0
        for exchange in messages.iterdir():
            files = [p for p in exchange.rglob("*") if p.is_file()]
            found = re.findall(
                r'"thinking_tokens": ?(\d+)', "".join(p.read_text(errors="ignore") for p in files)
            )
            total += max(map(int, found), default=0)
        return total
    totals = []  # Codex keeps one session file per run: the one that started during this run
    for path in sessions.rglob("*.jsonl"):
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        meta = next(r["payload"] for r in lines if r["type"] == "session_meta")
        started = datetime.fromisoformat(meta["timestamp"].replace("Z", "+00:00"))
        if not (
            datetime.fromisoformat(row["started"])
            <= started
            <= datetime.fromisoformat(row["ended"])
        ):
            continue
        counts = [r["payload"] for r in lines if r.get("payload", {}).get("type") == "token_count"]
        usage = [c["info"]["total_token_usage"] for c in counts if c.get("info")]
        totals.append(usage[-1]["reasoning_output_tokens"])
    assert len(totals) == 1, (run, totals)
    return totals[0]


def encode(head, left, right, out):
    """Head camera with the two wrist cameras stacked beside it (2:1), small and quick to start."""
    layout = (
        "[0:v]scale=640:480[h];[1:v]scale=320:240[l];[2:v]scale=320:240[r];"
        "[l][r]vstack[w];[h][w]hstack,fps=12.5,format=yuv420p[v]"
    )
    sh(
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-threads",
        "3",
        "-i",
        head,
        "-i",
        left,
        "-i",
        right,
        "-filter_complex",
        layout,
        "-map",
        "[v]",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "32",
        "-g",
        "25",
        "-threads",
        "3",
        "-movflags",
        "+faststart",
        out,
    )
    sh(
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-sseof",
        "-0.3",
        "-i",
        head,
        "-update",
        "1",
        "-frames:v",
        "1",
        "-q:v",
        "4",
        out.with_suffix(".jpg"),
    )


def font(size):
    for path in (
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size, index=1 if path.endswith("ttc") else 0)
    return ImageFont.load_default(size)


def still(video, out, *filters):
    """The first frame of a video."""
    chain = ("-vf", ",".join(filters)) if filters else ()
    sh("ffmpeg", "-y", "-v", "error", "-i", video, *chain, "-frames:v", "1", "-q:v", "3", out)


def overview(heads, rows, out, seconds=36, hold=5):
    """All runs in rows of 5 at 1280 x 720: names during the runs, then the tools placed.

    The text fills the end of the last row, so this fits 11 to 14 runs.
    """
    columns, wide, high = 5, 256, 240
    names, scores = (Image.new("RGBA", (1280, 720)) for _ in range(2))
    for i, row in enumerate(rows):
        x, y = i % columns * wide, i // columns * high
        who = "Robot model alone" if row["arm"] == "A" else row["planner"].removeprefix("Claude ")
        label = who + (" + robot model" if row["arm"] == "C" else "")
        for layer in (names, scores):
            draw = ImageDraw.Draw(layer)
            width = draw.textlength(label, font=font(15))
            draw.rectangle((x, y, x + width + 16, y + 25), fill=(0, 0, 0, 215))
            draw.text((x + 8, y + 5), label, font=font(15), fill="white")
        draw = ImageDraw.Draw(scores)
        fill, ink = ("white", "black") if row["score"] else ((0, 0, 0, 215), "white")
        right, bottom = x + wide, y + high
        draw.rectangle((right - 74, bottom - 44, right, bottom), fill=fill)
        middle = (right - 37, bottom - 22)
        placed = "3+/4" if row["score"] == 75 else f"{row['score'] // 25}/4"  # 75: D75
        draw.text(middle, placed, font=font(26), fill=ink, anchor="mm")
    left, top = len(rows) % columns * wide, len(rows) // columns * high
    for layer, text in (
        (names, "Each run is sped up\nto the same length."),
        (scores, "Tools placed out of 4.\n3+ means at least three."),
    ):
        draw = ImageDraw.Draw(layer)
        draw.rectangle((left, top, 1280, 720), fill=(0, 0, 0, 255))
        title = f"{len(rows)} runs, one task"
        draw.multiline_text((left + 24, top + 60), title, font=font(26), fill="white")
        place = (left + 24, top + 104)
        draw.multiline_text(place, text, font=font(17), fill=(200, 200, 200), spacing=6)
    inputs, chains = [], []
    for i, head in enumerate(heads):
        length = float(
            sh("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", head)
        )
        inputs += ["-i", head]
        chains.append(
            f"[{i}:v]setpts=PTS*{seconds / length:.6f},fps=25,scale=320:240,crop={wide}:{high},"
            f"tpad=stop_mode=clone:stop_duration={hold + 1}[c{i}]"
        )
    n = len(heads)
    grid = "|".join(f"{i % columns * wide}_{i // columns * high}" for i in range(n))
    chains.append(
        "".join(f"[c{i}]" for i in range(n))
        + f"xstack=inputs={n}:layout={grid}:fill=0x000000,pad=1280:720[g]"
    )
    chains.append(f"[g][{n}:v]overlay=enable='lt(t,{seconds})'[n]")
    chains.append(f"[n][{n + 1}:v]overlay=enable='gte(t,{seconds})',format=yuv420p[v]")
    layers = []
    for name, layer in (("names", names), ("scores", scores)):
        layers.append(out.with_name(f"{name}.png"))
        layer.save(layers[-1])
    sh(
        "ffmpeg",
        "-y",
        "-v",
        "error",
        *inputs,
        "-i",
        layers[0],
        "-i",
        layers[1],
        "-filter_complex",
        ";".join(chains),
        "-map",
        "[v]",
        "-t",
        seconds + hold,
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "24",
        "-movflags",
        "+faststart",
        out,
    )
    sh(
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-ss",
        seconds + 1,
        "-i",
        out,
        "-frames:v",
        "1",
        "-q:v",
        "3",
        out.with_suffix(".jpg"),
    )
    for path in layers:
        path.unlink()


def build(key, args):
    """One run: its row for site.json, its detail file and its video. Returns (row, head video)."""
    condition, folder_name, planner, level = RUNS[key]
    folder = args.runs / folder_name
    row = episode_row(folder, condition)
    out = {
        "id": key,
        "arm": condition[0],
        "planner": planner,
        "level": level,
        "score": round(row["score"]),
        "success": bool(row["success"]),
    }
    cameras = ("head", "left_wrist", "right_wrist")
    if condition == "A":
        videos = folder / "model_alone" / TASK / "launch-1" / "robodojo_output"
        found = {c: next(videos.glob(f"*cam_{c}_*.mp4")) for c in cameras}
        # RoboDojo's own evaluator saves the start frame and one frame per step, no robot states.
        out["steps"] = len(video_frames(found["head"])) - 1
    else:
        attempts = folder / "episodes" / condition / TASK / "0"
        run = sorted(attempts.glob("attempt-*/*/native_outcome.json"))[-1].parent
        outcome = json.loads((run / "native_outcome.json").read_text())
        assert round(outcome["native_score"] * 100) == out["score"], key
        found = {c: next((run / "environment" / "videos").glob(f"*cam_{c}_*.mp4")) for c in cameras}
        segments, notes = timeline(run)
        kinds = [n["kind"] for n in notes]
        out |= {
            "steps": outcome["steps"],
            "claimed": outcome["stop_reason"] == "completion_claimed",
            "minutes": round(row["agent_minutes"]),
            "thinking_tokens": thinking_tokens(run, row, args.runs.parent / "codex-sessions"),
            "grasps": kinds.count("grasp"),
            "robot_calls": kinds.count("robot"),
            "robot_steps": sum(g["to"] - g["from"] for g in segments if g["who"] == "robot"),
        }
        if not args.only_video:
            snaps = snapshots(run)
            assert len(snaps) == outcome["steps"] + 1, key
            values, out["hand_path_m"] = series(snaps)
            out["arms_back"] = arms_back(snaps)
            detail = {
                "times": step_times(run, snaps, found["head"]),
                "segments": segments,
                "notes": notes,
                **values,
            }
            text = json.dumps(detail, separators=(",", ":"))
            (SITE / "data" / "runs" / f"{key}.json").write_text(text)
    if not args.no_video:
        encode(*(found[c] for c in cameras), SITE / "media" / "runs" / f"{key}.mp4")
    print(out, flush=True)
    return out, found["head"]


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--runs",
        type=Path,
        required=True,
        help="folder that holds the pilot run folders; codex-sessions sits beside it",
    )
    parser.add_argument("--no-video", action="store_true", help="rebuild only the JSON files")
    parser.add_argument("--only-video", action="store_true", help="keep the JSON, redo the videos")
    args = parser.parse_args()
    (SITE / "data" / "runs").mkdir(parents=True, exist_ok=True)
    (SITE / "media" / "runs").mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:  # a few at a time, so the computer stays usable
        built = list(pool.map(lambda key: build(key, args), RUNS))
    rows = [row for row, _ in built]
    if not args.no_video:
        still(SITE / "media" / "runs" / "astra.mp4", SITE / "media" / "start.jpg")
        still(
            built[1][1],
            SITE / "media" / "start-wide.jpg",
            "scale=1280:-2:flags=lanczos,crop=1280:720:0:110",
        )
        overview([head for _, head in built], rows, SITE / "media" / "overview.mp4")
    if not args.only_video:
        text = json.dumps({"step_limit": STEP_LIMIT, "runs": rows}, indent=1)
        (SITE / "data" / "site.json").write_text(text + "\n")


if __name__ == "__main__":
    main()
