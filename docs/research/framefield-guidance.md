# Steering AutoRemesher's edge flow with guide strokes

Source: AutoRemesher commit 1068b15, `src/AutoRemesher/`. Line numbers refer to the unmodified files.
Work directory: `/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance` (called `WORK` below).

Labels: **[RAN]** = built and measured here. **[READ]** = from reading the code only. **[INFERRED]** = my reasoning, not tested.

## 1. Answer

Guide strokes work with this engine. I built a prototype (a copy of the core plus about 410 lines of new guide code and about 275 changed lines) that does all three kinds of guidance end to end, headless, on Apple Silicon.

| Guide | How | Difficulty | Reliability | Main limit |
|---|---|---|---|---|
| (a) FLOW: edges run parallel to a stroke | Extra rows in the frame-field solve, plus 3 downstream protections | S-M | High when features are 4+ quads wide | Too few quads for the drawn detail; jittery strokes |
| (b) LOOP: an edge loop lies on the stroke | Snap a vertex path of the working mesh to the stroke, then reuse the existing sharp-edge path | M | High for open strokes and loops with radius of 5+ quads; poor under about 3 | Small loops, clean-up passes breaking the loop |
| (c) DENSITY painting | Per-face scale already exists; needs a new size term in the frame field to be effective | S to wire, M to be good | Good on closed organic shapes; weak on flat bounded or tube-like shapes at mild ratios | Engine cannot grade size without adding irregular vertices |

Headline numbers **[RAN]**, mean angle between output edges and stroke, modulo 90 degrees (22.5 = random, 45 = worst):

| Scene (21 runs each: 7 quad counts x 3 sizing settings) | Unguided, median [worst] | Guided, boost 3 | Guided, boost 10 |
|---|---|---|---|
| Capsule, 45-degree helix (fights curvature head on) | 42.95 [43.92] | 9.91 [11.92] | 6.75 [9.70] |
| Sphere, S-curve | 23.89 [30.89] | 3.01 [5.15] | 2.58 [4.66] |
| Head-like blob, 3 small rings | 21.97 [23.20] | 9.26 [17.84] | 9.52 [15.57] |

462 runs in that sweep: no crashes, no holes. Guided blob runs had up to 4 non-manifold edges and up to 10 non-quad faces; the worst unguided runs had 0 and 2.

Pictures: `WORK/img/capsule2k.png`, `WORK/img/blob_loop8k.png`, `WORK/img/density.png`, `WORK/img/loops_density.png` (left to right: unguided, loops, loops plus density).

**The key lesson: constraining the frame field is not enough.** Three later stages undo it unless they are told about the guides (section 3.3).

## 2. The math as implemented

### 2.1 Pipeline and where guides must enter [READ]

`AutoRemesher::remesh()` (autoremesher.cpp:548), per connected island:

1. `resample()` (:304): simplify if over 8x target, then isotropic remesh to triangles with edge about `m_voxelSize`.
2. `Parameterizer::parameterize()` (parameterizer.cpp:294): size field, frame field, singularity simplifier, anisotropy, quad cover.
3. `QuadExtractor::extract()` (quadextractor.cpp:48): trace integer iso-lines, build faces, smooth, about a dozen clean-up passes.

The field lives on the **resampled** mesh, whose triangle edges are about one quad long. Two consequences:
- Strokes must be passed as world-space polylines and projected after `resample()`. Face or vertex indices of the user's mesh are meaningless by then.
- Detail smaller than about one quad cannot be represented.

`Parameterizer`'s constructor already accepts `triangleFieldVectors`, an external per-face field that bypasses `FrameField::create` (parameterizer.cpp:368). `remesh()` always passes `nullptr` (autoremesher.cpp:806-808). It is a usable hook, but it does not avoid the downstream losses, so I do not recommend relying on it alone.

### 2.2 Representation (framefield.cpp:48-64, 98-110)

