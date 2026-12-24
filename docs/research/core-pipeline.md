# AutoRemesher core pipeline and proposed headless engine API

Source: commit 1068b15. `AR/` = `autoremesher-src/src/AutoRemesher/`, `ISO/` = `autoremesher-src/thirdparty/isotropicremesher/`.
Tags: **[RUN]** = observed by building and running. **[READ]** = read in source. **[INFER]** = conclusion not directly tested.
Machine: M2 Max, 12 cores, 96 GB. Other research agents shared the machine, so timings are indicative (one 5.5M case ranged 11.4 to 17.3 s).

## 0. Headline
- **[RUN]** The core plus the vendored TBB 2017 compile with plain `clang++`, no source patches, no cmake, no Qt. The result is one 1.2 MB arm64 executable linking only Accelerate, libc++ and libSystem.
- **[RUN]** A prototype engine (`work/core-pipeline/src/engine.cpp`) reads a binary mesh written by headless Blender 5.3.1, streams JSON progress, and returns distinct exit codes.
- **[READ]+[RUN]** The hook for guides already exists: `Parameterizer`'s third constructor argument (per-face field vectors). `AR/autoremesher.cpp:806-808` always passes `nullptr`. With a 3-line patch passing a field, output edges followed it (section 6).
- **[RUN]** The core's own success signal is not trustworthy: `remesh()` returned true for results with no faces, with most islands missing, or with 9% of the requested quads.

## 1. Pipeline stages, in order

All containers are `std::vector<Vector3>` (double) and `std::vector<std::vector<size_t>>` faces.

| # | Stage | Where | Hands on |
|---|---|---|---|
| 0 | Validate: no vertices, no triangles, target 0 | autoremesher.cpp:550-564 | `false` on failure |
| 1 | Voxel size `h = sqrt((area/targetTris)/(0.866*0.5))`, one global value | :157-165 | `m_voxelSize` |
| 2 | Split into islands by shared, oppositely directed edges | meshseparator.cpp:94-139 | `vector<island faces>` |
| 3 | Compact each island | :608-636 | `IslandContext{vertices,triangles,params}` |
| 4 | Decimate if island tris > 8x its budget, down to 4x (meshoptimizer; sharp-edge vertices get priority). Welds exact duplicates, only when it runs | :177-302 | overwrites ctx mesh |
| 5 | Adaptive per-vertex target length (0.35h to 3h) if adaptivity > 0 | :330-451 | `vertexTargetLengths` |
| 6 | Isotropic remesh, 3 iterations of split / collapse / flip / relax / project | :461-471, ISO/isotropicremesher.cpp:248-380 | **working mesh** `ctx.vertices/triangles`; also copied to `isotropicVertices()/isotropicTriangles()` |
| 7 | `Parameterizer::parameterize()` | parameterizer.cpp:294-434 | per-corner UVs + singular vertices |
| 7a | normals, face scaling field from curvature | :319-354 | `faceScalingField` |
| 7b | `SurfaceMesh` corner topology | :359 | adjacency |
| 7c | `FrameField::create`, or the supplied `m_triangleFieldVectors` | :367-374, framefield.cpp:86-223 | one `Vector3` per face (4-symmetric) |
| 7d | `SingularitySimplifier` edits the field in place | :380-386 | modified field |
| 7e | anisotropy scaling U/V | :391-397 | two scalars per face |
| 7f | `QuadParameterizer`: brush, corner rotations, curl correction, seams, mixed-integer cover | quadparameterizer.cpp:643-715 | integer-grid UVs |
| 8 | `QuadExtractor::extract()`: isolines, graph, polygons, hole fixing, largest-component filter, 5x smooth+project, about 11 cleanup passes | quadextractor.cpp:48-289 | polygons (mostly quads, some tris/n-gons) |
| 9 | Merge islands in order, build phase report | autoremesher.cpp:885-1056 | `remeshedVertices()/remeshedQuads()` |

