# Upstream sources

## AutoRemesher core (forked, MIT)

- Repository: https://github.com/huxingyi/autoremesher
- Commit: `1068b15b6297fe530ff4f86a403e1b1365be322e` (version 1.2.0)
- Licence: `LICENSE`, copied from the root of that commit. Never copy code from tags up to 1.0.0-beta.3: they are GPL.

| Here | Upstream |
|---|---|
| `src/AutoRemesher/` | `src/AutoRemesher/` |
| `include/AutoRemesher/` | `include/AutoRemesher/` |
| `third_party/isotropicremesher/` | `thirdparty/isotropicremesher/` |

The Qt application, its widgets, shaders and resources are not copied.

### Our changes to these files

Work package E1 (ARCHITECTURE sections 10.3 and 10.4): Flow, Loop and Density strokes, repeatable solves, the rules for
openings and the cut plane, and fixes to upstream. Every change in a copied file carries a comment; those that correct
upstream behaviour start with `RetoPro:`. Files not named here are byte-identical to the commit above.

| File | Change | Reason |
|---|---|---|
| `src/AutoRemesher/autoremesher.h`, `.cpp` | `remesh()` is `buildWorkingMesh()` followed by `solve()`; the islands with their working meshes are kept, so `solve()` runs again with another scaling, strength or anisotropy. Without strokes and with upstream's parameters the output was byte-identical to upstream on 16 cases, measured before the fixes below changed it on purpose | change 1 |
| the same | setters for strokes, guide strength, keep openings and the cut plane; strokes are assigned to islands and prepared once per working mesh (`guides.*`) | changes 2, 6 |
| the same | painted sizes: a sizing function for the resampler, the log size at every working vertex, one factor over all islands, and the edge that scaling 1 stands for (`baseEdge`, weighted so that paint does not change the count) | change 7 |
| the same | the working mesh is refined round closed loops shorter than 22 of its edges | loops with a radius under 3 to 4 quads |
| the same | the creases of the working mesh are handed to the extractor as held curves, and the resampler is told to keep them | sharp edges |
| the same | text for every island on stderr only with `RETOPRO_ENGINE_LOG=1` | change 11 |
| `src/AutoRemesher/isotropicremesher.h`, `.cpp` | pass the sizing function and the crease switch on to the third-party remesher | changes 7, sharp edges |
| `src/AutoRemesher/framefield.h`, `.cpp` | rows for the strokes with a target that stays fixed in all five rounds; curvature rows damped by the influence of a stroke; faces at an edge of an embedded loop are locked like faces at a sharp edge; the transport between two faces turns by `4 * dual * (log size b - log size a)` | changes 3, 7 |
| `src/AutoRemesher/singularitysimplifier.h`, `.cpp` | `setFrozenFaces()`: no pair is cancelled through a frozen face (stroke influence above 0.25, loop edges, faces where the painted size changes) | change 4 |
| `src/AutoRemesher/quadparameterizer.h`, `.cpp` | the guide weight is added to the regulariser of the turn in the curl correction; the data weight of the cover is multiplied by `1 + boost * influence`; loop edges are integer constraints like sharp edges; the quad size comes from `baseEdge` when strokes have changed the working mesh | change 5 |
| `src/AutoRemesher/parameterizer.h`, `.cpp` | `setGuides()`; painted sizes go into the size field, and an island keeps the share of the quads that the paint alone gives it | change 7 |
| the same | size field: the median of the curvature is the reference, not the mean, and the field is scaled so that it asks for as many quads as a uniform one | change 10, see below |
| `src/AutoRemesher/quadextractor.h`, `.cpp` | held curves: an output vertex on an embedded loop or on a crease moves only along it in `smoothAndProject`, and one where two curves cross stays | change 6, sharp edges |
| the same | the passes that can break a loop respect held curves: `collapseEdge` of the graph phase, `cleanupTriangles`, `mergeSharedFiveEdgeFaces`, `switchHighValenceEdges`, `collapseThreeValenceDiagonals`, `mergeDoubleSharedEdgeQuads`, `collapseThreeValenceEdgePairs` merge two vertices only where the curve stays (the merged vertex is put on it, an edge of the curve is not turned, a bend of more than 30 degrees is not cut) | loops broken by the clean-up |
| the same | openings (ENGINE_CONTRACT section 10): a hole of the result is an opening of the input when at least half of its vertices lie within one working edge of the working mesh's boundary, and with `keepOpenings` it stays open; every other hole of up to 65 edges is closed, as upstream does; a loop with two consecutive vertices within 0.25 working edges of the cut plane is never closed | change 6 |
| the same | `fixHoleWithQuads`: a hole that has been closed is emptied | upstream bug, see below |
| the same | all text of this file on stderr only with `RETOPRO_ENGINE_LOG=1` | change 11 |
| `third_party/isotropicremesher/isotropichalfedgemesh.h`, `.cpp` | `Vertex::baseTargetEdgeLength` and `sizing`: the target length of a vertex is its base length times a factor asked at its position, also for the vertices that a split makes | change 7 |
| the same | `creaseRadians`, `isCrease()`, `creaseCount()`: with creases kept, a crease is not flipped (`flipEdge`), a vertex on one moves only along it and a corner stays (`relaxVertex`), the middle of an edge between two feature vertices is a feature only on a crease or a boundary (`breakEdge`); `collapseEdge` takes the position of the vertex that stays | sharp edges, see below |
| `third_party/isotropicremesher/isotropicremesher.h`, `.cpp` | `setSizingFunction()`, `applySizing()`; `setKeepCreases()`; `collapseShortEdges`: with creases kept, a short edge at a crease collapses onto the crease vertex, and a crease edge along the crease | changes 7, sharp edges |

