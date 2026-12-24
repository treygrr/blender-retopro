#!/bin/bash
# rebuilds proto/src from the pristine copy, then applies guides + patch
set -e
cd /private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance
rm -rf proto/src/AutoRemesher proto_new; mkdir -p proto/src; cp -R base/src/AutoRemesher proto/src/
cp guides_src/guides.h guides_src/guides.cpp proto/src/AutoRemesher/
printf '#include "../../src/AutoRemesher/guides.h"\n' > proto/include/AutoRemesher/Guides
/Applications/Blender.app/Contents/Resources/5.3/python/bin/python3.13 -I patch.py
./build.sh proto obj_proto ar_proto driver.cpp