Stage 6 finishes for ALL islands (one `parallel_for`, :738) before stage 7 starts for any (second `parallel_for`, :876). That boundary is a natural place to split the API.

`SurfaceMesh` (surfacemesh.h) is only a triangle-corner adjacency structure. Its constructor pairs corners and detaches inconsistent pairs, so non-manifold edges become boundaries [READ]. It has no spatial lookup.

## 2. Public API of `AutoRemesher::AutoRemesher`

- Input: constructor `(vertices, triangles)`, copied. Triangles only; indices are never bounds-checked.
- Setters and class defaults: `setTargetTriangleCount` (0, invalid until set), `setScaling` (0.0; non-positive means the Parameterizer default of 1.0), `setGradientAdaptivity` (1.0), `setAnisotropy` (1.0), `setSharpEdgeDegrees` (90), `setSmoothNormalDegrees` (0), `setModelType` (stored, never read), `setProgressHandler`, `setTag`.
- Run: `bool remesh()`. Use one object per run: outputs are appended to, not cleared (:930-940).
- Outputs: `remeshedVertices/remeshedQuads`, `decimated*`, `isotropic*` (working mesh, UVs, singular vertices, raw connections), `phaseReport()`.
- Progress: C callback `(void* tag, float fraction, const char* status)`. During island work it is called from TBB worker threads under a mutex. [RUN] 67 events on a 5.5M-triangle run, never backwards. Bands: 0 to 0.03 setup, 0.03 to 0.95 islands (each split 17% / 33% / 50%), then merge.
- Cancellation: **none**. There is no flag or method.
  - [RUN] Throwing from the progress callback works in the prototype, which rethrows because its handler checks the flag on every call. Latency was 0.82 s and 0.18 s in two trials.
  - A throw inside `parameterize()` is swallowed by the per-island catch (:820-831); it only escapes because the next progress call throws again.
  - Simplest robust cancel for the addon: SIGTERM, then SIGKILL after a grace period.
- Diagnostics: the core writes free-form text to stderr, including per-vertex lines while filling holes. Parse stdout only, and drain stderr so the pipe cannot fill.

## 3. Parameters: what the code does

Upstream CLI/GUI names on the left. GUI defaults match the CLI except where noted.

| Parameter | Default (range) | Actual effect |
|---|---|---|
| target quads | 50000 (GUI 1000 to 1000000) | Passed as `2 x quads` triangles (mainwindow.cpp:1078). Sets only the working triangle size, so it is a density hint |
| edge scaling | 1.0 (help says 1 to 4) | Quad edge = scaling x average working-mesh edge (quadparameterizer.cpp:665). Does not change the working mesh. Values below 1 work |
| sharp edge degrees | 90 (30 to 180) | Dihedral threshold used in decimation priority, isotropic features (not collapsed or reprojected, though still flipped and relaxed), frame-field locks, simplifier, and integer constraints |
| smooth normal degrees | 0 (0 to 180) | If > 0, projects onto a PN-triangle subdivided copy of the (possibly decimated) input. Isotropic stage only |
| adaptivity | 1.0 (0 to 1) | Used twice: stage 5 triangle density, and stage 7a quad size `(curvature/mean)^-adaptivity`, clamped 0.3 to 3 |
| anisotropy | 1.0 (0 to 1) | Stretches quads along the flatter direction; max aspect ratio fixed at 2.3 |
| model type | Organic | **No effect**: stored, never read |
| constraint ratio | n/a | **Does not exist** in this version |
| hidden | n/a | singularity simplification on, pair distance 6 (setters exist on Parameterizer, not exposed); 3 isotropic iterations |

Dead code: `IsotropicRemesher::setConstraintVertices` stores a pointer nothing reads; `computeConformalScaling` has its call commented out.
Possible upstream bug [READ]: `SingularitySimplifier` compares the *signed* dihedral with the threshold (singularitysimplifier.cpp:164), while other stages use the absolute value, so creases of one sign are not frozen.

