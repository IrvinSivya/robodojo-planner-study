#!/usr/bin/env bash
# Install the study's uni-robot-agent fork at its pinned commit, check that the patches in
# patches/uni-robot-agent/ turn the pinned upstream commit into exactly that fork commit,
# and fetch the two XPolicyLab folders the fork tests read. Everything goes under
# third_party/ (git-ignored). No GPU, simulator or model weights are involved.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FORK_URL=https://github.com/IrvinSivya/uni-robot-agent.git
UPSTREAM_COMMIT=5e97206af530228bfcb5678a59800fefe3f4a55c
FORK_COMMIT=9212a438aa8c63e10305d41a33d79219fc920873
XPL_URL=https://github.com/XPolicyLab/XPolicyLab.git
XPL_COMMIT=e17e8b0934d193374a1aa16d90c9f0c64ca46d2e  # RoboDojo 1c17559's submodule pin (A8)
DEST="$ROOT/third_party/uni-robot-agent"
XPL="$ROOT/third_party/XPolicyLab"
VENV="$ROOT/third_party/ura-venv"

[ -d "$DEST/.git" ] || git clone --quiet "$FORK_URL" "$DEST"
git -C "$DEST" fetch --quiet "$FORK_URL" planner-study
git -C "$DEST" checkout --quiet --detach "$FORK_COMMIT"

# The published patches must reproduce the fork commit exactly.
CHECK="$(mktemp -d)"
git -C "$DEST" worktree add --quiet --detach "$CHECK/tree" "$UPSTREAM_COMMIT"
git -C "$CHECK/tree" apply "$ROOT"/patches/uni-robot-agent/*.patch
git -C "$CHECK/tree" add -A
if [ "$(git -C "$CHECK/tree" write-tree)" != "$(git -C "$DEST" rev-parse "$FORK_COMMIT^{tree}")" ]; then
  echo "patches do not reproduce fork commit $FORK_COMMIT" >&2
  exit 1
fi
git -C "$DEST" worktree remove --force "$CHECK/tree"
echo "patches reproduce fork commit $FORK_COMMIT"

if [ ! -e "$XPL/.git" ]; then
  git clone --quiet --filter=blob:none --no-checkout "$XPL_URL" "$XPL"
  git -C "$XPL" sparse-checkout set policy/WallX client_server
fi
git -C "$XPL" fetch --quiet origin "$XPL_COMMIT"
git -C "$XPL" checkout --quiet --detach "$XPL_COMMIT"

uv venv --quiet --clear --python 3.11 "$VENV"
VIRTUAL_ENV="$VENV" uv pip install --quiet -e "$DEST" "scipy>=1.10,<2" "pytest==9.2.0"
echo "fork installed in $VENV"
echo "test: XPOLICYLAB_ROOT=$XPL $VENV/bin/python -m pytest -p no:cacheprovider tests/fork --rootdir=tests/fork --confcutdir=tests/fork"
