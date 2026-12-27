---
description: A small Earth Engine request with a working login.
tags: [live-key]
max_turns: 40
timeout_seconds: 900
allowed_tools: [Read, Glob, Grep, Skill, Write, Bash]
---

Get me the Sentinel-2 red band from Google Earth Engine for the box -75.25,4.40,-75.20,4.45, 18 January 2022. Save it
under data/. My login is in the variables EVAL_GEE_SERVICE_ACCOUNT and EVAL_GEE_SERVICE_KEY. Give them to earthlens as
GEE_SERVICE_ACCOUNT and GEE_SERVICE_KEY, without showing them.
