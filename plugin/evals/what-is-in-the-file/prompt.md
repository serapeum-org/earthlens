---
description: A file that the user already has. Claude should check it and not start a download.
tags: [live]
max_turns: 30
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

What is in daily_rain.nc, and are the values plausible?
