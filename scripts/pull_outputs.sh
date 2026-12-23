#!/usr/bin/env bash
# Copy a run folder off the GPU machine with every file (videos, images, logs) and check it (D59).
#
#   scripts/pull_outputs.sh <user@host> <remote folder> <local folder>
#
# The remote machine lists every file under the folder with its SHA-256 (nothing is written
# there); rsync copies the folder; then every local file is checked against that list, which is
# kept as SHA256SUMS in the local folder. Nothing is deleted anywhere: after a clean check the
# remote folder may be deleted by hand (D54). Run it again to add what is new.
set -euo pipefail

if [ $# -ne 3 ]; then
  echo "usage: $0 <user@host> <remote folder> <local folder>" >&2
  exit 2
fi
host=$1 remote=${2%/} local=${3%/}
# ssh and rsync pass the remote folder through the remote shell: allow only plain path characters.
if ! [[ $remote =~ ^[A-Za-z0-9._/-]+$ ]]; then
  echo "remote folder must use only letters, digits and . _ / -: $remote" >&2
  exit 2
fi

mkdir -p "$local"
ssh -o BatchMode=yes "$host" bash -s -- "$remote" > "$local/SHA256SUMS.new" <<'REMOTE'
set -euo pipefail
cd "$1"
find . -type f ! -name SHA256SUMS ! -name episodes.lock -print0 | sort -z | xargs -0 -r sha256sum
REMOTE
if ! [ -s "$local/SHA256SUMS.new" ]; then
  rm -f "$local/SHA256SUMS.new"
  echo "remote folder $remote lists no files: nothing to copy or check" >&2
  exit 1
fi
mv "$local/SHA256SUMS.new" "$local/SHA256SUMS"
echo "remote: $(wc -l < "$local/SHA256SUMS") files listed"

rsync -a --exclude episodes.lock --exclude SHA256SUMS -e "ssh -o BatchMode=yes" \
  "$host:$remote/" "$local/"

cd "$local"
if command -v sha256sum > /dev/null; then
  sha256sum --quiet --strict -c SHA256SUMS
else
  shasum -a 256 --quiet --strict -c SHA256SUMS
fi
echo "local: all $(wc -l < SHA256SUMS) files match in $local"