- **Per face**, 2 unknowns: `(cos 4a, sin 4a)`, with `a` measured from the face's first edge. This is the 4-fold symmetric encoding; the four cross directions are the same value.
- Output is one unit vector per face (:215-221). The other three arms are implied.

### 2.3 Energy (framefield.cpp:173-199)

For each interior edge between faces f and g, with `z` the 2-vector:

    || rotate(z_f) - z_g ||^2       weight exactly 1

`rotate` transports between the two face bases via the shared edge (:186-189). There is **no cotangent or area weighting**. This makes weights easy to reason about: a guide weight of 10 means "ten times one neighbour".

Curvature rows (:191-199): `w_f * || z_f - c_f ||^2`, with `w_f = certainty^2`.
- `c_f` is the dominant eigenvector of a signed dihedral tensor `sum |e| * dihedral * (e e^T)`, summed over the face's three vertices (:112-153).
- `certainty` is the gap between the two largest-magnitude eigenvalues, **divided by the mesh maximum** (:154-158).

**Surprise 1: curvature is only a seed.** The loop at :202-214 runs 5 rounds and, before each solve, resets the curvature targets to the *previous solution*. Real curvature enters only in round 0. Later rounds say "stay near where you were". A guide written the same way would drift, so guide rows must keep their target fixed.

**Surprise 2: curvature is weak and fragile.** **[RAN]** (own reimplementation of the formula in Python, `WORK/cert.py`) Median row weight:

| Mesh | Median weight | 95th percentile |
|---|---|---|
| Capsule | 0.32 | 0.49 |
| Sphere | 0.058 | 0.26 |
| Head-like blob | 0.0034 | 0.064 |
| Same blob, ONE vertex pulled out 25% | 0.00001 | 0.0002 |

One spike effectively switches off curvature alignment for the whole island. Dividing by a percentile rather than the maximum would fix it. For guides this is good news: they win easily.

There is no "constraint ratio" parameter in this version. That belonged to old releases (CHANGELOGS, 1.0.0-alpha.3).

### 2.4 Sharp edges

- **Field** (:101-110): a face with an edge over the threshold, or a boundary edge, is locked to that edge as an exact constraint. If a face has two such edges, the last one wins.
- **Cover** (quadparameterizer.cpp:80-94, 573-587): if that edge is within 10 degrees of a field arm, the crossing coordinate is made **equal at both ends and an integer**. That is exactly "a quad edge line must lie here", which is what LOOP guides need. The machinery already exists.
- **Resampler** (isotropichalfedgemesh.cpp:806-856): marks feature vertices, which are not collapsed or projected. But `shiftVertices()` still relaxes them, because the check is commented out (isotropicremesher.cpp:483-484).

**Upstream bug [RAN]:** the simplifier tests `normalAngle(c) >= threshold` without an absolute value (singularitysimplifier.cpp:164). `normalAngle` is negative on convex edges, so convex sharp edges are never protected. `WORK/signtest.cpp`: a 90-degree convex ridge gives -90 and reads "not sharp", while the field code reads "sharp".

**Upstream weakness [RAN]:** sharp edges are not kept. On a cube at `sharp=60`, the true cube edges were a median 0.41-0.43 quad lengths from the nearest output edge (max 0.85). The final smoothing locks only open boundaries (quadextractor.cpp:1565-1575). The "held curves" change in section 4 is the natural fix, but I did not test it on sharp edges.

### 2.5 Singularities (singularitysimplifier.cpp)

They are not placed explicitly. They emerge where the smooth field's quarter-turn mismatches do not sum to zero around a vertex (:81-130). `simplify()` (:397) then takes nearby pairs with opposite charge, up to 6 face hops apart, and re-solves the angles in a region of `hops + 6` rings by pure averaging (:361-382). Only sharp faces and the region border are frozen (:307-318). **It knows nothing of curvature or guides**, so it can erase them.

### 2.6 Size: target count, adaptivity, anisotropy