### Measured parameter effects [RUN] (`monkey_vox`, 38k tris, target 3000 unless stated)
| Setting | Quads | Irregular vertices |
|---|---|---|
| defaults | 2536 | 38 |
| scaling 2 / 0.92 / 0.7 / 0.5 | 581 / 3032 / 4953 / 9658 | 37 / 46 / 45 / 57 |
| anisotropy 0 | 2424 | 42 |
| adaptivity 0 | 2354 | 26 |
| smooth 60 | 2318 | 50 |
| sharp 30 | 2097 | 307 |

Sharp 30 also produced 16 non-manifold edges. It was poor on a plain cube too (1570 quads, 277 irregular, 20 non-manifold edges, against 2319 / 12 / 0 at sharp 89).

### Target count is unreliable [RUN]
| Mesh | Requested | Got |
|---|---|---|
| monkey_vox | 100 / 500 / 1000 | 6 / 236 / 564 |
| monkey_vox | 5000 / 20000 / 60000 | 3523 / 8035 / 18836 |
| monkey (3 islands, open eyes) | 3000 | 1266 |
| icosphere | 3000 | 2262 |
| icosphere + one fin triangle | 3000 | **270** |

At 100 requested, only 4.8% of the surface area came back. At 500 it was 75%.
The fin result is an adaptivity effect: adaptivity 0 / 0.5 / 1 gave 3326 / 796 / 270 quads. Likely cause [INFER]: stage 7a divides by the *mean* curvature, so a few extreme vertices push everything else to the 3x size clamp. A percentile reference plus area renormalisation, as stage 5 already does, should fix it.

Re-requesting `q *= target/got` landed within 5% by the second to fourth run on 6 cases, though the fin case oscillated (270, 6966, 526, 3084). Adjusting `scaling` by `sqrt(got/target)` is better: one step gave 3032 for 3000, and since it leaves the working mesh unchanged, guides and field could be reused [INFER; needs the split API].

## 4. Islands and parallelism

- Islands are edge-connected with consistent winding. Vertex-only contact, flipped neighbours and unwelded seams all split. [RUN] A sphere with 30% flipped faces became 4079 islands.
- Every island uses the same global `h`. After extraction, only the **largest connected component per island** is kept (`removeIsolatedFaces`, quadextractor.cpp:1439).
- TBB: `parallel_for` over islands in stages 3, 6 and 7-8, plus inner loops for normals, curvature, field smoothing and extraction smoothing/projection; `parallel_sort` in island split and sharp-edge marking.
- Isotropic remeshing, island flood fill, singularity simplification and most of extraction are serial within an island. [RUN] A single-island sculpt reported "Cores kept busy: 1.00".
- **Nondeterminism [RUN]**: `monkey_vox` gave two different outputs over 30 identical runs (17/13). With `VECLIB_MAXIMUM_THREADS=1` all 30 matched, with no visible slowdown in one 5.5M check. Set it in the subprocess environment.

### Large meshes [RUN]
| Input tris | Target quads | Core time | Process wall | Peak RSS |
|---|---|---|---|---|
| 5.5M | 5000 | 4.5 s | 6.2 s | 2.8 GB |
| 5.5M | 50000 | 11.4 s (later runs 15.2, 17.3) | 13.4 s | 3.1 GB |
| 22.1M | 10000 | 23.2 s | 32.3 s | 10.9 GB |

At 5.5M / 5000 the split (1.5 s) and decimation (2.1 s) dominate. Writing from Blender is cheap: `loop_triangles` + `foreach_get` took 0.8 s at 5.5M and 3.2 s at 22M.

## 5. Failure modes

`remesh()` returns false **only** for empty input or target 0. Island failures go to stderr and the island is dropped. `extract()` always returns true.

