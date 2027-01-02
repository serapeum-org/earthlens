#!/usr/bin/env bash
# Give the project an environment with the released earthlens, but without the extra for ERA5.
set -eu
here="${BASH_SOURCE[0]%[/\\]*}"
cp "$here/../files/basin.geojson" .
uv venv -q .venv
uv pip install -q --no-build --python .venv earthlens