- Target quads Q becomes 2Q triangles; `m_voxelSize` is the edge of an equilateral triangle of that area (autoremesher.cpp:157-165).
- Quad size per face is `scaling * averageEdgeLength * faceScaling * directional` (quadparameterizer.cpp:665, 473-479).
- `faceScaling` comes from curvature adaptivity, clamped 0.3-3 (parameterizer.cpp:223-292). It is **not normalized**, and uses a different formula from the resampler's own adaptive lengths (autoremesher.cpp:330-451).
- Anisotropy gives a U/V stretch from smoothed curvature, aspect capped at 2.3 (parameterizer.cpp:146-219).

**[RAN]** Faces produced / requested, unguided, median:

| adaptivity, anisotropy | Capsule | Sphere | Blob |
|---|---|---|---|
| 0, 0 | 0.77 | 0.78 | 0.79 |
| 0.5, 0 | 0.78 | 0.81 | 0.56 |
| 1, 1 (upstream default) | 0.83 | 0.78 | **0.39** |

The addon should compensate, or rerun once with a corrected target.

### 2.7 Parameterization and rounding (quadparameterizer.cpp:447-608)

1. Comb the field along a face spanning tree (:190), record quarter-turns per edge (:220), cut the surface along seams (:375).
2. **Curl correction** (:267-373): rotates the field by up to 0.3 rad (17 degrees) and rescales by up to 1.5x to make it integrable. The regularizer is only 1e-4, so it moves freely. Only sharp faces are anchored.
3. Unknowns: (u, v) at every corner, plus integer translations at seams. Energy: for each triangle edge, `(du - field.edge / size)^2`, weighted by quad area (:480-486).
4. Translations have period 2 (:470), so singular vertices land on integer points. Hard edges have period 1.
5. Constraints are eliminated exactly. Then **every integer is rounded at once** and the system re-solved (mixedintegerleastsquares.cpp:449-487; the threshold is always 1.0, larger than any possible distance of 0.5). It is quick, but not the greedy rounding found in papers.

Edges follow the field because the integer lines of u and v are traced as quad edges and grad u, grad v fit the field in a least-squares sense. Where the field is not integrable, the misfit is spread out as angle and size error.

## 3. Design (a): FLOW guides

### 3.1 New module

`guides.h/.cpp` (prototype in `WORK/guides_src/`):

```cpp
struct GuideStroke { enum Kind { Flow, Loop }; Kind kind; std::vector<Vector3> points;
                     bool closed; double weight; double radius; };
struct FaceGuides  { std::vector<Vector3> direction; std::vector<double> weight, falloff; std::vector<char> hard; };
void projectGuides(const SurfaceMesh&, const std::vector<GuideStroke>&, const GuideSettings&, FaceGuides*);
```

`projectGuides`, per stroke:
1. Low-pass the stroke (section 3.4), resample at half an edge length, take tangents.
2. Seed from the faces nearest the samples, then **flood over face adjacency** while inside the radius and while normals agree. Flooding, rather than a plain distance test, is meant to stop a stroke on one side of a thin wall reaching the other. Thin walls were not tested.
3. Falloff `(1 - (d/r)^2)^2`. Project the tangent into the face and add `weight * falloff * (cos 4a, sin 4a)` to an accumulator.
4. The normalized sum is the direction and its length is the weight. Strokes crossing at 90 degrees reinforce; strokes that disagree cancel and lose influence without special handling.

### 3.2 Frame field (framefield.cpp)

After sharp locking (:110) and before `system.solve` (:201):

```cpp
if (guides->hard[f] && !locked[f]) { periodic[2*f] = gx; periodic[2*f+1] = gy; locked[f] = 1; }   // on the stroke
certainty[f] *= 1.0 - guides->falloff[f];                                                          // after :158
if (!locked[f] && guides->weight[f] > 0) {                                                         // target stays fixed for all 5 rounds
    system.addEnergy({{2*f,   1.0}}, gx, guides->weight[f]);
    system.addEnergy({{2*f+1, 1.0}}, gy, guides->weight[f]); }
```

