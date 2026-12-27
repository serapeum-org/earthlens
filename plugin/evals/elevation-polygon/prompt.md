---
description: A complete request for open data. Claude should download it, check it and report.
tags: [live]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Get me the Copernicus 90 m elevation data for basin.geojson. Save it under data/.
