# SPDX-License-Identifier: MIT
# The forked AutoRemesher core as the static library retopro_core. Include it after deps.cmake.
#
# RETOPRO_CORE_ROOT is the folder with src/, include/ and third_party/isotropicremesher/. By default that is engine/;
# "tools/build-engine.sh --core-root" points it to a snapshot instead. Sources are globbed, so a new file in
# src/AutoRemesher needs no change here.

set(RETOPRO_CORE_ROOT "" CACHE PATH "Folder with src/, include/ and third_party/isotropicremesher/ (empty: engine/)")
set(_core "${RETOPRO_CORE_ROOT}")
if(NOT _core)
  set(_core "${RETOPRO_ENGINE_DIR}")
endif()
if(NOT EXISTS "${_core}/include/retopro/core_api.h")
  message(FATAL_ERROR "No core in RETOPRO_CORE_ROOT: ${_core}")
endif()
message(STATUS "RetoPro core: ${_core}")

file(GLOB RETOPRO_CORE_SOURCES CONFIGURE_DEPENDS
  "${_core}/src/AutoRemesher/*.cpp" "${_core}/third_party/isotropicremesher/*.cpp")
add_library(retopro_core STATIC ${RETOPRO_CORE_SOURCES}
  "${RETOPRO_THIRD_PARTY}/meshoptimizer/src/simplifier.cpp"
  "${RETOPRO_THIRD_PARTY}/meshoptimizer/src/indexgenerator.cpp")
set_target_properties(retopro_core PROPERTIES CXX_STANDARD 14)
target_include_directories(retopro_core PUBLIC "${_core}/include")
# Eigen is public because upstream's Vector3 includes Vector2, which includes Eigen/Dense.
target_include_directories(retopro_core SYSTEM PUBLIC "${RETOPRO_THIRD_PARTY}/eigen")
target_include_directories(retopro_core SYSTEM PRIVATE "${_core}/third_party/isotropicremesher")
target_link_libraries(retopro_core PRIVATE retopro_deps PUBLIC retopro_settings)
retopro_finish(retopro_core)