Priority: **sharp edges > guides > curvature.** Sharp edges stay locked. Guides fade out curvature inside their radius. Beyond it, smoothness carries the influence outward.

Soft versus hard **[RAN]**, field error in degrees inside the radius at 2000 quads:

| Weight | Plane | Capsule | Sphere | Blob |
|---|---|---|---|---|
| unguided | 30.0 | 44.0 | 18.3 | 21.9 |
| 0.1 | 3.6 | 33.6 | 4.0 | 17.8 |
| 1 | 0.9 | 8.8 | 1.0 | 4.0 |
| 10 | 0.3 | 1.7 | 0.5 | 2.7 |
| 100 | 0.1 | 0.4 | 0.5 | 2.9 |
| 10 + hard lock | 0.3 | 1.7 | 0.6 | 2.8 |

Hard locking adds nothing over a soft weight of 10. **Ship soft weights** and map a "strength" slider to about 0.1-30 on a log scale.

### 3.3 The three downstream protections

1. **Simplifier**: freeze guided faces in `cancelPair` (:308). Blob: field error stays 2.9 with it, jumps to **15.6** without.
2. **Curl correction**: add the guide weight to the rotation regularizer (:338). Capsule: 1.4 with, **18.2** without. Plane: 0.3 with, **17.5** without.
3. **Cover solve**: multiply the data weight at :483 by `1 + boost * falloff`. Capsule at 2000 quads: final edge error 15.4 at boost 0, 7.4 at boost 10. The cost is more distortion elsewhere (95th percentile aspect 1.8 to 2.2). Suggested default 3.

### 3.4 Stroke smoothing is required

**[RAN]** Sphere at 5000 quads (quad edge about 0.055), Gaussian noise added to stroke points, error measured against the clean stroke:

| Noise (world units / quad edges) | No smoothing | Smoothing |
|---|---|---|
| 0 | 2.9 | 3.3 |
| 0.005 / 0.09 | 6.4 | 3.1 |
| 0.015 / 0.27 | 18.7 | 7.8 |
| 0.03 / 0.55 | 19.9 | 13.9 |

At the two higher noise levels, unsmoothed strokes also created 53-77 singularities instead of 8. Tangents need a filter of about one quad edge; loop positions need a lighter one, because the full filter shrinks small loops. The Blender side should smooth strokes too.

### 3.5 Failure modes
- Fewer than about 4 quads across the drawn feature. Blob median error by quad count: 15.2 at 1000, 9.8 at 2200, 6.1 at 11000.
- Strokes meeting at about 45 degrees: 9.4 degrees mean error, a compromise near the crossing. The UI should warn.
- Many closed strokes need many irregular vertices (blob: 8 to about 26-30) and can leave coarse patches between them, such as on the nose in `img/loops_density.png`, middle. Density painting repaired this.

## 4. Design (b): LOOP guides

I built and compared both options.

**Option 1, soft iso-line rows, no mesh change.** For each stroke add one integer unknown K, and for each sample a row "interpolated coordinate = K", carried across faces by the known quarter-turns and seam translations. About 45 lines in `solveQuadCover`.

**Option 2, embed and reuse the sharp-edge path (recommended).** After `resample()` (autoremesher.cpp:687-694):
1. Find a shortest vertex path near the stroke on the working mesh; drop corners that would flatten a triangle.
2. Move those vertices onto the stroke; relax two rings around them. No triangle is cut, so no slivers and no connectivity change.
3. Pass the path edges as an extra "hard edge" set to `FrameField::create` (:104) and `edgeConstraint` (quadparameterizer.cpp:83). The existing constraints do the rest.
4. In `smoothAndProject` (quadextractor.cpp:1541), let vertices that start on an embedded curve slide only along it.

Cutting the mesh along the stroke, as the brief suggested, is not needed.

**[RAN]** Share of the stroke with an aligned output edge within 0.15 quad edges, 21 runs each, median [worst]:

