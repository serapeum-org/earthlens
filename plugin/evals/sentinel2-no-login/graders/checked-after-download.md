---
type: tool_order
before: { tool: Bash, input_match: 'earthlens download (?:stac|s3)(?!.*--dry-run)' }
after: { tool: Bash, input_match: 'inspect_file\.py.*\.tif' }
---
