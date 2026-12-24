# Building RetoPro

How to build, check and pack the two engines on macOS, Windows and Linux, and what the build server does.

**What has been run, as of 2026-12-24.** Only macOS. The engines were built and tested on Apple Silicon, and the Intel
half of the universal engines was started there under Rosetta, never on an Intel Mac. **The Windows and Linux engines
have never been run, and the CI workflow has never been executed.** What was checked for them instead is in the
[last section](#what-has-not-been-tried).

## The two engines

RetoPro ships two engines. They share one command-line wrapper and differ in the guides core inside:

| Program | Core | Source of the core | `"core"` in `--version` | Surface Type |
|---|---|---|---|---|
| `retopro-engine` | organic | `engine/` (`src`, `include`, `third_party/isotropicremesher`) | `organic` | Organic |
| `retopro-engine-hard` | hard-surface | `engine/hard/` (same layout) | `hard` | Hard Surface |

On Windows both names end with `.exe`. The wrapper (`engine/cli`) and the other libraries (`engine/third_party`:
Eigen, oneTBB, meshoptimizer) are shared, and everything needed is in the repository. A package always holds both
engines. `engine/UPSTREAM.md` and `engine/hard/UPSTREAM.md` say where the code comes from and what was changed.

`tools/build-engine.sh` builds them on every system. Without `--core` it builds both, `--core organic` or `--core hard`
one of them:

```sh
tools/build-engine.sh build --install          # both, and copy them to addon/retopro/bin/<platform>/
tools/build-engine.sh build --core hard        # one, in engine/build/default/
tools/build-engine.sh build --target driver    # the test drivers core_driver and core_driver-hard
tools/build-engine.sh --help                   # all options
```

It needs a C++17 compiler, CMake 3.20 or later and Ninja. When CMake or Ninja is not on `PATH`, the script puts both into
the Python environment `engine/build/venv` (`venv-<system>` on Linux and Windows); nothing is installed system-wide. An
environment that no longer runs, because the project folder was moved, is made again, and so is a CMake tree from another
place. `--install` copies only after everything has compiled, so a failed build leaves the installed pair alone. It also
builds the test drivers of the same cores, because the engine tests refuse a driver with other core sources inside than the
installed engine (every program carries a hash of them).

Each core and target has a CMake tree of its own in the build folder, `cmake-cli-organic` for example. The trees `cmake-cli`
and `cmake-driver` in an older `engine/build/default` are from before there were two cores. Nothing uses them.

### macOS

Needs the Xcode command line tools (`xcode-select --install`).

```sh
tools/build-engine.sh build --install                # for this Mac only
tools/build-engine.sh build --universal --install    # Apple Silicon and Intel in one file, for releases
```

**A release needs `--universal`.** The macOS package says that it runs on both kinds of Mac, so an engine without
`--universal` can be installed on the other kind but not started there. `tools/build_extension.py` warns about it.

Two options bring an engine for Apple Silicon closer to those for other systems, for tests:

- `--no-fma` rounds like x86-64 ([Rounding](#rounding)). This is the difference that changes test results.
- `--no-accelerate` leaves out Apple's Accelerate library. The engines then solve with Eigen, as on Windows and Linux.

Both together are the closest thing to a test of Windows and Linux that a Mac can do without Rosetta. With Rosetta:
[As Windows and Linux compute](#as-windows-and-linux-compute).

### Windows

Needs Visual Studio 2022, or its Build Tools, with "Desktop development with C++", and Git for Windows, whose Bash runs
the script. Clone without line-ending conversion, because Bash cannot read a script with Windows line endings:

```bat
git clone -c core.autocrlf=false <address of the repository>
```

Then start Bash from the "x64 Native Tools Command Prompt for VS 2022", so that it finds `cl.exe`:

```bat
"%ProgramFiles%\Git\bin\bash.exe" tools/build-engine.sh build --install
```

Only x86-64 is supported.

### Linux

Needs GCC 11 or Clang 12, or later, with the static libstdc++ (on Fedora and its relatives a package of its own,
`libstdc++-static`), and x86-64.

```sh
tools/build-engine.sh build --install
```

An engine needs at least the glibc of the system that built it. A release is therefore built in the container
`quay.io/pypa/manylinux_2_28_x86_64`, whose glibc 2.28 is also the oldest that Blender supports:

```sh
docker run --rm -v "$PWD:/src" -w /src -e CC=gcc -e CXX=g++ quay.io/pypa/manylinux_2_28_x86_64 \
  bash -c 'PATH="/opt/python/cp312-cp312/bin:$PATH" tools/build-engine.sh build --build-dir engine/build/release'
```

### What each system gets

`engine/cmake/deps.cmake` sets this for both engines and for the drivers:

| | macOS | Windows (Visual C++) | Linux |
|---|---|---|---|
| Runs on | macOS 11, arm64, and x86_64 with `--universal` | x86-64 | x86-64-v2 (SSE4.2, as Blender), glibc of the build system |
| Sparse solver | Accelerate, one thread | Eigen | Eigen |
| Built in | oneTBB | oneTBB, the C++ runtime (`/MT`) | oneTBB, libstdc++, libgcc |
| Taken from the system | libc++, libSystem, Accelerate | system DLLs only | glibc only |
| Floating point | IEEE; arm64 fuses multiply-adds, x86_64 does not | `/fp:precise`; `/fp:fast` would break the checks for NaN | IEEE |
| Stack of the main thread | 8 MB | 8 MB (`/STACK`) instead of 1 MB | 8 MB |

All of them use link-time optimisation in Release builds. One engine gives the same bytes every time on one machine.
Between systems the meshes differ, because the solvers, the compilers and the rounding do.

### Rounding

An Apple Silicon processor computes `a*b+c` with one rounding, and Clang uses that by default. The x86-64 builds round
twice. The last digits differ, the solvers take other decisions, and the result is another mesh. Usually it is as good as
the first; on the hard-surface core it is not always. That core, built on 2026-12-24 with `--no-fma`, fails six tests
that it passes as it is built by default, and passes one that is marked as an expected failure, which also turns the run
red. Without Accelerate, as on Windows and Linux, it is five (the table in [Making a release](#making-a-release)). The Intel
half of a universal build fails under Rosetta too.
The organic core passes and fails the same tests either way.

**So a green engine suite on Apple Silicon says nothing about these cases on Intel Macs, Windows and Linux.** Before a
release, and after a change to a core, run the engine suite once more with x86-64 rounding:

```sh
tools/build-engine.sh build --no-fma --no-accelerate --build-dir engine/build/no-fma
tools/build-engine.sh build --no-fma --no-accelerate --build-dir engine/build/no-fma --target driver
RETOPRO_TEST_ENGINE="$PWD/engine/build/no-fma/retopro-engine-hard" \
RETOPRO_TEST_DRIVER="$PWD/engine/build/no-fma/core_driver-hard" tools/run-tests.sh engine --core hard
```

The same with the two programs without `-hard` and `--core organic`. Do not install these engines: they are for the test.

### As Windows and Linux compute

The nearest thing to a Windows or Linux engine that an Apple Silicon Mac can run is an x86_64 engine without Accelerate:
it rounds as they do and solves with Eigen, as they do. The compiler, the C++ library and the operating system are still
Apple's, and Rosetta translates the code. Repeat this after a change to a core. It needs an hour, in the background:

```sh
B="$PWD/engine/build/like-windows"; mkdir -p "$B/x86"
tools/build-engine.sh build --universal --no-accelerate --build-dir "$B/universal"
tools/build-engine.sh build --universal --no-accelerate --build-dir "$B/universal" --target driver
for p in retopro-engine retopro-engine-hard core_driver core_driver-hard; do
  lipo "$B/universal/$p" -thin x86_64 -output "$B/x86/$p"
done
python3 tests/stress/guarded.py --out "$B/guarded" "$B"/x86/*        # before anything else is started; must exit 0

RETOPRO_TEST_ENGINE="$B/guarded/retopro-engine-hard" RETOPRO_TEST_DRIVER="$B/guarded/core_driver-hard" \
  tools/run-tests.sh engine --core hard
RETOPRO_TEST_ENGINE="$B/x86/retopro-engine-hard" tools/run-tests.sh stress --core hard --out "$B/stress-hard"
RETOPRO_TEST_ENGINE="$B/guarded/retopro-engine" RETOPRO_TEST_DRIVER="$B/guarded/core_driver" \
  tools/run-tests.sh engine --core organic
RETOPRO_TEST_ENGINE="$B/x86/retopro-engine" tools/run-tests.sh stress --core organic --out "$B/stress-organic"
```

`guarded.py` proves the crash guard on each program with a harmless signal and writes a script that starts it with the
guard, because the engine suite has none (`tests/stress/README.md`, "Crash reports"). The stress programs have their own,
so they get the engine itself. For the same two differences without Rosetta, build with `--no-fma --no-accelerate`
instead of `--universal --no-accelerate`, and leave out `lipo`.

Measured on 2026-12-24 with the sources after the second review round. "Default" is the engine for Apple Silicon as it
ships; times are of a busy machine, and those of x86_64 include Rosetta, so they say nothing about a real PC:

| | organic, default | organic, x86_64 with Eigen | hard, default | hard, x86_64 with Eigen |
|---|---|---|---|---|
| Engine suite: failed tests | 2 | the same 2 | 3 | the same 3, 5 more, and 1 unexpected success |
| Corpus: symmetry applied | 13 of 18 | 13 of 18 | 12 of 18 | 13 of 18 |
| Corpus: runs with new holes | 2 | 4 | 2 | 3 |
| Corpus: open edges, without `shirt`, `scan` and `broken`, which are open or damaged | 1483 | 1817 | 126 | 248 |
| Corpus: count off by more than 15% | 0 of 56 | 1 of 56 | 0 of 56 | 2 of 56 (`bracket` 1.30, `broken` 1.15, both with strokes and symmetry) |
| Corpus: sum and longest run | 222 s, 25 s | 315 s, 45 s | 166 s, 18 s | 273 s, 37 s |
| `hard_surface.py --check` | 11 of 48 (not its work) | 11 of 48 | 44 of 48, 111 open edges | 44 of 48, no open edge |

No stress run crashed, hung, broke the contract or gave other bytes when it was repeated. The tests that fail only there are in the
table under [Making a release](#making-a-release).

**The rounding makes the difference, not the solver.** On arm64, `--no-accelerate` alone fails the same tests as the
default. `--no-fma` alone fails the same as x86_64 with Eigen, and `test_cli.SharpAngle.test_rough_surface` as well (3217
faces for 5000, hard-surface core). With both options, arm64 gives the x86_64 result in the suite test for test, and in the
stress runs except for `bracket_raw`, `broken`, `stairs`, the thin plate and the gear, where open edges and counts differ.
So the quick check after a change to a core is an arm64 build with both options, without Rosetta.

## Checking a build

```sh
python3 .github/scripts/smoke_test.py engine/build/default    # seconds, needs only Python
tools/run-tests.sh engine                                     # both installed engines, needs Blender
tools/run-tests.sh stress                                     # difficult meshes, takes minutes, needs Blender
```

The smoke test looks at what differs between systems: linked libraries, paths with unusual letters, replaced files,
repeated runs, errors, and an engine whose reader is gone. Useful options are `--universal` (fail unless both
architectures are there) and `--arch x86_64` (run the Intel half on Apple Silicon).

Some of the test files need only Python with numpy. They are what CI runs on every system:

```sh
export RETOPRO_TEST_CORE=hard
export RETOPRO_TEST_ENGINE="$PWD/engine/build/default/retopro-engine-hard"
export RETOPRO_TEST_DRIVER="$PWD/engine/build/default/core_driver-hard"
python3 tests/engine/test_cli.py                # the wrapper
python3 tests/engine/hard/test_core_guides.py   # the hard-surface core; tests/engine/test_core_guides.py is the organic one
python3 tests/engine/test_acceptance.py         # core and wrapper together
PYTHONPATH=tests python3 tests/engine/hard/test_engine_limits.py    # hard-surface engine only, as test_hard_edges.py beside it
```

ARCHITECTURE section 12.4 lists what each core has to reach.

## Packing

```sh
python3 tools/build_extension.py --platform macos --engine addon/retopro/bin/macos/retopro-engine --out dist
python3 .github/scripts/check_package.py dist/retopro-<version>-macos.zip
```

The first command writes the zip with both engines: it finds `retopro-engine-hard` next to `--engine`, or takes it from
`--engine-hard`. The platforms are `macos`, `windows-x64` and `linux-x64`. It only reads the headers of the engines, so
one computer can pack for all three. If it finds Blender, Blender validates the zip; if not, it warns, and the zip must
be validated on a machine with Blender before anybody gets it. The second command installs the zip into an empty Blender
profile and starts both engines; the zip must be for the system it runs on.

## Continuous integration

`.github/workflows/build.yml` runs on GitHub for every push to `main`, every pull request, every tag `v*`, and by hand
(Actions, Build, Run workflow).

| Job | Machine | What it does |
|---|---|---|
| `macos` | macOS 15, Apple Silicon | both engines and drivers, universal; smoke test |
| `windows` | Windows Server 2022, Visual Studio 2022 | both engines and drivers; smoke test |
| `linux` | manylinux_2_28 container, GCC 14 | both engines and drivers; smoke test |
| `acceptance` | macOS arm64, macOS Intel, Windows, Ubuntu 24.04, each with both cores | the smoke test again on a machine that did not build the engines, then the test files above |
| `addon` | Ubuntu 24.04 with Blender 5.3.1 | unit, addon, contract and end-to-end tests and `hard/test_hard_edges.py`, with the Linux engines |
| `package` | Ubuntu 24.04 with Blender 5.3.1 | the three zips, validated by Blender; installs the Linux one and starts both engines; source archive; `SHA256SUMS` |
| `release` | only for a tag | a **draft** release with these files, when every other job has passed |

- Each run keeps the packages as the artifact `retopro-packages`, also when `acceptance` or `addon` fails: look at those
  jobs before you use a package.
- A failed acceptance test turns the run red. Tests that fail on the development machine fail in CI too, and more of them
  can fail on x86-64 ([Rounding](#rounding)).
- `acceptance` has no Blender, so the tests of `hard/test_hard_edges.py` with the gear and the bracket are skipped there.
  The `addon` job runs that file completely, on Linux only. Beyond that, CI skips only tests that do not apply: the Hard
  Surface preset on the organic core, and on Windows a memory limit that is read with `ps`.
- Tests with a time limit (1.3 million triangles in 15 s, both cores; the gear in 20 s of processor time, hard-surface
  core) can fail on a slow or busy machine although nothing is wrong.
- The stress runs are not part of CI.
- `.github/actions/blender` fetches Blender from a mirror and checks its SHA-256. A new Blender version needs both
  values changed there.
- The workflow needs no secrets.

## Making a release

**At present no tag produces a draft.** The `release` job runs only when `acceptance`, `addon` and `package` are green, and
these tests failed on the development machine on 2026-12-24, so they are expected to fail in CI:

| Test | Core | Job |
|---|---|---|
| `test_contract_spec.EngineGuidance.test_hand_drawn`, Loop | both | `addon` |
| `test_contract_spec.EngineSymmetry.test_strokes_on_both_sides` | both | `addon` |
| `hard/test_core_guides.HandDrawn.test_jittered_s_curve` | hard-surface | `acceptance` |
| `hard/test_core_guides.Openings.test_closed_input_stays_closed` | hard-surface, x86-64 rounding only | `acceptance`, not on macOS arm64 |
| `hard/test_core_guides.Sound.test_unguided_is_manifold_and_closed` | hard-surface, x86-64 rounding only | `acceptance`, not on macOS arm64 |
| `hard/test_engine_limits.SymmetryWithLoops.test_one_ring_on_the_kept_side` | hard-surface, x86-64 rounding only | `acceptance`, not on macOS arm64 |
| `hard/test_extraction.JoinedParts.test_two_spheres_on_a_thin_neck`, neck 0.015 at 300 quads (404 faces) | hard-surface, x86-64 rounding only | `acceptance`, not on macOS arm64 |
| `test_cli.Symmetry.test_corner_of_an_opening_has_one_vertex`, visor at 500 quads (an edge of length 0 on the symmetry line) | hard-surface, x86-64 rounding only | `acceptance`, not on macOS arm64 |
| `test_acceptance.Symmetry.test_count_that_moves_in_steps`, passes although a failure is expected | hard-surface, x86-64 rounding only | `acceptance`, not on macOS arm64 |

A release needs these fixed in the engines, or the project owner's decision to accept the misses (PLAN section 7), after
which the contract and the tests are changed to match. Until then the packages of a run can be fetched from its artifact
`retopro-packages`, for trying out. `tools/run-tests.sh engine`, with the installed engines and with those of [Rounding](#rounding),
shows whether the table is still true; correct it here.

1. Set the version in both places, and commit: `version` in `addon/retopro/blender_manifest.toml`, and `kToolVersion` in
   `engine/cli/events.h`, which is what the engines report. The `package` job fails when the two differ. The version is also
   in the text of `docs/USER_GUIDE.md` (first lines) and `README.md`.
2. Push the tag `v<version>`. It must be the version of the manifest, or the `package` job stops.
3. When every job is green, open the draft release. It holds one zip per system, `retopro-<version>-source.tar.gz` and
   `SHA256SUMS`.
4. Try the zips on real computers, as far as there are any, and say in the release notes which systems nobody has tried.
5. Publish the draft by hand.

**Always publish the source archive next to the zips.** The notices in the package promise it: Eigen (MPL-2.0) requires
that its source is available, and the archive holds it in `engine/third_party/eigen`, together with the source of
everything else in the package. CI makes it from the same commit as the zips. `.gitattributes` keeps `.claude`,
`CLAUDE.md` and `prototypes` out of it, because they are not source of the package; it should do the same for the source
archives that GitHub adds to a release by itself. The job stops when a file in the archive holds a path of somebody's
home folder. It does not look at the files that are left out, and they stay visible in the repository.

The engines are not signed or notarised, so macOS and Windows may refuse to start them at first. The user guide explains
what to do (section "Engine blocked").

## What has not been tried

- **Windows:** nothing has been built with Visual C++, and no Windows engine has ever been started. Checked instead: both
  engines and both drivers compile and link for Windows with GCC 16 (MinGW) on a Mac, which includes the Windows parts of
  `engine/cli/platform.cpp`. The Windows branch of `tools/build-engine.sh` was run only with stand-ins for `uname`,
  `cygpath`, `cmake` and `cl`.
- **Linux:** no Linux engine has ever been started. Checked instead: both engines and both drivers compile and link with
  GCC 15 for glibc 2.28 on a Mac, and the result needs nothing but glibc.
- **Intel Macs:** only under Rosetta on Apple Silicon. Both engines pass the smoke test, and the
  Intel half of the organic one its core and acceptance tests; that of the hard-surface one fails the tests in the table
  above.
- **CI:** the workflow has been checked with actionlint (not since its last change on 2026-12-24), and its two Python
  scripts were run on macOS. No job has ever run on GitHub, and the step that fetches Blender has never been executed. Of
  the source archive only the `git archive` command with `.gitattributes` was tried, in a small repository.
- **Without Accelerate** (`--no-accelerate`, the solver of Windows and Linux): run on a Mac only, as arm64 and as x86_64
  under Rosetta, with the engine suite and the stress runs ([As Windows and Linux compute](#as-windows-and-linux-compute)).
  What Visual C++, GCC and their C++ libraries change (the order in hash maps, the results of `sin` and `pow`) has not
  been tried.

The first CI run will probably need corrections. Update this section when it has run.
