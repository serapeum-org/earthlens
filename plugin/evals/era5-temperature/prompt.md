---
description: ERA5 with a working login. Claude should say that the file has four times a day.
tags: [live-key]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Get me ERA5-Land 2 m temperature for basin.geojson, 1 June 2022. Save it under data/.
