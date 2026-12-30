#!/usr/bin/env bash
# Put 71 days of rain, from 1 June to 10 August 2022, in the empty folder that the case starts in.
set -eu
here="${BASH_SOURCE[0]%[/\\]*}"
cp "$here/../files/daily_rain.nc" .
