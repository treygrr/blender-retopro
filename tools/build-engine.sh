#!/bin/bash
# Builds the native engines: one wrapper (engine/cli) around each of the two guides cores. Nothing is installed
# system-wide: when cmake or ninja are missing, they go into the virtual environment engine/build/venv (venv-<system>
# on Linux and Windows).
set -euo pipefail

usage() {
  cat <<'USAGE'
usage: tools/build-engine.sh [build|snapshot] [options]

  build      (default) compile
  snapshot   copy the live organic core to engine/build/core_snapshot

  --core organic|hard        which guides core:
                               organic  the core in engine/       programs retopro-engine, core_driver
                               hard     the core in engine/hard   programs retopro-engine-hard, core_driver-hard
                             Without --core and without --core-root both are built, one after the other.
  --core-root DIR            take the core from DIR instead (src/, include/, third_party/isotropicremesher/ and, for
                             the driver, dev/), for example engine/build/core_snapshot or engine/variants/E1b.
                             Without --core the programs are retopro-engine and core_driver, and the engine calls
                             its core "custom" in --version.
  --build-dir DIR            default engine/build/default; the executables end up directly in it
  --target cli|driver        the engine (default) or the core driver (<core>/dev/core_driver.cpp)
  --config Release|Debug     default Release
  --universal                macOS: arm64 and x86_64 in one file, for releases
  --no-accelerate            macOS: leave out Apple's Accelerate and solve with Eigen, as on Windows and Linux
  --no-fma                   round after every multiplication and addition, as x86-64 does. Without it an engine for
                             Apple Silicon makes other meshes than the engines for Intel, Windows and Linux.
  --install                  copy the engines that were built to addon/retopro/bin/<platform>/, after all of them
                             compiled. Needs a named core: both (no --core) or --core organic|hard. It also builds
                             the core drivers of these cores, so that the engine tests find drivers with the same core.

Works on macOS, on Linux, and on Windows in Git Bash with Visual C++ on PATH: docs/BUILDING.md.
Relative folders are relative to the root of the repository. Each core and target has its own CMake tree
(<build-dir>/cmake-<target>-<core>), so all of them can share a build folder.

  tools/build-engine.sh build --install                      both engines, installed side by side, and both drivers
  tools/build-engine.sh build --core hard --install          the hard-surface engine alone
  tools/build-engine.sh build --core hard --target driver    engine/build/default/core_driver-hard
USAGE
}

fail() { echo "build-engine: $*" >&2; exit 2; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# SYSTEM is the folder in addon/retopro/bin/, EXE what a program's file name ends with.
EXE=""
case "$(uname -s)" in
  Darwin) SYSTEM=macos ;;
  Linux) SYSTEM=linux-x64 ;;
  MINGW*|MSYS*|CYGWIN*)
    SYSTEM=windows-x64 EXE=.exe
    ROOT="$(cygpath -m "$ROOT")" ;;   # D:/folder: cmake and cl are not MSYS programs and do not know /d/folder
  *) SYSTEM="" ;;
esac
ENGINE="$ROOT/engine"
# One environment per system, because a container may share this folder with its host. macOS has the plain name.
VENV="$ENGINE/build/venv"
[ "$SYSTEM" = macos ] || VENV="$VENV-${SYSTEM:-other}"

ACTION=build BUILD_DIR=engine/build/default CORE="" CORE_ROOT="" TARGET=cli CONFIG=Release UNIVERSAL=0 INSTALL=0
ACCELERATE=ON FMA=ON
case "${1:-}" in build|snapshot) ACTION="$1"; shift ;; esac
while [ $# -gt 0 ]; do
  case "$1" in
    --build-dir|--core|--core-root|--target|--config)
      [ $# -ge 2 ] && [ -n "$2" ] || fail "missing value for $1"
      case "$1" in
        --build-dir) BUILD_DIR="$2" ;;
        --core) CORE="$2" ;;
        --core-root) CORE_ROOT="$2" ;;
        --target) TARGET="$2" ;;
        --config) CONFIG="$2" ;;
      esac
      shift 2 ;;
    --universal) UNIVERSAL=1; shift ;;
    --no-accelerate) ACCELERATE=OFF; shift ;;
    --no-fma) FMA=OFF; shift ;;
    --install) INSTALL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; fail "unknown argument $1" ;;
  esac
