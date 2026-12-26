#!/bin/bash
# Copies the main bench's app code and built assets for packaging. Only reads the bench.
# usage: export_apps.sh <bench> <output folder> app [app ...]
set -eo pipefail
bench=$1; out=$2; shift 2
mkdir -p "$out/pyprojects"
(cd "$bench" && { env/bin/python -m pip freeze 2>/dev/null || uv pip freeze -p env/bin/python; }) > "$out/freeze.txt"
for a in "$@"; do mkdir -p "$out/pyprojects/$a"; cp "$bench/apps/$a/pyproject.toml" "$out/pyprojects/$a/"; done
# -h stores what links point to: Windows accounts may not create links.
tar -C "$bench" -czhf "$out/apps.tar.gz.part" --warning=no-file-changed --exclude=node_modules --exclude=.git --exclude=__pycache__ \
  --exclude='*.map' --exclude='.github' --exclude='cypress' $(for a in "$@"; do echo "apps/$a"; done)
mv "$out/apps.tar.gz.part" "$out/apps.tar.gz"
cp "$bench/sites/assets/assets.json" "$bench/sites/assets/assets-rtl.json" "$out/" 2>/dev/null || true
[ -d "$bench/sites/assets/locale" ] && tar -C "$bench/sites/assets" -czf "$out/locale.tar.gz" locale
ls -la "$out"; ls -la "$bench/sites/assets"
