# SPDX-License-Identifier: MIT
# The forked AutoRemesher core as the static library retopro_core. Include it after deps.cmake.
#
# RETOPRO_CORE_ROOT is the folder with src/, include/ and third_party/isotropicremesher/. By default that is engine/,
# the organic core; "tools/build-engine.sh --core hard" points it to engine/hard, the hard-surface core, and
# "--core-root" to a snapshot or to an archive in engine/variants. Sources are globbed, so a new file in
# src/AutoRemesher needs no change here. Everything else (meshoptimizer, Eigen, oneTBB) is shared: engine/third_party.

set(RETOPRO_CORE_ROOT "" CACHE PATH "Folder with src/, include/ and third_party/isotropicremesher/ (empty: engine/)")
set(_core "${RETOPRO_CORE_ROOT}")
if(NOT _core)
  set(_core "${RETOPRO_ENGINE_DIR}")
endif()
if(NOT EXISTS "${_core}/include/retopro/core_api.h")
  message(FATAL_ERROR "No core in RETOPRO_CORE_ROOT: ${_core}")
endif()
message(STATUS "RetoPro core: ${_core}")
set(RETOPRO_CORE_DIR "${_core}")   # for the including project: cmake/driver takes the core's own dev/core_driver.cpp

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

# --- the stamp ------------------------------------------------------------------------------------------------------
# Every program with the core carries the text "retopro-core-sources:<sha256>" of the sources that it was built from,
# so that tests/run.py can tell whether an engine and a core driver have the same core inside. The hash is made while
# cmake configures, and a change to one of the files configures again. Accelerate and FMA are part of it: they change
# results.
file(GLOB_RECURSE _stamped CONFIGURE_DEPENDS LIST_DIRECTORIES false
  "${_core}/src/*.cpp" "${_core}/src/*.h" "${_core}/include/*.h" "${_core}/include/AutoRemesher/*"
  "${_core}/third_party/isotropicremesher/*.cpp" "${_core}/third_party/isotropicremesher/*.h")
list(FILTER _stamped EXCLUDE REGEX "/\\.[^/]*$")       # .DS_Store
list(SORT _stamped)
set(_stamp "accelerate ${APPLE} ${RETOPRO_ACCELERATE}\n")
if(NOT RETOPRO_FMA)
  string(APPEND _stamp "fma OFF\n")
endif()
foreach(_file IN LISTS _stamped)
  file(SHA256 "${_file}" _hash)
  file(RELATIVE_PATH _name "${_core}" "${_file}")
  string(APPEND _stamp "${_hash} ${_name}\n")
endforeach()
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS ${_stamped})
string(SHA256 RETOPRO_CORE_STAMP "${_stamp}")
configure_file("${CMAKE_CURRENT_LIST_DIR}/core_stamp.cpp.in" "${CMAKE_CURRENT_BINARY_DIR}/core_stamp.cpp" @ONLY)
# Compiled into each program, not into the library, where the linker would leave it out because nothing refers to it.
target_sources(retopro_core INTERFACE "${CMAKE_CURRENT_BINARY_DIR}/core_stamp.cpp")
