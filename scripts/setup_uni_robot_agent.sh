#!/usr/bin/env bash
# Check out uni-robot-agent at the pinned commit, apply our patches, and install it
# into its own virtual environment under third_party/ (git-ignored).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URA_COMMIT=5e97206af530228bfcb5678a59800fefe3f4a55c
DEST="$ROOT/third_party/uni-robot-agent"
VENV="$ROOT/third_party/ura-venv"

if [ ! -d "$DEST/.git" ]; then
  git clone --quiet https://github.com/Open-RUA/uni-robot-agent.git "$DEST"
fi
git -C "$DEST" fetch --quiet origin "$URA_COMMIT" || true
git -C "$DEST" checkout --quiet --detach "$URA_COMMIT"
git -C "$DEST" reset --quiet --hard "$URA_COMMIT"

for patch in "$ROOT"/patches/uni-robot-agent/*.patch; do
  git -C "$DEST" apply --check "$patch"
  git -C "$DEST" apply "$patch"
  echo "applied $(basename "$patch")"
done

uv venv --quiet --python 3.11 "$VENV"
VIRTUAL_ENV="$VENV" uv pip install --quiet -e "$DEST"
echo "uni-robot-agent $URA_COMMIT + patches installed in $VENV"
