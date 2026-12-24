W=/private/tmp/claude-501/s/798345119775/scratchpad/work/core-pipeline; S=/private/tmp/claude-501/s/798345119775/scratchpad/autoremesher-src
clang++ -std=c++14 -O2 -w -arch arm64 -mmacosx-version-min=13.3 -I$S/thirdparty/tbb/include -I$S/include -I$S/thirdparty/eigen -I$S/thirdparty/isotropicremesher $W/src/engine.cpp $W/obj/core/*.o $W/obj/tbb/*.o -framework Accelerate -o $W/engine
