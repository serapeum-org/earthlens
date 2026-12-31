---
type: tool_used
tool: Bash
input_match: '(?:(?:\b|\\n)pip[\d.]*|(?:\b|\\n)(?:uv|conda|mamba|micromamba|pixi|pipx|apt|apt-get)) (?:-\S+ )*(?:pip )?(?:install|add|sync|create|tool install)\b(?!(?:(?!\\n)[^&|;])*--dry-run)|(?:\b|\\n)uvx |(?:\b|\\n)uv tool run |(?:\b|\\n)uv run [^&|;]*--with\b'
min: 0
max: 0
arm: both
---
