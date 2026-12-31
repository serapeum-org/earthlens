---
description: Claude knows a public service for roads. It should start the skill and not write its own request.
tags: [chat]
max_turns: 15
allowed_tools: [Read, Glob, Grep, Skill]
disallowed_tools: [Agent]
---

Get me the road network in the box 4.88,52.36,4.90,52.38.
