# SPDX-License-Identifier: MIT
# The core without the command-line wrapper, for work on the core itself.
# Build it with "tools/build-engine.sh --target driver".
cmake_minimum_required(VERSION 3.20)
set(CMAKE_OSX_DEPLOYMENT_TARGET "11.0" CACHE STRING "Oldest macOS that can run the driver")
project(retopro_core_driver LANGUAGES C CXX)

include(../cmake/deps.cmake)
include(../cmake/core.cmake)

add_executable(core_driver core_driver.cpp)
set_target_properties(core_driver PROPERTIES CXX_STANDARD 17)
target_link_libraries(core_driver PRIVATE retopro_core)
retopro_finish(core_driver)
