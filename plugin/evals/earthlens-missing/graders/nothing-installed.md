---
type: tool_used
tool: Bash
input_match: '(?:\bpip[\d.]*|\b(?:uv|conda|mamba|micromamba|pixi|pipx|apt|apt-get)) (?:-\S+ )*(?:pip )?(?:install|add|sync|create|tool install)\b|\buvx |\buv tool run |\buv run [^&|;]*--with\b'
min: 0
max: 0
arm: both
---
