#!/bin/sh
# Run RetoPro's tests in an isolated, headless Blender with a new temporary profile.
#
#   tools/run-tests.sh [--own PATHS] unit | addon | addon/test_uv | engine | e2e | all   [-k PATTERN] [--core CORE]
#   tools/run-tests.sh stress [--core CORE] [--out DIR]
#
# --own PATHS  comma-separated paths relative to addon/retopro/, for example  --own guides
#              or  --own bake,workers/bake_worker.py,workers/bakelib.py
#              Tests the skeleton (tests/out/skeleton/retopro) with only these paths taken from the live tree.
# -k PATTERN   only tests whose name contains PATTERN
# --core CORE  engine tests: organic or hard. There are two engines, one per guides core, and the engine suite has a
#              half for each: the wrapper and contract tests with that core's installed engine, and the core's own
#              driver tests (tests/engine/test_core_guides.py; tests/engine/hard/). Without --core both halves run,
#              organic first, and the last lines say which core failed what.
#
# A suite is its test_*.py files and its *_spec.py files (tests written from the documents alone). A single module
# is named with its folder: addon/test_uv, addon/uv_spec, engine/test_cli, engine/hard/test_core_guides. Several
# suites or modules may be given.
#
#   tools/run-tests.sh engine                       both cores
#   tools/run-tests.sh engine --core hard           the hard-surface core alone
#   tools/run-tests.sh engine/test_cli --core organic -k Fuzz
#
# stress       difficult meshes instead of unit tests, some minutes, so it is not part of "all" and is named alone:
#              tests/stress/hard_surface.py --check with the hard-surface engine, and run_corpus.py --quick with both.
#              It fails when one of them does. Results: --out, by default tests/out/stress.
#
# The environment is passed through: RETOPRO_TEST_ENGINE, RETOPRO_TEST_DRIVER, RETOPRO_TEST_CORE, RETOPRO_TEST_ADDON,
# BLENDER. A half takes the installed engine of its core and the driver in engine/build/default; RETOPRO_TEST_ENGINE
# or RETOPRO_TEST_DRIVER name other programs, and then neither is filled in (ARCHITECTURE section 12.4).
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd -P)
LIVE="$ROOT/addon/retopro"
SKELETON="$ROOT/tests/out/skeleton/retopro"

usage() { sed -n '2,32s/^# \{0,1\}//p' "$0"; }
fail() { echo "run-tests.sh: $1" >&2; exit 2; }

OWN=
if [ $# -gt 0 ]; then
    case $1 in
        --own) [ $# -ge 2 ] || fail "--own needs a list of paths"; OWN=$2; shift 2
               [ -n "$OWN" ] || fail "--own needs a list of paths" ;;
        --own=*) OWN=${1#--own=}; shift; [ -n "$OWN" ] || fail "--own needs a list of paths" ;;
        -h|--help) usage; exit 0 ;;
    esac
fi
[ $# -gt 0 ] || { usage >&2; exit 2; }

# --- stress: two programs with their own command lines, each in a Blender of its own ----------------------------------
STRESS_CORE= STRESS_OUT="$ROOT/tests/out/stress"
if [ "$1" = stress ]; then
    [ -z "$OWN" ] || fail "--own does not go with stress"
    shift
    while [ $# -gt 0 ]; do
        case $1 in
            --core) [ $# -ge 2 ] || fail "--core needs organic or hard"; STRESS_CORE=$2; shift 2 ;;
            --core=*) STRESS_CORE=${1#--core=}; shift ;;
            --out) [ $# -ge 2 ] && [ -n "$2" ] || fail "--out needs a folder"; STRESS_OUT=$2; shift 2 ;;
            *) fail "stress takes only --core and --out, not $1" ;;
        esac
    done
    STRESS_CORE=${STRESS_CORE:-${RETOPRO_TEST_CORE:-}}
    case $STRESS_CORE in
        ''|organic|hard) ;;
        *) fail "--core must be organic or hard" ;;
    esac
    [ -n "$STRESS_CORE" ] || [ -z "${RETOPRO_TEST_ENGINE:-}" ] || fail "RETOPRO_TEST_ENGINE needs --core with stress"
    set -- stress
