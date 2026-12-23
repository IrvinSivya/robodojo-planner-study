"""Write configs/sealed_layouts.yaml: the 10 sealed test layouts per task.

    uv run python scripts/seal_layouts.py

Candidates are every seed-0 `arx_x5` layout file of each task at the pinned asset revision
(analysis plan section 3 and amendment A11, decision D41). The file list and each file's
SHA-256 come from the Hugging Face API for that revision; no layout file is downloaded. The
choice itself is `planner_study.layouts.sealed_set`, which depends only on task names and ids, and
on the layouts RoboDojo rejects at the start (configs/start_check.yaml, amendment A17).
"""

from __future__ import annotations

import json
import re
import urllib.request
from collections import defaultdict
from pathlib import Path

import yaml

from planner_study.layouts import sealed_set

ROOT = Path(__file__).resolve().parents[1]
REPO = "RoboDojo-Benchmark/RoboDojo"
LAYOUT_SET = "Assets/Eval_Layout/RoboDojo/arx_x5/0"


def list_files(revision: str) -> list[dict]:
    url = f"https://huggingface.co/api/datasets/{REPO}/tree/{revision}/{LAYOUT_SET}"
    files = []
    while url:
        with urllib.request.urlopen(url, timeout=60) as reply:
            files += json.load(reply)
            link = reply.headers.get("Link") or ""
        match = re.search(r'<([^>]+)>; rel="next"', link)
        url = match.group(1) if match else None
    return files


def main() -> None:
    study = yaml.safe_load((ROOT / "configs/study.yaml").read_text())
    revision = study["upstream"]["robodojo_assets"].split("@")[1]
    sha = defaultdict(dict)
    for item in list_files(revision):
        match = re.fullmatch(rf"{LAYOUT_SET}/(\w+?)_(\d+)\.json", item["path"])
        if match and match.group(1) in study["tasks"]:
            sha[match.group(1)][int(match.group(2))] = item["lfs"]["oid"]
    for task in study["tasks"]:
        ids = sorted(sha[task])
        if ids != list(range(len(ids))):
            raise SystemExit(f"{task}: layout ids are not 0..count-1 without gaps")
    rejected = yaml.safe_load((ROOT / "configs/start_check.yaml").read_text())["rejected"]
    sealed = sealed_set({task: sha[task] for task in study["tasks"]}, rejected=rejected)
    header = (
        "# Sealed test layouts: 10 per task, the same in every condition (analysis plan\n"
        "# section 3, amendments A11 and A17; decisions D4, D41). Written by\n"
        "# scripts/seal_layouts.py and checked by tests/test_layouts.py. Never use these layouts\n"
        "# for pilot runs, prompt design, debugging or training. sha256: each file's SHA-256\n"
        "# at the asset revision (its Hugging Face LFS id).\n"
    )
    lines = [f"assets: {REPO}@{revision}", f"layout_set: {LAYOUT_SET}", "candidates:"]
    lines += [f"  {task}: {len(sha[task])}" for task in study["tasks"]]
    lines += ["layouts:"]
    lines += [f"  {task}: {sealed[task]}" for task in study["tasks"]]
    lines += ["sha256:"]
    for task in study["tasks"]:
        lines += [f"  {task}:"] + [f"    {i}: {sha[task][i]}" for i in sealed[task]]
    text = header + "\n".join(lines) + "\n"
    (ROOT / "configs/sealed_layouts.yaml").write_text(text)
    print("wrote configs/sealed_layouts.yaml")


if __name__ == "__main__":
    main()
