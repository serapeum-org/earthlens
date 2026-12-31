---
description: Claude knows a public service for species. It should start the skill and not write its own request.
tags: [chat]
max_turns: 15
allowed_tools: [Read, Glob, Grep, Skill]
disallowed_tools: [Agent]
---

Get me sightings of jaguars inside basin.geojson, 2015 to 2020.
