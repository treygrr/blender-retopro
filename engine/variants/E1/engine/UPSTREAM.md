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

To see every change: `diff -r <upstream>/src/AutoRemesher src/AutoRemesher`, and the same for the other two folders.
Files that are not named below are byte-identical to the commit above.

### Our changes to these files

The numbers are those of the table in ARCHITECTURE section 10.3. Measurements were made with the core-only driver
(`dev/core_driver.cpp`, real oneTBB) on the scenes of `tests/assets.py`, with the metric code of
`tests/engine/guide_metrics.py`, at 2000, 4000 and 8000 quads, presets neutral and ORGANIC (the cube: HARD_SURFACE),
every guided scene with its world radius and with 5 quad edges.

| # | Files | Change | Why |
|---|---|---|---|
| 1 | `autoremesher.h`, `autoremesher.cpp` | `remesh()` is split into `buildWorkingMesh()` (islands, decimation, isotropic remeshing, everything about the guides that depends only on the working mesh) and `solve()` (parameterization and extraction of every island). `remesh()` calls both. `solve()` reads the state of the first half and changes none of it. The island state lives in `IslandContext`; `islandReports()`, `workingEdgeLength()` and `errorMessage()` are new. `resample()` became `prepareResample()` (target lengths) and `resample()` (remeshing). | `CoreSession::solve` runs up to four times on one working mesh while the face count is fitted, and must give the same result every time. |
| 2 | `guides.h`, `guides.cpp` (new) | The stroke filter of ENGINE_CONTRACT 7.3, projection of strokes on the island they lie on (a face whose normal opposes the stroke's is not accepted, so a stroke does not reach through a thin wall), the embedding of Loop strokes as edge paths in the working mesh, the size field of Density strokes, and two search structures. | Flow, Loop and Density. |
| 3 | `framefield.h`, `framefield.cpp` | `FrameField::create` takes guides: a face with a direction gets a row of weight `0.1 * 300^strength` times its magnitude (stroke strength times falloff; strokes that disagree cancel) that keeps its right-hand side in all five rounds; the curvature certainty of a face is multiplied by `1 - influence`; faces at an embedded loop edge are locked to the edge like faces at a sharp edge; with a painted size the transport across an edge gets the rotation of a conformal map of that size. | Flow and Loop direction; without the last term a multiplier of 0.35 only reached 0.57 to 0.71. |
| 4 | `singularitysimplifier.h`, `singularitysimplifier.cpp` | `setFrozenFaces()`: a pair of singularities is not cancelled when that would repaint a frozen face. The parameterizer freezes faces with influence above 0.25 and faces where the painted size changes. | Cancelling a pair repaints the field between the two and wiped out guides. |
| 5 | `quadparameterizer.h`, `quadparameterizer.cpp`, `parameterizer.h`, `parameterizer.cpp` | The curl correction is held back on guided faces by the weight their stroke had in the frame field; the data term of a face weighs `1 + 10 * strength^5.4 * influence` in the cover solve; edges of embedded loops are integer lines of the cover, like sharp edges; `absoluteScale` replaces "scaling times the average edge of this mesh" when a size is painted. `Parameterizer::setGuides()` and `setPaintedSize()` carry the data. | The three places where the solve bent the field back away from a stroke; a Loop stroke must become one chain of edges; with paint, the average edge of an island already follows the paint and would count twice. |
| 6 | `quadextractor.h`, `quadextractor.cpp` | Held curves (`setHeldCurves`): a vertex that lies on an embedded loop only slides along the stroke while the mesh is smoothed, and stays on it when a clean-up pass merges it with another vertex (`mergedPosition`). Opening rules (`setOpeningRules`, `staysOpen`): ENGINE_CONTRACT section 10. See "Openings and rims" below. | Loop strokes; openings and the symmetry cut. |
| 7 | `autoremesher.cpp`, `parameterizer.cpp`, `framefield.cpp` | Density: the painted multiplier scales the target lengths of the isotropic remesher and the face scaling field of the parameterizer. Both are renormalised once over all islands, so paint moves quads around instead of adding some, and paint that covers a whole island is not cancelled by its own normalisation. | ARCHITECTURE 10.4. `two_spheres` at 4000 with the small sphere painted at 0.5: its median edge is 0.537 (neutral) and 0.544 (ORGANIC) of the unpainted value. |
| 8 | `singularitysimplifier.cpp` | **Not adopted**, see below. | |
| 9 | `framefield.cpp` | **Not adopted**, see below. | |
| 10 | `parameterizer.cpp` | `computeFaceScalingField` ends by scaling the field so that it asks for as many quads as a field of ones. The curvature reference stays upstream's mean; the percentile part was measured and not adopted, see below. | Upstream's field sat at its upper limit on most of a surface with features, so the quads came out up to three times too large. First solve, faces over target: blob 0.59 to 0.73 before, 1.08 to 1.18 after; `eye_in_head` 0.61 to 0.73 before, 1.05 to 1.14 after; cube 0.36 to 0.57 before, 0.72 to 1.05 after. The cube is fitted in one or two solves where it took two or three. |
| 11 | `log.h` (new), the `.cpp` files of the core that print, `third_party/isotropicremesher/isotropichalfedgemesh.cpp` | Every line that upstream wrote to stderr in a normal build goes through `AUTO_REMESHER_LOG`, which prints only when `RETOPRO_ENGINE_LOG=1`; the phase report of `autoremesher.cpp` asks `verboseLog()` itself. The vendored remesher got the same test in front of its two messages (the file keeps upstream's CRLF line ends). Lines inside upstream's `#if AUTO_REMESHER_DEBUG` are untouched. | ENGINE_CONTRACT section 12. Upstream wrote a line per vertex of every boundary loop. |

#### Openings and rims (change 6, `quadextractor.cpp`)

- `staysOpen()`: a boundary loop of the extracted mesh stays open when at least half of its vertices lie within one
  working-mesh edge of a boundary edge of the working mesh (keep openings), or when two consecutive vertices lie within
  a quarter of a working-mesh edge of the cut plane. Otherwise it is filled when it has at most 65 edges, as upstream
  does with every loop.
- Pocket rule (ours, beyond the contract's text): a loop along a boundary of the working mesh that is shorter than
  half of that boundary is filled like any artefact, under both rules. The extraction sometimes leaves a hole of
  three to eight edges right beside a rim, which by the letter of the rules is "on the boundary" and "on the cut".
- `fillRimDents()`: where faces at the rim were lost (mostly by `removeNonManifoldFaces`), up to eight vertices of the
  next row had become boundary vertices. The dent is closed with a row of quads and the missing vertices are put
  back on the boundary of the working mesh.
- `dissolveRimVertices()`: a rim vertex that belongs to one face with more than four sides, and lies within 0.3
  working edges of the line between its rim neighbours, is taken out of that face. Upstream instead collapsed the
  edge between two such pentagons, which pulled a rim vertex half an edge inwards (half blob, ORGANIC, 300 quads:
  one cut vertex 0.52 working edges off the symmetry plane).
- `cleanupTriangles()` and `mergeSharedFiveEdgeFaces()`: when one of the two vertices that are merged lies on the
  border, the new vertex takes its position instead of the middle.
- `snapRim()`, last step of `extract()`: the boundary vertices of loops that stay open are put on the boundary of
  the working mesh when they are within half a working edge of it, unless that shortens a rim edge to less than a
  quarter.

Measured on 84 runs (`bowl` with keep openings, the half blob with keep openings, the half blob with the cut plane
1,0,0,0 and keep openings off; neutral and ORGANIC; 14 counts from 300 to 5000): without these repairs 4 runs had a
fault, 16 rim vertices were off the boundary, the worst by 0.87 working edges. With them: no fault, no vertex off the
boundary, one boundary loop in every run, every face a quad, cut vertices within 4e-15 edges of the plane.

Vertices on a Loop stroke in the clean-up passes (`mergedPosition`, used by `cleanupTriangles`,
`mergeSharedFiveEdgeFaces`, `collapseThreeValenceDiagonals` and `collapseThreeValenceCorners`): upstream closes a strip
of quads between two triangles by merging the two ends of every rung in the middle. When the strip ran along a Loop
stroke, the edge loop ended up half an edge beside its stroke for the length of the strip. Loop coverage before and
after on the same runs: the ring on the lid of `eye_in_head`, neutral, 2000: 0.71 to 1.00; blob rings, worst of 12
runs: 0.84 to 1.00; band round the cube, worst of 6: 0.955 to 0.983.

#### A fault of upstream that is fixed here

`QuadExtractor::fixHoleWithQuads()` left the last three or four vertices in `hole` after it had added the last
triangle or quad. `fixHoles()` then saw a loop of four and called it again, which added the last quad a second time:
two identical faces, four edges with three faces each. `hole.clear()` after the last face. Before: 4 non-manifold
edges in unguided cube (neutral, 8000) and `two_spheres` (ORGANIC, 8000), up to 4 in guided blob and cube runs, up to
16 on `thin_plate`. After: 0 in every run of every scene, guided and unguided.

#### Measured and not adopted

| # | Change | Result |
|---|---|---|
| 8 | `SingularitySimplifier`: `std::fabs` of the dihedral angle when sharp corners are marked, as the other stages do. | Guided figures unchanged. Irregular vertices of the cube in six runs 12, 33, 28, 10, 12, 20 before and 39, 34, 130, 10, 12, 32 after; `thin_plate` 104, 50, 94, 40, 192, 134 before and 300, 694, 181, 155, 94, 176 after, with more boundary edges. Dropped. |
| 9 | `FrameField`: certainty divided by its 95th percentile (clamped to 1) instead of its maximum. | Flow error of the capsule helix, median 9.24 to 11.12 and worst 10.85 to 13.04; sphere 3.35 to 3.78; worst loop coverage of the blob 0.76 to 0.61 and of the cube 0.98 to 0.88; more irregular vertices without strokes (sphere 8, 8, 16, 8, 8, 24 to 10, 26, 40, 10, 20, 36). Density slightly better (0.68 to 0.54). Dropped. |
| 10, first half | `computeFaceScalingField`: 75th percentile of the curvature as reference instead of the mean. | No gain on smooth shapes over the renormalisation alone (flow, loop and density figures within noise), worse on `thin_plate` (boundary edges of six runs 513 against 404). Dropped; the renormalisation is in. |

#### How the changes were checked against the unmodified core

`dev/core_driver.cpp` was first linked against the untouched files of the commit above. 25 cases (sphere, capsule,
blob, cube and an open plane at several counts and presets, a mesh of four islands, one thread, repeated solves),
quads and working mesh compared byte for byte, with keep openings off:

- with changes 1 to 7 and 11 in place and no strokes: 25 of 25 identical. That is the proof that the split of
  `remesh()` and everything the guides added change nothing when there is no guide;
- now: the 12 cases with adaptivity 0 are identical except one, which differs by exactly one face, the duplicate quad
  described above. The 13 cases with adaptivity above 0 differ through change 10, as intended.

Known limits that are upstream's and remain:

- A closed plate about as thick as a quad (`thin_plate`, 0.04 thick, quad edges of 0.03 to 0.06) comes out with
  holes of more than 65 edges at some settings. One solve at scaling 1, HARD_SURFACE and neutral at 2000, 4000 and
  8000, boundary edges: the unmodified core 0, 59, 0, 0, 0, 125 (with 12 and 44 non-manifold edges in two runs, and
  0.15 to 0.36 of the wanted faces); now 0, 130, 0, 0, 25, 102 (no non-manifold edge, 0.78 to 1.24 of the wanted
  faces). With the count fitted as the wrapper does it: 0, 298, 151, 0, 104, 0, and 1.46 times the wanted faces in
  the second run.
- Coarser paint is weak: asked 2.0, got 1.27 on the sphere at 4000.
- Irregular vertices of the cube depend strongly on the working mesh (8 to 109 in six runs).

### Files we added

| File | Purpose |
|---|---|
| `include/retopro/core_api.h` | interface between the core and its callers (ARCHITECTURE section 10.2) |
| `src/AutoRemesher/core_api.cpp` | `retopro::CoreSession`: checks the input, converts strokes, runs `buildWorkingMesh()` once and `solve()` as often as asked |
| `src/AutoRemesher/guides.h`, `guides.cpp` | change 2 |
| `src/AutoRemesher/log.h` | change 11 |
| `include/AutoRemesher/Guides`, `include/AutoRemesher/Log` | forwarding headers for the two, in upstream's style |
| `dev/core_driver.cpp`, `dev/CMakeLists.txt` | the core-only driver that the measurements and `tests/engine/test_core_guides.py` use; never shipped |

## Other vendored code (unmodified)

| Folder | Version | Licence | Copied |
|---|---|---|---|
| `third_party/meshoptimizer` | 1.2, as vendored by AutoRemesher | MIT, `LICENSE.md` | everything upstream vendors; `simplifier.cpp` and `indexgenerator.cpp` are compiled |
| `third_party/eigen` | 5.0.1, as vendored by AutoRemesher | MPL-2.0 and others, `COPYING.*` | `Eigen/` and `COPYING.*` only. `bench/` (GPL) and `unsupported/` are left out on purpose |
| `third_party/onetbb` | 2023.3.0, https://github.com/uxlfoundation/oneTBB, archive `v2023.3.0.tar.gz`, SHA-256 `f2d7d19d8ae965723bf28d39325c29b1eee4c2f7529adbd8a5853017014e0c20` | Apache-2.0, `LICENSE.txt`, `third-party-programs.txt` | `CMakeLists.txt`, `cmake/`, `include/`, `integration/`, `src/tbb/`, licence files |
