#!/usr/bin/env bash
# Put the location file in the empty folder that the case starts in.
set -eu
here="${BASH_SOURCE[0]%[/\\]*}"
cp "$here/../files/basin.geojson" .

# HOME is an empty folder here, so take the login from the real one.
real_home=$(eval echo "~$(id -un)")
cp "$real_home/.cdsapirc" "$HOME/.cdsapirc"
