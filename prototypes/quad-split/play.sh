#!/bin/sh
# Open the split-and-snap playground in Blender WITH a window, away from your real Blender configuration.
# Usage: prototypes/quad-split/play.sh [blender args...]
# The same isolation as tools/blender-isolated.sh (own profile folders, --factory-startup), in a profile of its own
# so that it cannot get in the way of a test run. It only lacks -b, which that script always passes.
HERE="$(cd "$(dirname "$0")" && pwd)"
BLENDER="${BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
ISO="${RETOPRO_PLAY_PROFILE:-${TMPDIR:-/tmp}/retopro-quadsplit-play-$(id -u)}"
mkdir -p "$ISO/resources" "$ISO/config" "$ISO/scripts" "$ISO/extensions"
export BLENDER_USER_RESOURCES="$ISO/resources"
export BLENDER_USER_CONFIG="$ISO/config"
export BLENDER_USER_SCRIPTS="$ISO/scripts"
export BLENDER_USER_EXTENSIONS="$ISO/extensions"
exec "$BLENDER" --factory-startup "$@" --python "$HERE/play_blender.py" -- --demo
