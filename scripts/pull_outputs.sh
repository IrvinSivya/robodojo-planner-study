#!/usr/bin/env bash
# Copy a run folder off the GPU machine with every file (videos, images, logs) and check it (D59).
#
#   scripts/pull_outputs.sh <user@host> <remote folder> <local folder>
#
# On the remote side it writes SHA256SUMS (every file under the folder, by relative path); then
# rsync copies the folder; then every local file is checked against that list. Nothing is
# deleted anywhere: after a clean check the remote folder may be deleted by hand (D54).
# Run it again to add what is new; files already copied are skipped by rsync and checked again.
set -euo pipefail

if [ $# -ne 3 ]; then
  echo "usage: $0 <user@host> <remote folder> <local folder>" >&2
  exit 2
fi
host=$1 remote=${2%/} local=${3%/}

ssh -o BatchMode=yes "$host" bash -s -- "$remote" <<'REMOTE'
set -euo pipefail
cd "$1"
find . -type f ! -name SHA256SUMS ! -name episodes.lock -print0 | sort -z \
  | xargs -0 -r sha256sum > SHA256SUMS
echo "remote: $(wc -l < SHA256SUMS) files listed"
REMOTE

mkdir -p "$local"
rsync -a --exclude episodes.lock -e "ssh -o BatchMode=yes" "$host:$remote/" "$local/"

cd "$local"
if command -v sha256sum > /dev/null; then
  sha256sum --quiet -c SHA256SUMS
else
  shasum -a 256 --quiet -c SHA256SUMS
fi
echo "local: all $(wc -l < SHA256SUMS) files match in $local"
