# Headless, Qt-free AutoRemesher build on macOS arm64

Host: Apple M2 Max (12 cores, 96 GB), Apple clang 17, SDK 26.2, Blender 5.3.1. Source commit 1068b15, compiled in place and unmodified.
Other research agents were running on this machine (load average 8-10), so timings are approximate and probably pessimistic. Most are single runs.

Labels: [RUN] = verified by executing here. [READ] = read in source. [INFER] = judgement, not tested.

## 1. Result

[RUN] The core builds and runs with no Qt, no Homebrew and no source patches. It gives one 1.24 MB arm64 executable (463 KB zipped as an extension) that depends only on macOS system libraries.

Work tree: `/private/tmp/claude-501/s/798345119775/scratchpad/work/build-headless`

| Path | What |
|---|---|
| `src/CMakeLists.txt`, `src/main.cpp`, `src/capi.cpp` | build file, CLI, ctypes C API |
| `build.sh` | wrapper used for every build |
| `build/retopro-engine`, `build/libretopro_capi.dylib` | main outputs |
| `build-universal`, `build-x64`, `build-vendored`, `build-shared`, `build-noaccel` | variants |
| `scripts/`, `data/`, `out/` | input generators, bench, checker, fuzz; inputs; outputs and logs |

## 2. Recipe [RUN]

```bash
W=/private/tmp/claude-501/s/798345119775/scratchpad/work/build-headless
python3 -m venv $W/venv && $W/venv/bin/pip install cmake ninja      # cmake 4.5.1, ninja 1.13.2
# oneTBB v2023.3.0, sha256 f2d7d19d8ae965723bf28d39325c29b1eee4c2f7529adbd8a5853017014e0c20
curl -L https://github.com/uxlfoundation/oneTBB/archive/refs/tags/v2023.3.0.tar.gz -o $W/third/onetbb.tgz
mkdir -p $W/third/onetbb && tar xzf $W/third/onetbb.tgz -C $W/third/onetbb --strip-components 1

$W/venv/bin/cmake -S $W/src -B $W/build -G Ninja -DCMAKE_MAKE_PROGRAM=$W/venv/bin/ninja \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_OSX_DEPLOYMENT_TARGET=11.0 \
  -DAR_SRC=/private/tmp/claude-501/s/798345119775/scratchpad/autoremesher-src -DTBB_SRC=$W/third/onetbb
$W/venv/bin/cmake --build $W/build          # clean build 11 s; no "warning:" lines in the log

$W/build/retopro-engine in.obj out.obj --quads 10000 [--adaptivity 0..1] [--anisotropy 0..1] \
  [--edge-scaling 1..4] [--sharp-edge deg] [--smooth-normal deg] [--threads N]
```

Protocol: stdout has `PROGRESS 0.315 Correcting field curl` lines, then `RESULT ...`. stderr has the engine's diagnostics. Exit codes: 0 ok, 1 usage, 2 bad input, 3 nothing produced, 4 write failed, 5 exception. Output goes to `.part`, then is renamed.

What the core needs, from `autoremesher.pro` and confirmed by linking:
- `src/AutoRemesher/*.cpp`
- isotropicremesher: 3 .cpp files
- meshoptimizer: `simplifier.cpp` and `indexgenerator.cpp`
- Eigen headers, TBB, and Accelerate with `AUTO_REMESHER_USE_ACCELERATE=1`
- Defines `_USE_MATH_DEFINES NOMINMAX NDEBUG`; C++14; `-O3 -funroll-loops` plus LTO

Not needed: Qt, zlib, OpenGL, tbbmalloc, tbbmalloc_proxy. The .pro also sets `NL_USE_BLAS`; I found no use of it in the core.

The GUI maps target quads to `targetTriangleCount = quads * 2` (mainwindow.cpp:1078). main.cpp does the same.

## 3. TBB

[RUN] All three options work:

| Option | Binary | Notes |
|---|---|---|
| **oneTBB 2023.3 static (recommended)** | 1.24 MB | nothing extra to ship |
| oneTBB shared | 0.98 MB + 0.37 MB dylib | links `@rpath/libtbb.12.dylib` |
| Vendored TBB 2017 static | 1.01 MB | CMake 4 refuses it without `-DCMAKE_POLICY_VERSION_MINIMUM=3.5` |

Static linking is a supported CMake mode (`BUILD_SHARED_LIBS=OFF`). TBB does not have to ship as a dylib. oneTBB is Apache-2.0.

## 4. Performance [RUN]

Default engine settings (adaptivity 1, anisotropy 1). Peak = getrusage max RSS.

