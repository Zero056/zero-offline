#!/bin/bash
# Prepares the program folder of one bench. Run in Git Bash on Windows.
# usage: prepare.sh <build folder> <WSL bench path> <python version+release> <python sha256> app [app ...]
# Expects mariadb/ and redis/ of build/stage to be there (same for every Frappe version).
set -eo pipefail
here=$(cd "$(dirname "$0")" && pwd); b="$here/$1"; bench=$2; py=$3; sum=$4; shift 4
mkdir -p "$b/downloads" "$b/stage/bench"
win() { cygpath -m "$1"; }; wslp() { MSYS_NO_PATHCONV=1 wsl -d Ubuntu-22.04 -- wslpath -a "$(win "$1")"; }
MSYS_NO_PATHCONV=1 wsl -d Ubuntu-22.04 -- bash "$(wslp "$here/export_apps.sh")" "$bench" "$(wslp "$b")" "$@" >/dev/null & export=$!
[ -s "$b/downloads/python.tar.gz" ] || curl -sSfL -o "$b/downloads/python.tar.gz" "https://github.com/astral-sh/python-build-standalone/releases/download/${py#*+}/cpython-${py/+/%2B}-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
echo "$sum  $b/downloads/python.tar.gz" | sha256sum -c --quiet
tar -C "$b/stage" -xzf "$b/downloads/python.tar.gz"
[ -d "$b/stage/mariadb" ] || cp -r "$here/build/stage/mariadb" "$here/build/stage/redis" "$b/stage/"
wait $export
tar -C "$b/stage/bench" -xzf "$b/apps.tar.gz"; cp "$b"/assets*.json "$b/stage/bench/"; [ -f "$b/locale.tar.gz" ] && tar -C "$b/stage/bench" -xzf "$b/locale.tar.gz"
printf '%s\n' "$@" offline_sync > "$b/stage/bench/apps.txt"
python "$here/requirements.py" "$(win "$b/pyprojects")" "$(win "$b/freeze.txt")" "$@" > "$b/requirements.txt"
wc -l "$b/requirements.txt"
