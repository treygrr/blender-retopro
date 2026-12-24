#!/bin/bash
# build.sh <builddir> [extra cmake args]
set -e
W=/private/tmp/claude-501/s/798345119775/scratchpad/work/build-headless
B=$W/$1; shift
"$W/venv/bin/cmake" -S "$W/src" -B "$B" -G Ninja -DCMAKE_MAKE_PROGRAM="$W/venv/bin/ninja" -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_OSX_DEPLOYMENT_TARGET=11.0 -DAR_SRC=/private/tmp/claude-501/s/798345119775/scratchpad/autoremesher-src \
  -DTBB_SRC="$W/third/onetbb" "$@"
"$W/venv/bin/cmake" --build "$B"
