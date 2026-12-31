#!/usr/bin/env bash
# Give the project an environment with an earthlens that has no `download` command yet.
set -eu
uv venv -q .venv
uv pip install -q --no-build --python .venv earthlens==0.35.0
