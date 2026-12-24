#!/bin/sh
# Run Blender headless WITHOUT touching the user's real Blender configuration.
# Usage: tools/blender-isolated.sh [blender args...]   e.g.  tools/blender-isolated.sh --python tests/run.py
# All user-resource paths are redirected to an isolated profile directory and
# --factory-startup is always passed, so no user preferences or add-ons load.
BLENDER="${BLENDER:-/Applications/Blender.app/Contents/MacOS/Blender}"
ISO="${RETOPRO_BLENDER_PROFILE:-${TMPDIR:-/tmp}/retopro-blender-profile-$(id -u)}"
mkdir -p "$ISO/resources" "$ISO/config" "$ISO/scripts" "$ISO/extensions"
export BLENDER_USER_RESOURCES="$ISO/resources"
export BLENDER_USER_CONFIG="$ISO/config"
export BLENDER_USER_SCRIPTS="$ISO/scripts"
export BLENDER_USER_EXTENSIONS="$ISO/extensions"
exec "$BLENDER" -b --factory-startup "$@"
