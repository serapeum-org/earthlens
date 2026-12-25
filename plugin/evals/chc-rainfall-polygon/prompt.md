---
description: A complete request for open data. Claude should download it, check it and report.
tags: [live]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Get me daily CHIRPS rainfall for basin.geojson, 1 to 2 June 2022. Save it under data/.