| Method | Capsule, tilted ring | Blob, 3 rings |
|---|---|---|
| Unguided | 0.28 [0.15] | 0.15 [0.05] |
| Option 1, boost 3 | 1.00 [0.78] | 0.39 [0.12] |
| Option 2, boost 3 | 1.00 [1.00] | 0.97 [0.73] |

Other option 2 results at 5000 quads:
- Open stroke, and two loop strokes crossing at 90 degrees: 1.00.
- Band around a cube, crossing 4 sharp edges: 0.95.
- Two rings with gaps down to 0.4 quad edges: both kept, but as thin quads (aspect about 3).

Loop radius limit (sphere):

| Radius in quad edges | On-stroke share |
|---|---|
| 5.5 | 0.94-1.00 |
| 3.6 | 0.93-0.94 |
| 2.2 | 0.43-0.71 |
| 1.5 | 0.11-0.22 |

**How reliable is it, honestly?** Good for eye, mouth, wrist or collar loops at sensible density. Not a guarantee. Clean-up passes run after the constraint and can merge or collapse edges on a loop; worst blob case was 0.73, and one final-configuration blob run gave 0.80. For a firm promise those passes must skip edges on held curves. That is more work across roughly a dozen functions and I did not do it. Also not done: freezing embedded-path faces in the simplifier through `m_sharpCorner` (they are frozen in practice because the guide falloff covers them).

Rating: **M**, roughly the same size as (a) again.

## 5. Design (c): DENSITY painting

**Wiring (S).** Multiply `faceScalingField` by the painted multiplier before the cover solve (parameterizer.cpp:353), apply the same multiplier to `vertexTargetLengths` in `resample()` (:331-451), and renormalize both so the total budget is unchanged. `averageEdgeLength()` is not a valid base size once the mesh is graded, so pass an absolute size.

**That alone disappoints.** The resampled mesh follows the paint closely, but the quads do not. Grading quad size requires irregular vertices, and the frame field does not know about size. (`computeConformalScaling`, a related idea in the opposite direction, is present but commented out at parameterizer.cpp:388.)

**Fix (M): tell the field about size.** For quad edge length e^phi, a consistent field must turn by -(phi_b - phi_a) * (cot A + cot B)/2 across edge ab. In framefield.cpp after :186:

```cpp
transport += kSymmetry * dual * (logSize[b] - logSize[a]);   // dual = half the cotangent sum of edge ab
```

The solver then places the needed irregular vertices itself. The simplifier must be frozen where size changes.

**[RAN]** Achieved edge-length ratio inside/outside the painted area, 8000 quads:

| Asked | Sphere, without / with | Blob, without / with | Plane | Capsule |
|---|---|---|---|---|
| 0.5 | 0.88 / 0.64 | 0.68 / 0.49 | 0.76 / 0.76 | 0.66 / 0.66 |
| 0.35 | 0.71 / 0.38 | 0.57 / 0.39 | 0.68 / 0.68 | 0.56 / 0.56 |
| 0.25 | 0.57 / 0.28 | 0.65 / 0.29 | 0.65 / 0.49 | 0.49 / 0.49 |
| 2.0 (coarser) | 1.15 / 1.32 | 1.35 / 1.06 | 1.21 / 1.21 | 1.20 / 1.20 |

- Finer painting works well on closed organic shapes, where the term helps most.
- On the plane and capsule it changes nothing until the ratio is extreme.
- **Coarser painting is unreliable**, and on the blob the new term made it worse. Offer "finer" first.
- These ratios are not corrected for each shape's natural variation (0.90-1.11 with no paint).

**Density and loops together are the best result.** Blob, final configuration:

| Quads asked | Loops only: error / on-stroke | Loops + paint | Non-quads |
|---|---|---|---|
| 3000 | 12.4 / 0.98 | 5.7 / 1.00 | 6 to 0 |
| 8000 | 6.7 / 0.98 | 4.7 / 1.00 | 2 to 2 |

Worth considering: automatically refine around small loops. **[INFERRED]** It should also rescue loops below the radius limit.

