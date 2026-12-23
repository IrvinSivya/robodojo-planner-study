"""scripts/pull_outputs.sh copies a run folder and checks every file (D59); ssh is faked."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/pull_outputs.sh"
FAKE_SSH = """#!/bin/bash
# Stand-in for ssh: drop the options and the host, run the command here.
while [ $# -gt 0 ]; do case "$1" in -o|-l) shift 2;; -*) shift;; *) break;; esac; done
shift
exec bash -c "$*"
"""

pytestmark = pytest.mark.skipif(
    not shutil.which("rsync") or not (shutil.which("sha256sum") or shutil.which("shasum")),
    reason="needs rsync and sha256sum or shasum",
)


@pytest.fixture
def pull(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text(FAKE_SSH)
    (bin_dir / "ssh").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}

    def run(remote, local):
        return subprocess.run(
            ["bash", SCRIPT, "user@gpu", str(remote), str(local)],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )

    return run


def make_run(root: Path) -> Path:
    remote = root / "remote_run"
    (remote / "episodes").mkdir(parents=True)
    (remote / "episodes.jsonl").write_text('{"key": "A/make_kong/0"}\n')
    (remote / "episodes/cam_head.mp4").write_bytes(os.urandom(4096))
    (remote / "episodes.lock").write_text("")
    return remote


def test_every_file_is_copied_and_checked(tmp_path, pull):
    remote, local = make_run(tmp_path), tmp_path / "local"
    result = pull(remote, local)
    assert result.returncode == 0, result.stderr
    assert "all" in result.stdout and "2 files match" in result.stdout
    assert (local / "episodes/cam_head.mp4").read_bytes() == (
        remote / "episodes/cam_head.mp4"
    ).read_bytes()
    assert not (local / "episodes.lock").exists()
    assert not (remote / "SHA256SUMS").exists()  # nothing written on the remote


def test_a_local_copy_that_differs_fails(tmp_path, pull):
    """rsync skips a file of the same size and time; the checksum still catches it."""
    remote, local = make_run(tmp_path), tmp_path / "local"
    assert pull(remote, local).returncode == 0
    video = local / "episodes/cam_head.mp4"
    stat = video.stat()
    video.write_bytes(os.urandom(4096))
    os.utime(video, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    result = pull(remote, local)
    assert result.returncode != 0
    assert "all" not in result.stdout


def test_an_empty_or_odd_remote_folder_is_refused(tmp_path, pull):
    empty = tmp_path / "empty"
    empty.mkdir()
    result = pull(empty, tmp_path / "local")
    assert result.returncode == 1
    assert "lists no files" in result.stderr
    result = pull(tmp_path / "day1 old", tmp_path / "local")
    assert result.returncode == 2
    assert "only letters" in result.stderr
