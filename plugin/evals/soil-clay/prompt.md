---
description: Soil data whose files hold whole numbers that have to be divided by 10. Claude should say so.
tags: [live]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Get me the clay content of the top 5 cm of the soil for the box 5.6,51.9,5.8,52.1. Save it under data/.