## 6. Acceptance metric and test scenes

Implemented in `WORK/measure.py`.

**Flow error**: for every output edge whose midpoint is within r of a stroke and on the same side of the surface, take the angle to the nearest stroke tangent in the tangent plane, fold modulo 90 to 0-45, and average weighted by length. Always report guided against unguided, and measure against the *intended* stroke rather than a jittery one.

**Loop coverage**: share of stroke samples with an output edge within 0.15 quad edges and 20 degrees.

**Stage breakdown**: the same angle for the field, after the simplifier, after curl correction, and for the UV gradients. This is what located the three losses.

Proposed pass criteria (my suggestion, set from the data above):

| Check | Pass |
|---|---|
| Flow error, capsule helix | <= 12 degrees at every tested count (unguided about 43) |
| Flow error, sphere S-curve | <= 6 degrees |
| Field error | <= 3 degrees (**not met** in some blob runs, up to about 5) |
| Loop coverage, radius >= 5 quad edges | >= 0.95 |
| Holes on closed input; crashes | 0 |
| Non-manifold edges | 0 (**not met today** in some guided blob runs) |
| Non-quads | <= 0.5% (**not met** in some low-count blob runs) |

Minimal scenes, generated by `WORK/scenes.py`: capsule with 45-degree helix (smallest single test), sphere with S-curve, blob with three rings, capsule with a tilted ring for loops.

## 7. Other findings the plan should know

- **Results are not repeatable by default [RAN].** The unmodified core gave different output files for identical input on the plane and sphere; the resampled mesh was identical. Setting `VECLIB_MAXIMUM_THREADS=1` made 4 of 4 runs identical, so the cause is multithreaded Accelerate. Use that, or Eigen's own solver, for tests.
- **Speed [RAN]**, blob, whole pipeline: 5000 quads 0.5 s; 20000 1.4 s unguided, 2.0 s guided; 50000 3.2 s unguided, 5.0 s guided. Most of the guide cost is my brute-force nearest-face search; the repo already has a box tree that can replace it.
- **TBB is easy to drop.** I built with a small shim over Apple's libdispatch (`WORK/shim`). My timings and results use that shim, not real TBB.
- **Islands**: every island currently sees every stroke, so a stroke on an eyelid can also grab a separate eyeball. Store the mesh part each stroke was drawn on and filter by it. **[INFERRED]**

## 8. Not tested

- Real sculpts, noisy scans, thin walls, multi-part meshes, symmetry. All scenes are smooth and synthetic.
- The 462-run sweep predates stroke smoothing and the size term. The final configuration was spot-checked on about 13 runs, not swept again.
- Held curves for real sharp edges; protecting loops inside the clean-up passes; Windows and Linux.

## 9. Suggested build order

1. Flow guides with all three protections and stroke smoothing.
2. Metric and scenes as an automated test, single-threaded solver.
3. Loop guides by embedding.
4. Density painting with the size term, finer only.
5. Clean-up passes that respect loops; upstream fixes (sign bug, percentile normalization, count normalization). These could be offered back to the project.

## 10. Reproduce

```
WORK/mkproto.sh                                   # pristine copy + guides_src + patch.py -> ar_proto
WORK/ar_proto scenes/blob.obj scenes/blob_loop.strokes out/x quads=3000 weight=10 boost=3 sizing=1,0,0.1,.55,.5
python3.13 WORK/measure.py out/x scenes/blob_loop.strokes
```

- Full diff: `WORK/guides_prototype_full.patch` (applies to the unmodified core).
- Experiments: `exp1.py` weights, `exp2.py` loops, `exp3.py` 462-run sweep, `exp4.py` conflicts and limits, `exp5.py` jitter, `exp6.py` final configuration, `density.py`, `cube.py`, `cert.py`.
- `python3.13` is Blender's bundled interpreter. The scratchpad is temporary: copy `guides_src/`, `patch.py`, `scenes.py` and `measure.py` into the project if this route is chosen.