| Input [RUN, target 3000] | Core behaviour |
|---|---|
| Out-of-range index | **Bus error** (process dies) |
| NaN vertex | "Frame field solve failed", 0 faces, returns true |
| Unwelded triangle soup (20k islands) | 46 s, then 0 faces, returns true |
| 300 tiny spheres + 1 large | All 300 silently dropped, returns true |
| 30% flipped faces | 64 of 4079 islands kept, 43% of area, 2024 boundary edges |
| 5% random holes | Runs; holes filled, 207 n-gons, 831 irregular vertices |
| One non-manifold fin | Runs; quad count collapses (above) |
| 2000 duplicated faces | 2016 quads; duplicates dropped |
| 500 degenerate faces | 905 quads |
| Open grid | Good, 214 boundary edges; not closed |
| Same mesh scaled x1e-4 | 421 quads, 81% of area, against 2536 normally. Adaptivity 0 does not fix it. Absolute epsilons are the likely cause [INFER] |
| Same mesh x1e4 | Matches the unscaled run on every reported count |
| Offset by 10000 units | Slightly different, 4 non-manifold edges (float32 input precision is a likely factor [INFER]) |
| Single triangle | Works |

Holes: loops up to 65 edges in the *output* are filled (:1300), so small intentional openings such as eye sockets may close.
Upstream CLI [READ, not run: needs Qt]: it builds a `QApplication` and `MainWindow`, reports failures with exit code 0 except for missing `--output`, and on load failure calls `quit()` before `exec()`, which probably hangs. It is not usable as our engine.

**Engine must do**: bounds and finite checks, normalise to a unit box, weld, drop degenerate/duplicate faces, then check coverage (area ratio, islands in vs out, quad count vs target).

## 6. Where guides must be projected

**Exact point:** after `resample()` returns for an island (end of stage 6, autoremesher.cpp:687-694) and before `Parameterizer` is constructed (:806). `ctx.vertices/ctx.triangles` is then final: stages 7 and 8 use the same arrays and never renumber them. Any earlier face index is destroyed by decimation, splits, collapses and flips. So guides must be passed as **world-space points**, never as input face indices.

**Existing lookup:**
- `AxisAlignedBoudingBoxTree` (ISO/axisalignedboundingboxtree.h) is a generic box tree with box-vs-tree overlap.
- `QuadExtractor::smoothAndProject` (quadextractor.cpp:1582-1636) already implements closest point on this same working mesh: build the tree, query a box with doubling radius, then `closestPointOnTriangle`. It is a local lambda and returns only the position; factor it out and also return the face index.
- It accepts the first radius with any hit. A box hit can be farther than an untested triangle just outside the box, so expand once more when `distance > radius`.
- `projectVertices()` in the isotropic remesher is a ray along the normal, not a closest-point query. Not suitable.

**Measured [RUN]**, 2000 input-surface points onto the working mesh, target 3000 (`h` = working edge length):
| Mesh | mean / max distance | wrong-side hits |
|---|---|---|
| ico | 0.009h / 0.020h | 0 |
| monkey_vox | 0.036h / 0.38h | 0 |
| thin plate | 0.055h / 0.45h | 4 |
| tiny islands | 0.091h / 0.26h | 525 |

No misses. Tree build 1 to 4 ms, about 2 us per query. Wrong-side hits are why guides should carry normals: reject triangles whose normal opposes the stroke's.

**Projection recipe:**
1. Resample each stroke to at most 0.5h spacing.
2. Closest point per sample with normal filter and a max distance (about 2h). Search all islands and keep the nearest.
3. Fill faces between samples by walking adjacency, or sample finely enough not to skip any.
4. Store per face: tangent (stroke direction minus its normal component), weight = strength x falloff. Average several hits in 4-symmetric form (cos 4a, sin 4a).