### Fixes to upstream behaviour, each measured before and after

Measured with the driver on the scenes of `tests/assets.py`, preset neutral (adaptivity 0.5, anisotropy 0, sharp 80) unless
said. "Irregular" counts inner vertices with another valence than 4 over 20 unguided runs.

| # | Fix | Before | After | Kept |
|---|---|---|---|---|
| 8 | `singularitysimplifier.cpp`: compare the absolute dihedral angle | irregular 329, faces that are not quads 21, worst 5th percentile of the scaled Jacobian 0.91 | 375, 33, 0.68; the cube's edges 0.02 edges nearer to output edges at 2000, no nearer at 5000 | **no**: worse on every count of quality. The line is as upstream has it, with a comment |
| 9 | `framefield.cpp`: divide the certainty by its 95th percentile, not by the maximum | irregular 329; capsule helix 9.6 degrees; density 2 on the blob 1.53, 0.35 on the capsule 0.61 | 453; 10.2; 0.91, 0.90. With the 99th percentile: 405; 9.9; 1.25, and 0.5 on the capsule 0.96 for 0.73 | **no**: the stronger curvature rows cost irregular vertices and take from what strokes and paint reach. As upstream, with a comment |
| 10 | `parameterizer.cpp`: median instead of mean as the reference of the size field, then one factor so that the count is that of a uniform field | faces over the count asked for: 0.20 to 0.84, median 0.63 (cube at 5000: 0.29, thin plate: 0.20, blob: 0.55); irregular 279, faces that are not quads 16, worst Jacobian 0.79; capsule helix 8.7 degrees | 0.79 to 1.08, median 0.87 (0.82, 1.08, 0.92); irregular 329 and 21 on the larger meshes, worst Jacobian 0.91; capsule helix 9.6; blob rings as Flow 9.0 to 7.3 degrees, as Loop worst 0.87 to 1.00. The 75th percentile gave the same counts with irregular 384 and a worst Jacobian of 0.40 | **yes**, with the median |
| 11 | text for every step, loop and hole only with `RETOPRO_ENGINE_LOG=1` | 67 to 532 lines on stderr in a run (sphere, blob, cube, `eye_in_head`, thin plate) | 0 lines; 60 to 461 with the variable set; the result is the same | **yes** |
| - | `quadextractor.cpp`, `fixHoleWithQuads`: upstream left the last four points in a hole that it had closed with a quad, and the second attempt of `fixHoles` added the same quad again: four edges with three faces | 20 non-manifold edges in 32 unguided runs (cube 8000, thin plate 2000, 4000 and 8000, `eye_in_head` 1000), 60 in the 88 runs of a wide set of loops | 0 and 0 | **yes** |
| - | third-party resampler: creases are kept (see the table above). Upstream marks the vertices of sharp edges, keeps them from collapsing and from projection, but relaxes them and flips the edges, and after three rounds no vertex of the working mesh lies on a crease | cube: its edges a median 0.22 to 0.30 output edges from the nearest output edge along them, corners up to 0.99 edges from the nearest vertex, up to 8 faces that are not quads. Thin plate (0.04 thick): holes of up to 245 boundary edges in 8 of 14 runs from 1000 to 8000 quads, 288 faces that are not quads in the 14 | cube: 0.000, all 8 corners are vertices, all faces quads in 14 runs from 1000 to 8000. Thin plate: closed in all 14 runs; 288 faces that are not quads again, up to 74 in one run, all at the rim, which is about one quad wide | **yes**. Known cost: on a plate thinner than a quad the sharp rim is two loops of edges one quad apart, every line of quads that crosses it goes on below, and so a stroke on one side leans the other side too (at 2000 quads the flow error is 6 degrees above and 14 below, for 30 without the stroke; with the rim not sharp, `sharp=120`, it is 2 above and 33 below) |