| Input | Tris | Target | Output faces | Wall s | Peak MB |
|---|---|---|---|---|---|
| Suzanne | 30,000 | 2k | 815 | 0.26 | 88 |
| Suzanne | 30,000 | 10k | 3,354 | 0.73 | 214 |
| Suzanne | 500,000 | 2k | 1,064 | 0.60 | 238 |
| Suzanne | 500,000 | 10k | 3,911 | 1.51 | 352 |
| Suzanne voxel-remeshed | 194,368 | 2k | 1,014 | 0.37 | 113 |
| Suzanne voxel-remeshed | 194,368 | 10k | 4,007 | 1.13 | 304 |
| Sculpt sphere | 81,920 | 2k | 1,652 | 0.25 | 93 |
| Sculpt sphere | 81,920 | 10k | 6,351 | 1.05 | 303 |
| Sculpt sphere | 327,680 | 2k | 1,612 | 0.40 | 170 |
| Sculpt sphere | 327,680 | 10k | 7,014 | 1.26 | 383 |
| Sculpt sphere | 1,310,720 | 2k | 1,562 | 1.13 | 620 |
| Sculpt sphere | 1,310,720 | 10k | 6,914 | 2.00 | 623 |
| Sculpt sphere | 1,310,720 | 50k | 35,375 | 10-14 | 1,814 |
| Sculpt sphere | 1,310,720 | 200k | 122,509 | 95 | 5,478 |