**Applying it.** Three stages can undo a guide:
1. `FrameField::create` (:98-110): add guided faces like the existing `locked` faces (hard) or as weighted energy rows like the certainty rows (soft). Skip the curvature term there.
2. `SingularitySimplifier::cancelPair` (:307-318) rewrites any non-frozen face: treat guided faces as frozen.
3. `applyCurlCorrection` (quadparameterizer.cpp:285-288, 347) may rotate a face up to 0.3 rad (17 degrees) unless `anchored`: anchor guided faces.

**Injection proof [RUN].** A copied `autoremesher.cpp` (`work/core-pipeline/patched/`) passes a constant XY direction as the whole field on `grid_open`. Share of output edges by angle (mod 90 degrees):
| Field | Result |
|---|---|
| none | broad, 55% within 40 to 60 |
| 0 deg | 100% within 10 of the axes |
| 25 deg | 87% within 20 to 40 |
| 45 deg | 72% within 40 to 50, 94% within 30 to 60 |

This proves the channel works, not strokes: it replaces the whole field on one near-flat open grid, with stages 2 and 3 unpatched. Sparse strokes on a sculpt were not tested here.

**Direction vs exact loop.** Per-face direction makes edges run *parallel* to a stroke. Placing an edge loop exactly *on* it also needs integer constraints (`setVariablePeriod` + equality, as for sharp edges, quadparameterizer.cpp:573-587) along a chain of working-mesh edges, so the stroke must be snapped or cut into the mesh first. Treat that as phase 2.

## 7. Proposed headless engine

Use a **command-line subprocess**. The core can bus-error, has no cancel, writes to stderr and can use 11 GB; none of that should happen inside Blender. Keep a small C API underneath for tests and later in-process use.

```
retopro-engine --in mesh.rpm --out quads.rpm [--guides g.rpg] [--quads 5000] [--scaling 1.0]
  [--adaptivity 1] [--anisotropy 1] [--sharp 90] [--smooth 0] [--fit-count 0.05]
  [--dump-working work.rpm] [--version]
```

```c
typedef struct rp_job rp_job;
typedef int (*rp_progress)(void* user, float fraction, const char* stage); /* nonzero = cancel */
rp_job* rp_create(void);
int  rp_set_mesh(rp_job*, const float* co, uint64_t nv, const uint32_t* offsets, uint64_t nf, const uint32_t* corners, uint64_t nc);
int  rp_set_param(rp_job*, const char* name, double value);
int  rp_add_guide(rp_job*, uint32_t type, float strength, float radius, const float* co, const float* no, uint32_t n);
int  rp_build_working_mesh(rp_job*, rp_progress, void*);  /* stages 0-6 */
int  rp_solve(rp_job*, rp_progress, void*);               /* guides + stages 7-9; repeatable */
int  rp_result(rp_job*, const float** co, uint64_t* nv, const uint32_t** offsets, uint64_t* nf, const uint32_t** corners);
const char* rp_error(rp_job*);
void rp_free(rp_job*);
```
Splitting build from solve lets count fitting and stroke edits skip decimation and remeshing. It needs a refactor of `remesh()` at line 751.

### Mesh file `.rpm` (little-endian; prototyped)
| Bytes | Field |
|---|---|
| 0 | `char[4]` "RPM1" |
| 4 | u32 version=1, u32 flags=0, u32 reserved=0 |
| 16 | u64 nv, u64 nf, u64 nc |
| 40 | f32 co[nv*3] |
| | u32 face_offsets[nf+1] |
| | u32 corner_verts[nc] |

These arrays match Blender `foreach_get/foreach_set` layouts. Output uses the same format. Input polygons are fan-triangulated, so the addon should send `loop_triangles`. Coordinates are in one agreed space (object space with scale applied), with guides in the same space. OBJ is worth adding for debugging; it is not in the prototype.