### Files we added

| File | Purpose |
|---|---|
| `include/retopro/core_api.h` | interface between the core and its callers (ARCHITECTURE section 10.2); unchanged by E1 |
| `src/AutoRemesher/core_api.cpp` | implementation: strokes, strength, openings, cut plane and capabilities go to `AutoRemesher`; `buildWorkingMesh` and `solve` are the two halves of `remesh()` |
| `src/AutoRemesher/guides.h`, `.cpp`, `include/AutoRemesher/Guides` | strokes in the core: the filter of contract section 7.3, projection with normals and a box tree, assignment to islands, falloff and directions per face, embedding of loops as edge paths of the working mesh (fitted to the stroke), painted sizes, refinement round small loops, creases as curves, a grid of segments for "is this vertex on a held curve" |
| `src/AutoRemesher/enginelog.h`, `include/AutoRemesher/EngineLog` | `verboseLog()`: true with `RETOPRO_ENGINE_LOG=1` |
| `dev/core_driver.cpp` | development driver: OBJ and strokes in, quads and working mesh out, one line of figures |

## Other vendored code (unmodified)

| Folder | Version | Licence | Copied |
|---|---|---|---|
| `third_party/meshoptimizer` | 1.2, as vendored by AutoRemesher | MIT, `LICENSE.md` | everything upstream vendors; `simplifier.cpp` and `indexgenerator.cpp` are compiled |
| `third_party/eigen` | 5.0.1, as vendored by AutoRemesher | MPL-2.0 and others, `COPYING.*` | `Eigen/` and `COPYING.*` only. `bench/` (GPL) and `unsupported/` are left out on purpose |
| `third_party/onetbb` | 2023.3.0, https://github.com/uxlfoundation/oneTBB, archive `v2023.3.0.tar.gz`, SHA-256 `f2d7d19d8ae965723bf28d39325c29b1eee4c2f7529adbd8a5853017014e0c20` | Apache-2.0, `LICENSE.txt`, `third-party-programs.txt` | `CMakeLists.txt`, `cmake/`, `include/`, `integration/`, `src/tbb/`, licence files |
