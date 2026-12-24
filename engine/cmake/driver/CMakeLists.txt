# SPDX-License-Identifier: MIT
# The core driver of any core: <core>/dev/core_driver.cpp linked with that core, without the command-line wrapper.
# Build it with "tools/build-engine.sh --target driver [--core organic|hard | --core-root DIR]".
#
#   RETOPRO_CORE_ROOT     folder of the core (../core.cmake). A core without dev/core_driver.cpp, such as
#                         engine/build/core_snapshot, gets the driver of engine/dev.
#   RETOPRO_DRIVER_NAME   file name of the program without extension: core_driver or core_driver-hard.
#
# engine/dev/CMakeLists.txt builds the same program for the organic core on its own; this project exists because the
# hard-surface core (engine/hard) has no cmake/ folder beside its dev/.
cmake_minimum_required(VERSION 3.20)
set(CMAKE_OSX_DEPLOYMENT_TARGET "11.0" CACHE STRING "Oldest macOS that can run the driver")
project(retopro_core_driver LANGUAGES C CXX)

include(../deps.cmake)
include(../core.cmake)

set(RETOPRO_DRIVER_NAME "core_driver" CACHE STRING "File name of the driver, without extension")
if(NOT RETOPRO_DRIVER_NAME MATCHES "^[A-Za-z0-9_-]+$")
  message(FATAL_ERROR "RETOPRO_DRIVER_NAME is not a file name: '${RETOPRO_DRIVER_NAME}'")
endif()
set(_driver "${RETOPRO_CORE_DIR}/dev/core_driver.cpp")
if(NOT EXISTS "${_driver}")
  set(_driver "${RETOPRO_ENGINE_DIR}/dev/core_driver.cpp")
endif()
message(STATUS "RetoPro driver: ${RETOPRO_DRIVER_NAME} from ${_driver}")

add_executable(core_driver "${_driver}")
set_target_properties(core_driver PROPERTIES CXX_STANDARD 17 OUTPUT_NAME "${RETOPRO_DRIVER_NAME}")
target_link_libraries(core_driver PRIVATE retopro_core)
retopro_finish(core_driver)