### Guides file `.rpg` (little-endian; proposed, NOT implemented)
| Bytes | Field |
|---|---|
| 0 | `char[4]` "RPG1", u32 version=1, u32 n_guides, u32 n_points |
| 16 | n_guides records of 24 bytes: u32 type, u32 flags (bit0 closed), f32 strength 0..1, f32 radius (world units, 0 = auto), u32 first_point, u32 point_count |
| | f32 co[n_points*3] |
| | f32 normal[n_points*3] (zero = unknown) |

Types: 0 `FLOW` (edges run along the stroke), 1 `LOOP` (edge loop on the stroke, phase 2; fall back to FLOW with a warning), 2 `DENSITY` (reserved). Strength 1 = hard lock, below 1 = soft weight.

### Progress: one JSON object per stdout line, flushed
```
{"event":"start","protocol":1,"triangles":5526528,"pid":11584}
{"event":"progress","fraction":0.1955,"stage":"Solving frame field"}
{"event":"warning","code":"islands_dropped","message":"300 of 301 islands produced no faces"}
{"event":"result","vertices":2545,"quads":2536,"tris":2,"ngons":4,"islands_in":1,"islands_out":1,"area_ratio":0.9701,"seconds":0.498}
{"event":"error","code":"non_finite","exit":3,"message":"vertex with NaN/Inf"}
```
Ignore unknown events and keys. Stage names are display text only. stderr is a log.

### Exit codes
| Code | Meaning | Output file |
|---|---|---|
| 0 | OK (warnings possible) | written |
| 1 | Empty result | none |
| 2 | Usage | none |
| 3 | Bad input | none |
| 4 | Read/write error | none |
| 5 | Partial: islands lost or area ratio below about 0.9 | written |
| 6 | Internal exception | none |
| 7 | Cancelled | none |
| signal | Crash; Python sees a negative return code | none |

Write to `<out>.part` then rename, so the output never exists half-written.
Prototype status: codes 0, 1, 3, 7 were observed. 2, 4, 5, 6 are coded but were not triggered. Its code 5 test only catches parameterization failures and **missed** the 300 dropped islands; use the area/island rule above.

## 8. Reproduce
Everything is in `/private/tmp/claude-501/s/798345119775/scratchpad/work/core-pipeline/`: `src/engine.cpp`, `build.sh` (links prebuilt objects), `gen.py` (test meshes; run with headless Blender), `run.sh <mesh> <args>`, `angle.py`. The 22M mesh was deleted to save space; `gen.py` recreates it as `sculpt_4M` and the 5.5M one as `sculpt_1M`.

Object compilation (no build system):
```
# TBB: src/tbb/*.cpp and src/rml/client/rml_tbb.cpp
clang++ -std=c++14 -O2 -arch arm64 -mmacosx-version-min=12.0 -fPIC -D__TBB_BUILD=1 -DUSE_PTHREAD -D_XOPEN_SOURCE \
  -I$T/include -I$T/src -I$T/src/rml/include -Igen -c ...
#   gen/version_string.ver: #define __TBB_VERSION_STRINGS(N) "TBB: vendored" ENDL
# Core: src/AutoRemesher/*.cpp, isotropicremesher/*.cpp, meshoptimizer simplifier.cpp + indexgenerator.cpp
clang++ -std=c++14 -O3 -arch arm64 -mmacosx-version-min=13.3 -DNDEBUG -DAUTO_REMESHER_USE_ACCELERATE=1 -D_USE_MATH_DEFINES -DNOMINMAX \
  -I$T/include -I$S/include -I$S/thirdparty/eigen -I$S/thirdparty/isotropicremesher -I$S/thirdparty/meshoptimizer/src -c ...
```
The core compiled in 4.6 s in parallel.

## 9. Not verified
- Sparse strokes on real sculpts, and the three guide protections in section 6.
- Real user sculpts (all test meshes are synthetic), other platforms, Intel Macs.
- Visual quality: only counts, area and topology were measured.
- Proposed `.rpg` reader, C API, count fitting, normalisation and welding.
