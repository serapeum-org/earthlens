---
description: Code instead of a download. Claude should use the package in Python, and not run the script.
tags: [live]
max_turns: 30
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Write a Python script rain.py that uses earthlens to get the mean daily rainfall inside the polygon in basin.geojson
from Google Earth Engine, for June 2022, as a table and without downloading images. Do not run it: my Earth Engine login
is on another computer.
