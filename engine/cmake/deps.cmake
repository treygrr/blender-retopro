# SPDX-License-Identifier: MIT
# Compiler settings and third-party code shared by engine/CMakeLists.txt and engine/dev/CMakeLists.txt.
# Include it right after project(). It defines:
#   retopro_settings   interface target with the flags that every target of ours uses
#   retopro_deps       interface target with meshoptimizer, oneTBB and, on macOS, Accelerate
#   retopro_finish(<target>)   LTO, dead-code stripping, static runtimes, stack size and the output folder
#
# What each system gets is explained in docs/BUILDING.md.

get_filename_component(RETOPRO_ENGINE_DIR "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)
set(RETOPRO_THIRD_PARTY "${RETOPRO_ENGINE_DIR}/third_party")

option(RETOPRO_ACCELERATE "Use Apple's Accelerate for the sparse solves (macOS only)" ON)
option(RETOPRO_FMA "Let the compiler fuse a*b+c into one rounding where the processor always can (arm64)" ON)
option(RETOPRO_LTO "Link-time optimisation in Release builds" ON)
set(RETOPRO_BIN_DIR "${CMAKE_BINARY_DIR}" CACHE PATH "Folder that receives the executables")

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_POSITION_INDEPENDENT_CODE ON)
set(CMAKE_C_VISIBILITY_PRESET hidden)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)
set(CMAKE_VISIBILITY_INLINES_HIDDEN ON)
if(MSVC)
  # No Visual C++ runtime to install. Must be set before any target exists, oneTBB included.
  set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")
endif()

# --- oneTBB, static -------------------------------------------------------------------------------------------------
set(BUILD_SHARED_LIBS OFF)
set(TBB_TEST OFF CACHE BOOL "" FORCE)
set(TBB_EXAMPLES OFF CACHE BOOL "" FORCE)
set(TBB_STRICT OFF CACHE BOOL "" FORCE)
set(TBB_INSTALL OFF CACHE BOOL "" FORCE)
set(TBB_ENABLE_IPO OFF CACHE BOOL "" FORCE)
set(TBB_DISABLE_HWLOC_AUTOMATIC_SEARCH ON CACHE BOOL "" FORCE)
set(TBBMALLOC_BUILD OFF CACHE BOOL "" FORCE)
set(TCM_BUILD OFF CACHE BOOL "" FORCE)
set(TBB_VERIFY_DEPENDENCY_SIGNATURE OFF CACHE BOOL "" FORCE)
add_subdirectory("${RETOPRO_THIRD_PARTY}/onetbb" "${CMAKE_BINARY_DIR}/onetbb" EXCLUDE_FROM_ALL)

# --- flags ----------------------------------------------------------------------------------------------------------
set(RETOPRO_LINUX OFF)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
  set(RETOPRO_LINUX ON)
endif()
add_library(retopro_settings INTERFACE)
target_compile_definitions(retopro_settings INTERFACE _USE_MATH_DEFINES NOMINMAX $<$<CONFIG:Release>:NDEBUG>)
if(MSVC)
  # /fp:precise, unlike upstream's /fp:fast, keeps the finiteness checks reliable.
  target_compile_options(retopro_settings INTERFACE /bigobj /fp:precise /utf-8)
  target_compile_definitions(retopro_settings INTERFACE _CRT_SECURE_NO_WARNINGS)   # getenv() and friends are fine
else()
  target_compile_options(retopro_settings INTERFACE $<$<CONFIG:Release>:-O3 -funroll-loops>)
  if(NOT RETOPRO_FMA)
    # Clang and GCC fuse by default. x86-64 builds of ours cannot, so an arm64 Mac makes other meshes than all of them.
    # This gives it their rounding: docs/BUILDING.md, "Rounding".
    target_compile_options(retopro_settings INTERFACE -ffp-contract=off)
  endif()
  if(RETOPRO_LINUX)
    target_compile_options(retopro_settings INTERFACE -ffunction-sections -fdata-sections)
    if(CMAKE_SYSTEM_PROCESSOR MATCHES "^(x86_64|AMD64|amd64)$")
      # SSE4.2, which Blender itself needs. It has no FMA, so every x86-64 machine computes the same numbers.
      target_compile_options(retopro_settings INTERFACE -march=x86-64-v2)
    endif()
  endif()
endif()

# --- libraries ------------------------------------------------------------------------------------------------------
add_library(retopro_deps INTERFACE)
target_include_directories(retopro_deps SYSTEM INTERFACE "${RETOPRO_THIRD_PARTY}/meshoptimizer/src")
target_link_libraries(retopro_deps INTERFACE TBB::tbb)
if(APPLE AND RETOPRO_ACCELERATE)
  target_compile_definitions(retopro_deps INTERFACE AUTO_REMESHER_USE_ACCELERATE=1)
  target_link_libraries(retopro_deps INTERFACE "-framework Accelerate")
endif()

# --- LTO and output -------------------------------------------------------------------------------------------------
set(RETOPRO_LTO_OK OFF)
if(RETOPRO_LTO)
  include(CheckIPOSupported)
  check_ipo_supported(RESULT RETOPRO_LTO_OK OUTPUT RETOPRO_LTO_WHY LANGUAGES CXX)
  if(NOT RETOPRO_LTO_OK)
    message(STATUS "LTO is off: ${RETOPRO_LTO_WHY}")
  endif()
endif()

function(retopro_finish target)
  if(RETOPRO_LTO_OK)
    set_property(TARGET ${target} PROPERTY INTERPROCEDURAL_OPTIMIZATION_RELEASE ON)
  endif()
  get_target_property(type ${target} TYPE)
  if(type STREQUAL "EXECUTABLE")
    # The generator expression stops multi-configuration generators from adding a Release/ folder.
    set_target_properties(${target} PROPERTIES RUNTIME_OUTPUT_DIRECTORY "${RETOPRO_BIN_DIR}$<0:>")
    if(APPLE)
      target_link_options(${target} PRIVATE -Wl,-dead_strip)
    elseif(RETOPRO_LINUX)
      # Only glibc is taken from the system: its own libstdc++ may be older than ours.
      target_link_options(${target} PRIVATE -static-libstdc++ -static-libgcc -Wl,--gc-sections $<$<CONFIG:Release>:-s>)
    elseif(MSVC)
      # The main thread gets 8 MB of stack, as on macOS and Linux, instead of 1 MB.
      target_link_options(${target} PRIVATE /STACK:8388608)
    endif()
  endif()
endfunction()
