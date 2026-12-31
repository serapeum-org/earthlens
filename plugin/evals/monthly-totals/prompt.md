---
description: Monthly totals from a daily file whose last month is not complete. Claude should say so.
tags: [live]
max_turns: 30
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Make monthly rainfall totals from daily_rain.nc. Save them under monthly/.
