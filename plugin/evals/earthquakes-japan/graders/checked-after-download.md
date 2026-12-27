---
type: tool_order
before: { tool: Bash, input_match: 'earthlens download fdsn(?!.*--dry-run)' }
after: { tool: Bash, input_match: 'inspect_file\.py.*\.(?:geojson|gpkg)' }
---