- Input size matters little at low targets because an island over 8x its target is first decimated to 4x (autoremesher.cpp, `decimateIfTooDense`).
- Cost grows faster than linearly with the target count.
- A single-island mesh keeps about 1.0 core busy (engine's own report). Islands are the main unit of parallelism, so more cores do not help one sculpt.
- At 200k the biggest stages were "Merging shared five edge faces" 20.7 s, "Simplifying singularities" 20.2 s and "Holding singular lines" 14.2 s.

Variants at 10k quads, remesh seconds (Suzanne 500k / sculpt 328k / sculpt 1.3M), single runs:

| Variant | Times |
|---|---|
| oneTBB static + Accelerate | 1.42 / 1.20 / 1.79 |
| No Accelerate (Eigen LDLT; the Windows/Linux path) | 1.40 / 1.66 / 2.38 |
| x86_64 under Rosetta | 1.78 / 1.82 / 2.77 |

## 5. Quality [RUN]

Loaded back into headless Blender by `scripts/check.py`. Raw data: `check_final.txt`, `check_main.txt`, `check_rob.txt`.
In the two older files `fdist_mean_pct` is mislabelled (100 x scene units, not % of the diagonal). `check_final.txt` is correct.
"Irregular" = interior vertices with valence other than 4. "NM" = edges with more than 2 faces. Distances are % of the bounding-box diagonal, measured output to source.

| Output | Quad % | Tris | Ngons | NM | Irregular | BBox err % | Mean face-centre dist % |
|---|---|---|---|---|---|---|---|
| Suzanne 30k / 2k | 99.3 | 1 | 5 | 4 | 69 (8.4%) | 0.39 | 0.27 |
| Suzanne 30k / 10k | 99.9 | 0 | 4 | 0 | 87 (2.6%) | 0.06 | 0.07 |
| Suzanne 500k / 2k | 99.6 | 2 | 2 | 0 | 62 (5.8%) | 0.49 | 0.25 |
| Suzanne 500k / 10k | 99.7 | 3 | 7 | 0 | 105 (2.7%) | 0.08 | 0.07 |
| Suzanne voxel / 2k | 99.6 | 2 | 2 | 0 | 51 (5.0%) | 0.33 | 0.24 |
| Suzanne voxel / 10k | 99.8 | 4 | 4 | 0 | 56 (1.4%) | 0.13 | 0.06 |
| Sculpt 80k / 2k | 100 | 0 | 0 | 0 | 12 (0.7%) | 0.63 | 0.21 |
| Sculpt 80k / 10k | 100 | 0 | 0 | 0 | 40 (0.6%) | 0.22 | 0.09 |
| Sculpt 328k / 2k | 100 | 0 | 0 | 0 | 14 (0.9%) | 0.61 | 0.21 |
| Sculpt 328k / 10k | 100 | 0 | 0 | 0 | 40 (0.6%) | 0.28 | 0.09 |
| Sculpt 1.3M / 2k | 100 | 0 | 0 | 0 | 14 (0.9%) | 0.92 | 0.21 |
| Sculpt 1.3M / 10k | 100 | 0 | 0 | 0 | 44 (0.6%) | 0.29 | 0.09 |

These numbers do not judge whether the edge flow looks right. I did not inspect any output visually.

### Things the addon must handle

1. **Target count is undershot.** Output was 34-83% of the request at 2k/10k. Suzanne 500k at 10k: 3,911 with defaults, about 8,000 with `--adaptivity 0`. The sculpt gave about 7,000 either way. RetoPro would need to rerun with a corrected target, which is affordable at 1-2 s per run.
2. **Not always pure quads.** Expect a few tris and ngons, and sometimes 4 non-manifold edges.
3. **Openings get closed.** `QuadExtractor::fixHoles` (quadextractor.cpp:1295) fills every boundary loop of up to 65 output edges. Suzanne's eye borders and a hole in the sculpt were closed; a plane's 160-edge outline was kept. Low targets therefore close even large openings (necks, sleeves, eye sockets). This needs a fork option.
4. **Possible flipped faces on Suzanne.** 31-46 faces at default settings (up to 73 with adaptivity 0) opposed the nearest source normal. The closed voxel version had 0-1 and the sculpts 0 at 2k/10k. Cause not investigated; nearest-surface lookup is ambiguous around the eyes, so this may be a measurement artefact.
5. **Run-to-run variation, fixed.** Default Accelerate threading gave up to 4 different results in 8 runs on the same sculpt (same face count, about 300 output lines differing). `VECLIB_MAXIMUM_THREADS=1` gave identical output in 50 of 50 runs over 5 cases, with no measurable slowdown. main.cpp now sets it; 30 of 30 runs over 3 meshes matched with the final binary. Results still differ between arm64 and x86_64.

## 6. Robustness [RUN]

- Empty, NaN, bad-index and degenerate inputs: clean error codes.
- Very small (0.001x) and large offset (100x, +5000) copies: fine.
- 60 fuzzed meshes (noise, holes plus fins, flattened): no crash. Two very noisy ones exceeded my 20 s limit.
- Triangle soup with 39,976 loose pieces: 78 s, then no result. The addon should count islands first and warn.

## 7. Packaging [RUN unless marked]

- **Dependencies** (`otool -L`): Accelerate.framework, libc++.1.dylib, libSystem.B.dylib. No rpath work needed.
- **Deployment target:** built with 11.0 (`LC_BUILD_VERSION minos 11.0`). Blender 5.3.1 itself declares 13.0, so 11.0 is low enough. Not run on an older macOS.
- **The executable bit is lost.** I built a probe extension and installed it into an isolated profile. The zip held `-rwxr-xr-x`, but the installed file was `-rw-r--r--` and failed with "permission denied" (126). After `chmod 755` it ran. The addon must do `os.chmod(path, 0o755)` before launching.
- **Quarantine:** I set `com.apple.quarantine` on the zip before installing. The installed binary did not carry it and ran. [INFER] A user who unzips by hand in Finder could still get a quarantined file.
- **Signing:** the linker ad-hoc signs automatically, which is enough to run on Apple Silicon. `strip -x` plus `codesign -f -s -` gives 1.05 MB; I did not run that stripped file. `spctl` rejects the ad-hoc binary, so a quarantined copy would likely be blocked [INFER]. Developer ID signing and notarization is the robust answer for public release.
- **Universal2:** practical. `-DCMAKE_OSX_ARCHITECTURES="arm64;x86_64"` works in one step, 2.6 MB. Both slices were run (x86_64 under Rosetta, from the separate x64 build). Blender supports per-platform packages, so separate builds are the alternative.

## 8. Windows and Linux [READ/INFER - nothing was built]

- Both use the non-Accelerate path, which I did run on macOS.
- **Windows (MSVC):** CMakeLists already adds `/bigobj /fp:fast` as in the .pro. Suggest static oneTBB plus `CMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded` to avoid needing the VC runtime. `/fp:fast` may weaken the engine's `allFinite` checks, so try `/fp:precise`. main.cpp uses `fopen`, so non-ASCII paths need `_wfopen` or a relative path. Unsigned .exe files may trigger SmartScreen or antivirus.
- **Linux:** build in a manylinux container for an old glibc, use `-static-libstdc++ -static-libgcc` and upstream's `-march=x86-64-v2`. The chmod step is likely needed too. If using a shared library, hide the TBB symbols (`-Wl,--exclude-libs,ALL`) because Blender ships its own libtbb.
- Upstream CI (release.yml) builds on ubuntu-22.04, windows-2022 and macos-latest, using CMake and the vendored TBB on Windows.

## 9. Subprocess or in-process module?

Both were tested from Blender 5.3.1's Python 3.13.13 on the 1.3M-triangle sculpt at 10k quads:

| | Subprocess | ctypes library |
|---|---|---|
| Time | 2.17 s (OBJ already on disk) | 2.05 s + 0.16 s to extract arrays |
| Cancel | `kill()`, 4-5 ms, no partial output file | callback throws; 53-73 ms |
| Crash or runaway memory | Blender survives [INFER, by design] | takes Blender down [INFER, by design] |
| UI | poll from a modal timer | worker thread; longest main-thread gap 20 ms |
| Python ABI | none | none for ctypes; pybind11 is tied to one Python version unless built for the stable ABI |

ctypes cancellation can only happen at a progress callback. At 50k quads the longest gap between callbacks was 0.64 s.

**Python headers:** Blender ships only `include/python3.13/pyconfig.h`, not `Python.h`. A pybind11 module would need headers from a separate CPython 3.13.

**Recommendation: the subprocess.** Speed is equal, cancellation is immediate and complete, and an engine crash cannot lose unsaved work. The C API works and can stay as a fallback.

For production, replace OBJ with a small binary format. In this test, OBJ's 6-decimal rounding was enough to change the result (6,914 faces versus 6,710 from Blender's float32 data). Guide strokes can go in the same file.
