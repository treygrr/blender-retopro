#!/bin/bash
# usage: build.sh <srcroot> <objdir> <out-binary> <driver.cpp>
set -e
W=/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance
R=$W/$1; O=$W/$2; B=$W/$3; D=$W/$4; mkdir -p $O
F="-std=c++14 -O2 -DNDEBUG -D_USE_MATH_DEFINES -DAUTO_REMESHER_USE_ACCELERATE=1 -fblocks -I$W/shim -I$R/include -I$R/thirdparty/isotropicremesher -I$R/thirdparty/meshoptimizer/src -I/private/tmp/claude-501/s/798345119775/scratchpad/autoremesher-src/thirdparty/eigen -w"
pids=()
for f in $R/src/AutoRemesher/*.cpp $R/thirdparty/isotropicremesher/*.cpp $R/thirdparty/meshoptimizer/src/*.cpp $D; do
  o=$O/$(basename $(dirname $f))_$(basename $f .cpp).o
  if [ ! -f $o ] || [ $f -nt $o ] || [ -n "$(find $R/src/AutoRemesher -name '*.h' -newer $o 2>/dev/null | head -1)" ]; then clang++ $F -c $f -o $o & pids+=($!); fi
done
for p in "${pids[@]}"; do wait $p; done
clang++ -o $B $O/*.o -framework Accelerate
echo built $B
