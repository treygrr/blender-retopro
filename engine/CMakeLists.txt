# SPDX-License-Identifier: MIT
# The engine executable: the wrapper in cli/ around one of the two guides cores. Build it with tools/build-engine.sh.
#
#   RETOPRO_CORE_ROOT     folder of the core (cmake/core.cmake). Empty: engine/, the organic core. engine/hard is the
#                         hard-surface core.
#   RETOPRO_CORE_NAME     what the program answers as "core" (ENGINE_CONTRACT section 6.1): organic, hard or custom.
#                         Empty: organic for the core in engine/, custom for any other RETOPRO_CORE_ROOT.
#   RETOPRO_ENGINE_NAME   file name of the program without extension: retopro-engine or retopro-engine-hard.
cmake_minimum_required(VERSION 3.20)
set(CMAKE_OSX_DEPLOYMENT_TARGET "11.0" CACHE STRING "Oldest macOS that can run the engine")
project(retopro_engine LANGUAGES C CXX)

include(cmake/deps.cmake)
include(cmake/core.cmake)

set(RETOPRO_CORE_NAME "" CACHE STRING "Name of the core in --version: organic, hard or custom (empty: by RETOPRO_CORE_ROOT)")
set(RETOPRO_ENGINE_NAME "retopro-engine" CACHE STRING "File name of the program, without extension")
set(_core_name "${RETOPRO_CORE_NAME}")
if(NOT _core_name)
  if(RETOPRO_CORE_ROOT)
    set(_core_name "custom")
  else()
    set(_core_name "organic")
  endif()
endif()
if(NOT _core_name MATCHES "^(organic|hard|custom)$")
  message(FATAL_ERROR "RETOPRO_CORE_NAME must be organic, hard or custom, not '${_core_name}'")
endif()
if(NOT RETOPRO_ENGINE_NAME MATCHES "^[A-Za-z0-9_-]+$")
  message(FATAL_ERROR "RETOPRO_ENGINE_NAME is not a file name: '${RETOPRO_ENGINE_NAME}'")
endif()
message(STATUS "RetoPro engine: ${RETOPRO_ENGINE_NAME}, core name ${_core_name}")

file(GLOB RETOPRO_CLI_SOURCES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/cli/*.cpp")
add_executable(retopro-engine ${RETOPRO_CLI_SOURCES})
set_target_properties(retopro-engine PROPERTIES CXX_STANDARD 17 OUTPUT_NAME "${RETOPRO_ENGINE_NAME}")
target_compile_definitions(retopro-engine PRIVATE "RETOPRO_CORE_NAME=\"${_core_name}\"")
target_link_libraries(retopro-engine PRIVATE retopro_core)
if(NOT MSVC)
  target_compile_options(retopro-engine PRIVATE -Wall -Wextra)
endif()
retopro_finish(retopro-engine)
