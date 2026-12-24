# SPDX-License-Identifier: MIT
# The retopro-engine executable. Build it with tools/build-engine.sh.
cmake_minimum_required(VERSION 3.20)
set(CMAKE_OSX_DEPLOYMENT_TARGET "11.0" CACHE STRING "Oldest macOS that can run the engine")
project(retopro_engine LANGUAGES C CXX)

include(cmake/deps.cmake)
include(cmake/core.cmake)

file(GLOB RETOPRO_CLI_SOURCES CONFIGURE_DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/cli/*.cpp")
add_executable(retopro-engine ${RETOPRO_CLI_SOURCES})
set_target_properties(retopro-engine PROPERTIES CXX_STANDARD 17)
target_link_libraries(retopro-engine PRIVATE retopro_core)
if(NOT MSVC)
  target_compile_options(retopro-engine PRIVATE -Wall -Wextra)
endif()
retopro_finish(retopro-engine)