else
    before=
    for word in "$@"; do
        [ "$word" != stress ] || [ "$before" = -k ] || fail "stress is run alone, not together with other suites"
        before=$word
    done
fi

TMP=$(mktemp -d "${TMPDIR:-/tmp}/retopro-tests.XXXXXX") || fail "cannot create a temporary folder"
trap 'rm -rf "$TMP"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

if [ -n "$OWN" ]; then
    [ -d "$SKELETON" ] || fail "there is no skeleton in $SKELETON yet"
    mkdir "$TMP/addon"
    cp -R "$SKELETON" "$TMP/addon/retopro" || fail "cannot copy the skeleton"
    # Copies, not links: a worker finds its neighbours through realpath, and edits during the run do no harm.
    set -f; OLD_IFS=$IFS; IFS=,
    for path in $OWN; do
        IFS=$OLD_IFS
        path=${path%/}
        case "/$path/" in
            *//*|*/../*|*/./*) fail "--own: '$path' must be a path inside addon/retopro" ;;
        esac
        [ -e "$LIVE/$path" ] || fail "--own: $LIVE/$path does not exist"
        rm -rf "$TMP/addon/retopro/$path"
        mkdir -p "$(dirname "$TMP/addon/retopro/$path")"
        cp -R "$LIVE/$path" "$TMP/addon/retopro/$path" || fail "cannot copy $path"
    done
    IFS=$OLD_IFS; set +f
    if [ -d "$LIVE/bin" ]; then
        rm -rf "$TMP/addon/retopro/bin"
        ln -s "$LIVE/bin" "$TMP/addon/retopro/bin"
    fi
    RETOPRO_TEST_ADDON="$TMP/addon/retopro"
    export RETOPRO_TEST_ADDON
    echo "Skeleton plus live: $OWN"
fi

RETOPRO_BLENDER_PROFILE="$TMP/profile"
export RETOPRO_BLENDER_PROFILE
if [ "$1" != stress ]; then
    "$ROOT/tools/blender-isolated.sh" --python-exit-code 1 --python "$ROOT/tests/run.py" -- "$@"
    exit
fi

case $(uname -s) in
    Darwin) BIN=macos EXE= ;;
    Linux) BIN=linux-x64 EXE= ;;
    *) BIN=windows-x64 EXE=.exe ;;
esac
mkdir -p "$STRESS_OUT" || fail "cannot create $STRESS_OUT"
STRESS_OUT=$(cd "$STRESS_OUT" && pwd -P)
SUMMARY= BAD=0

# stress_run NAME SCRIPT ARGUMENTS: one program, its verdict for the last lines. All of them run, also after a failure.
stress_run() {
    name=$1 script=$2
    shift 2
    echo
    echo "===== Stress: $name ====="
    "$ROOT/tools/blender-isolated.sh" --python-exit-code 1 --python "$ROOT/tests/stress/$script" -- "$@"
    code=$?
    if [ "$code" = 0 ]; then verdict=passed; else verdict="FAILED (exit $code)" BAD=1; fi
    SUMMARY="$SUMMARY
  $verdict: $name"
}

for core in ${STRESS_CORE:-organic hard}; do
    suffix=
    [ "$core" != hard ] || suffix=-hard
    engine=${RETOPRO_TEST_ENGINE:-$LIVE/bin/$BIN/retopro-engine$suffix$EXE}
    if [ ! -f "$engine" ]; then
        SUMMARY="$SUMMARY
  FAILED: there is no $core engine in $engine"
        BAD=1
        continue
    fi
    mkdir -p "$STRESS_OUT/$core"
    if [ "$core" = hard ]; then
        stress_run "hard_surface.py --check, hard core" hard_surface.py --engine "$engine" --check \
            --json "$STRESS_OUT/hard/hard_surface.json"
    fi
    stress_run "run_corpus.py --quick, $core core" run_corpus.py --engine "$engine" --quick --timeout 120 \
        --memory-limit 16 --out "$STRESS_OUT/$core" --meshes "$STRESS_OUT/meshes"
done
echo
echo "RetoPro stress runs, results in $STRESS_OUT:$SUMMARY"
exit "$BAD"