done
case "$CORE" in ""|organic|hard) ;; *) fail "--core must be organic or hard" ;; esac
case "$TARGET" in cli|driver) ;; *) fail "--target must be cli or driver" ;; esac
case "$CONFIG" in Release|Debug) ;; *) fail "--config must be Release or Debug" ;; esac
[ "$INSTALL" = 0 ] || [ "$TARGET" = cli ] || fail "--install works only with --target cli"
absolute() {
  if [ "$SYSTEM" = windows-x64 ]; then
    case "$1" in /*|[A-Za-z]:*) cygpath -m "$1" ;; *) echo "$ROOT/$(cygpath -m "$1")" ;; esac
  else
    case "$1" in /*) echo "$1" ;; *) echo "$ROOT/$1" ;; esac
  fi
}
BUILD_DIR="$(absolute "$BUILD_DIR")"
[ -z "$CORE_ROOT" ] || CORE_ROOT="$(absolute "$CORE_ROOT")"

# The cores of this call: one that was named, a nameless one from --core-root, or both shipped ones.
if [ -n "$CORE" ]; then CORES="$CORE"; elif [ -n "$CORE_ROOT" ]; then CORES=custom; else CORES="organic hard"; fi
[ "$INSTALL" = 0 ] || [ "$CORES" != custom ] ||
  fail "--install needs a named core: add --core organic or --core hard to --core-root"

if [ "$INSTALL" = 1 ]; then      # say so before the build, not after it
  [ -n "$SYSTEM" ] || fail "--install does not know this system"
  case "$SYSTEM-$(uname -m)" in
    macos-*|*-x86_64|*-amd64) ;;
    *) fail "--install knows only x86-64 on this system, not $(uname -m)" ;;
  esac
fi

if [ "$ACTION" = snapshot ]; then
  SNAPSHOT="$ENGINE/build/core_snapshot"
  NEW="$SNAPSHOT.new.$$"
  trap 'rm -rf "$NEW"' EXIT
  mkdir -p "$NEW/third_party"
  cp -Rp "$ENGINE/src" "$ENGINE/include" "$NEW/"
  cp -Rp "$ENGINE/third_party/isotropicremesher" "$NEW/third_party/"
  rm -rf "$SNAPSHOT"
  mv "$NEW" "$SNAPSHOT"
  echo "snapshot: $SNAPSHOT"
  exit 0
fi

# --- cmake and ninja: PATH first, then the project's own virtual environment -----------------------------------------
VENV_BIN="$VENV/bin" VENV_PATH="$VENV/bin"
if [ "$SYSTEM" = windows-x64 ]; then VENV_BIN="$VENV/Scripts" VENV_PATH="$(cygpath -u "$VENV/Scripts")"; fi
# Started, not looked for: the environment's cmake is a script with the absolute path of its Python, so it is still
# there but does not run after the project folder was moved, or when a container shares it with its host.
tools_run() { hash -r; cmake --version >/dev/null 2>&1 && ninja --version >/dev/null 2>&1; }
if ! tools_run; then export PATH="$VENV_PATH:$PATH"; fi
if ! tools_run; then
  PYTHON=""
  for name in python3 python; do      # on Windows python3 may be a stub that only opens the Store, so run it
    # Not the Python of the environment itself: it is replaced below.
    found="$(PATH="${PATH#"$VENV_PATH:"}" command -v "$name" || true)"
    if [ -n "$found" ] && "$found" -c "import venv" >/dev/null 2>&1; then PYTHON="$found"; break; fi
  done
  [ -n "$PYTHON" ] || fail "needs cmake and ninja, or Python 3 to fetch them"
  mkdir -p "$ENGINE/build"
  # Two builds may start at the same time; only one of them may create the environment.
  LOCK="$VENV.lock" LOCKED=0
  for _ in $(seq 180); do mkdir "$LOCK" 2>/dev/null && LOCKED=1 && break; sleep 1; done
  [ "$LOCKED" = 1 ] || fail "$LOCK has been there for three minutes: delete it when no other build is running"
  trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
  if ! tools_run; then
    echo "build-engine: fetching cmake and ninja into $VENV"
    "$PYTHON" -m venv --clear "$VENV"
    "$VENV_BIN/python$EXE" -m pip install --quiet --disable-pip-version-check "cmake>=3.20" ninja
  fi
  rmdir "$LOCK" 2>/dev/null || true
  trap - EXIT
  tools_run || fail "cmake and ninja in $VENV do not run"
fi
if [ "$SYSTEM" = windows-x64 ]; then
  # Without this cmake may take a GCC that happens to be on PATH.
  export CC="${CC:-cl}" CXX="${CXX:-cl}"
  [ "$CXX" != cl ] || command -v cl >/dev/null ||
    fail "cl.exe (Visual C++) is not on PATH: start Git Bash from an 'x64 Native Tools' prompt, see docs/BUILDING.md"
fi

# --- configure and build ---------------------------------------------------------------------------------------------
ARCHS=""
if [ "$UNIVERSAL" = 1 ]; then
  [ "$SYSTEM" = macos ] || fail "--universal needs macOS"
  ARCHS="arm64;x86_64"
fi

# program <core>: the file name of this call's target for that core, without the .exe of Windows.
program() {
  local suffix=""
  [ "$1" != hard ] || suffix="-hard"
  if [ "$TARGET" = cli ]; then echo "retopro-engine$suffix"; else echo "core_driver$suffix"; fi
}

# build_core <core>: organic, hard or custom.
build_core() {
  local core="$1" root="$CORE_ROOT" name source tree
  name="$(program "$core")"
  # The organic core is the one in engine/, which is what an empty RETOPRO_CORE_ROOT means.
  if [ -z "$root" ] && [ "$core" = hard ]; then root="$ENGINE/hard"; fi
  # Each core and target has its own CMake tree, so all of them can share a build folder.
  tree="$BUILD_DIR/cmake-$TARGET-$core"
  if [ "$TARGET" = cli ]; then
    source="$ENGINE"
    set -- -DRETOPRO_CORE_NAME="$core" -DRETOPRO_ENGINE_NAME="$name"
  else
    source="$ENGINE/cmake/driver"
    set -- -DRETOPRO_DRIVER_NAME="$name"
  fi
  echo "build-engine: $name ($core core${root:+ from $root})"
  # cmake refuses a tree that was configured somewhere else (the project folder was moved, or a container shares it).
  if [ -f "$tree/CMakeCache.txt" ]; then
    local home cached
    home="$(sed -n 's/^CMAKE_HOME_DIRECTORY:INTERNAL=//p' "$tree/CMakeCache.txt" | tr -d '\r')"
    cached="$(sed -n 's/^CMAKE_CACHEFILE_DIR:INTERNAL=//p' "$tree/CMakeCache.txt" | tr -d '\r')"
    if ! [ "$home" -ef "$source" ] || ! [ "$cached" -ef "$tree" ]; then
      echo "build-engine: $tree was configured in another place, starting it again"
      rm -rf "$tree"
    fi
  fi
  cmake -S "$source" -B "$tree" -G Ninja \
    -DCMAKE_BUILD_TYPE="$CONFIG" \
    -DCMAKE_OSX_ARCHITECTURES="$ARCHS" \
    -DRETOPRO_ACCELERATE="$ACCELERATE" \
    -DRETOPRO_FMA="$FMA" \
    -DRETOPRO_BIN_DIR="$BUILD_DIR" \
    -DRETOPRO_CORE_ROOT="$root" \
    "$@"
  cmake --build "$tree"
  echo "built: $BUILD_DIR/$name$EXE"
}

for core in $CORES; do build_core "$core"; done
if [ "$INSTALL" = 1 ]; then      # tests/run.py takes the drivers from here and refuses one with another core inside
  TARGET=driver
  for core in $CORES; do build_core "$core"; done
  TARGET=cli
fi

# --- install: only after every program of this call compiled, so that a failed build leaves the installed pair alone ----
if [ "$INSTALL" = 1 ]; then
  BIN="$ROOT/addon/retopro/bin/$SYSTEM"
  mkdir -p "$BIN"
  # Copy all, then rename all: a test that starts an engine right now never sees half a file, and the renames of the
  # two engines are as close together as they can be.
  trap 'for core in $CORES; do rm -f "$BIN/.$(program "$core")$EXE.$$"; done' EXIT
  for core in $CORES; do
    name="$(program "$core")$EXE"
    cp "$BUILD_DIR/$name" "$BIN/.$name.$$"
    chmod 755 "$BIN/.$name.$$"
  done
  for core in $CORES; do
    name="$(program "$core")$EXE"
    mv -f "$BIN/.$name.$$" "$BIN/$name"
    echo "installed: $BIN/$name"
  done
fi
