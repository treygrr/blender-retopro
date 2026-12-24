#!/bin/bash
# bench.sh <engine> <tag> name:quads...
W=/private/tmp/claude-501/s/798345119775/scratchpad/work/build-headless; E=$1; T=$2; shift 2
for x in "$@"; do n=${x%%:*}; q=${x##*:}
 /usr/bin/time -l "$E" $W/data/$n.obj $W/out/${n}_${q}_$T.obj --quads $q > $W/out/${n}_${q}_$T.log 2>$W/out/${n}_${q}_$T.err; rc=$?
 echo "$n q=$q $T rc=$rc $(grep RESULT $W/out/${n}_${q}_$T.log) | $(awk '/real/{print "wall="$1" user="$3} /peak memory/{print "footprint_mb="$1/1048576}' $W/out/${n}_${q}_$T.err | xargs)"
done
