# Guided quad remeshing: guide semantics, fallback engine, UX

Labels: **[RAN]** built or executed here. **[READ]** read in source code or an official page. **[SEARCH]** seen only through a search-result summary, page not opened or blocked. **[INFER]** my reasoning.

Work dir: `/private/tmp/claude-501/s/798345119775/scratchpad/work/alt-engines` (`gen.py`, `snap.py`, `meas.py`, `run_qw.sh`, `bl.py`, `im-headless/patch.py`, `repos/`, `t/cmp.png`).

---

## 0. Recommendation

1. **Guide meaning for v1:** a stroke is a *direction* hint: "edges run along this line". It is soft, with one global **Guide Strength** slider and influence that fades with distance. Add one per-stroke switch, **Edge Loop** (hard): "put an actual edge here". This is the common split: Mudbox names it soft/hard, Instant Meshes ships it as comb/edge brush, ZBrush spans it with a single slider.
2. **Primary engine:** stay with the AutoRemesher fork. Its frame-field solver already has both the hard and the soft row type needed (section 4.1).
3. **Fallback engine:** **Instant Meshes** (BSD-3). Soft and hard stroke constraints already exist; I got them running headless on arm64 with a ~35-line patch, about 0.3 s on an 86k-triangle mesh. Its cost is many irregular vertices.
4. **Second option, for exact loops:** **QuadWild Bi-MDF** (GPL-3, actively maintained). Best adherence and clean layouts in my tests, but 3-16 s, no direct face-count target, and it failed on two flat-plane cases.
5. **Direct precedent to study:** QuadForge (GPL-3, Aug-Oct 2026) already ships grease-pencil/curve guides in a free Blender addon.

---

## 1. How established tools treat guides

| Tool | Guide input | Meaning | Control | Source |
|---|---|---|---|---|
| ZBrush ZRemesher | ZRemesher Guide brush curves | Low strength = "guides"; high = "rules"; at 100 it "forces" partial or complete edge loops at the curve | Curve Strength slider | [Using Curves](https://help.maxon.net/zbr/en-us/Content/html/user-guide/3d-modeling/topology/zremesher/using-curves/using-curves.html), [Hard Surfaces](https://help.maxon.net/zbr/en-us/Content/html/user-guide/3d-modeling/topology/zremesher/hard-surfaces/hard-surfaces.html) [READ] |
| Mudbox | Curves on the mesh | **Soft**: "basic direction of the edge flow without plotting a specific edge". **Hard**: "an important edge" | Two curve colours | [Retopologize window](https://download.autodesk.com/global/docs/mudbox2014ext/en_us/files/Retopologize_window.htm) (2014 docs) [READ] |
| Instant Meshes | Orientation comb; edge brush | Comb: "local adjustments to the orientation field". Edge brush: "specify edges paths of the output mesh". Plus singularity attractor and scare brushes | Per-tool | tooltips, `src/viewer.cpp:404-487` [READ] |
| Exoside Quad Remesher | Material boundaries, normal splits, hard edges by angle; density via vertex colour | Guide = "where we want to get an EDGE LOOP" | On/off per source | [User doc PDF 1.3](https://www.exoside.com/quadremesherdata/QuadRemesher_1.3_UserDoc.pdf) [READ] |
| Houdini Quad Remesh | Per-primitive vector attribute | Soft; zero vector = unguided, solver fills in | Weight, Mask, Mode (Add/Over) | [SOP docs](https://www.sidefx.com/docs/houdini/nodes/sop/quadremesh.html), [SideFX staff post](https://www.sidefx.com/forum/topic/93222/) [READ] |
| Cinema 4D Remesh | "Flow Splines" drawn with Sketch | Flow orients to the spline, "not always perfectly" | Density Map 25-400% | [Object Properties](https://help.maxon.net/c4d/en-us/Content/html/OREMESH-ID_OBJECTPROPERTIES.html) [READ] |
| 3DCoat Autopo | Flow guides, incl. "Through" guides that slice through the model and form complete loops around a limb | Approximate | Density mask | [Autopo parameters](https://3dcoat.com/documentation/?p=2321), [test session](https://3dcoat.com/documentation/?p=10400) [READ] |
| Maya Retopologize | Hard edges, edge component tags, edges by angle, symmetry. I found no guide curves in the docs that surfaced | Feature preservation | Toggles | [Options](https://help.autodesk.com/cloudhelp/ENU/MayaCRE-Modeling/files/GUID-8B176ACA-FBEA-4756-B55E-130AD3E75BA9.htm) [SEARCH] |
| Blender QuadriFlow | None | n/a | sharp, boundary, symmetry, face count | operator properties listed in Blender 5.3.1 [RAN] |

Details that matter:

- **Quad Remesher has no user-drawn curves** in the current published 1.3 PDF: "Curves (WIP)... not yet implemented". The wording still refers to version 1.0, so I cannot exclude a later undocumented change.
- **Houdini:** as of the H21 thread there is no curve input; users convert curves to the attribute and ask for an "absolute" curve guide ([thread](https://www.sidefx.com/forum/post/450104)). H22 adds a Rectangular mode, frame-field smoothing and minimum quads per component; no curve guide is listed ([H22 news](https://www.sidefx.com/docs/houdini/news/22/model.html)). [READ]
- **Defaults:** I could not confirm ZBrush's default Curve Strength. Third-party tips disagree (15-30 at [Novedge](https://novedge.com/blogs/design-news/zbrush-tip-zremesher-guide-curves-for-directed-edge-flow) versus 40-80 elsewhere on the same site [SEARCH]). Quad Remesher: Adaptive Size 50%, density paint 0.25x-4x [READ].

### What users are told, and complain about

- Fewer guides work better. The [ZRemesher reference](https://help.maxon.net/zbr/en-us/Content/html/reference-guide/tool/polymesh/geometry/zremesher/zremesher.html) says the higher the strength, the fewer curves to draw [SEARCH]. A ZBrushCentral moderator: guides are "quick suggestions for general polyflow, and become less effective the more there are" ([thread](https://www.zbrushcentral.com/t/zremesher-ignoring-guides-with-curve-strength-at-100/436054)). [READ]
- That thread's complaint is **silent failure**: strength 0 and 100 gave identical output with many guides.
- Rings at eyes, no crossing lines, room between lines (3DCoat test session). Guides that stop short can twist loops (3DCoat parameters page).
- A **closed ring at strength 100 is ZBrush's documented cure for spirals** on limbs ([Spirals](https://help.maxon.net/zbr/en-us/Content/html/user-guide/3d-modeling/topology/zremesher/spirals/spirals.html)). [READ]
- ZRemesher 4 **Fast Retry** reuses stored data when only curves, strength or count change ([ZRemesher 4.0](https://help.maxon.net/zbr/en-us/Content/html/user-guide/3d-modeling/topology/zremesher/zremesher-4-0/zremesher-4-0.html)). [READ]

### 2025-2026 Blender addons

- [QuadForge](https://github.com/nerdrx/quadforge): GPL-3, created 2026-08-09, v0.6.2, 3 stars. Curve and Grease Pencil guides, Preview Flow, Opening Rings, density paint, exact symmetry, presets, LODs. [READ, not run]
- [QRemeshify](https://github.com/ksami/QRemeshify): GPL-3 wrapper of QuadWild Bi-MDF, 1318 stars, last push Oct 2024. Guides are seams, sharp edges, material and face-set boundaries, not strokes. README lists Windows, "still testing Linux and macOS". [READ] Superhive average 2 from 8 ratings [SEARCH].
- [OpenRetopo](https://github.com/Guillermode20/OpenRetopo): GPL-3 Rust reimplementation of Instant Meshes, Nov 2026. README is internally inconsistent about how much is finished. [READ]
- [RetopoForge](https://github.com/tuandat1601/RetopoForge): MIT, QuadriFlow plus bake; guide curves on its roadmap. [READ]
- [NKZ Retopia](https://indietooling.com/posts/nkz-retopia-blender): manual, sketch-to-grid, one spine stroke makes every ring down a limb, colour-coded quality map. [READ]
- QuadSketch and TopoPen: stroke-driven manual tools; product pages returned 403. [SEARCH]
- "Autoremesher Quad" ($29) and "AutoRemesher NOW!" ($15) already sell AutoRemesher-style wrappers on Superhive. [SEARCH] Avoid an AutoRemesher-derived name. [INFER]

---

## 2. Open-source engines

Repo metadata from the GitHub API on 2026-12-23; licences read from the repos unless noted.

| Engine | Licence | Direction constraints | Last push | Fit |
|---|---|---|---|---|
| [Instant Meshes](https://github.com/wjakob/instant-meshes) | BSD-3 | **Yes**, orientation and position, per vertex; not exposed on its CLI | 2022-01 (code 2019) | **Fallback** |
| [QuadWild Bi-MDF](https://github.com/cgg-bern/quadwild-bimdf) | GPL-3 | `.sharp` feature edges (hard); `.rosy` full external field | 2026-12-16 | Optional exact-loop engine |
| [QuadWild](https://github.com/nicopietroni/quadwild) | GPL-3 | Same family; the fork exists partly to drop the Gurobi requirement | 2022-09 | Superseded by the fork |
| [QuadriFlow](https://github.com/hjwdzh/QuadriFlow) | BSD-3 | Internal `mCQ/mCQw/mCO/mCOw` arrays, filled only for boundaries by callers | 2019-12 | No gain over Instant Meshes |
| QuadriFlow in Blender | GPL-2+ wrapper | **None**: struct has only verts, faces and flags ([capi header](https://raw.githubusercontent.com/blender/blender/main/intern/quadriflow/quadriflow_capi.hpp)) | current | Unguided last resort |
| [libigl](https://github.com/libigl/libigl) | MPL-2, plus copyleft parts | Constrained N-RoSy and MIQ live in the CoMISo-dependent copyleft module | 2026-12 | Building blocks |
| [Directional](https://github.com/avaxman/Directional) | MPL-2 file headers; no LICENSE file at root | **Yes**, soft and hard, per space | 2026-07 | Field-solver reference |

Notes:

- **CoMISo/MIQ:** CoMISo is GPL ([RWTH](https://www.graphics.rwth-aachen.de/software/comiso)) [SEARCH]; the copy vendored in quadwild-bimdf is GPL-3 [READ]. libigl lists `igl/copyleft/comiso` as copyleft ([licence page](https://libigl.github.io/license)). In the libigl master I cloned that directory is absent; only `cmake/recipes/hunter/comiso.cmake` remains, so current users would need an older tag. I did not trace where it went.
- **Blossom V is not free software.** Always build QuadWild with `-DSATSUMA_ENABLE_BLOSSOM5=0` (`libs/blossom5-cmake/README.md`).
- **Neural methods (NeurCross, QuadGPT, SQuadGen, TopGen):** I found no confirmed released code plus licence. Not candidates for v1. [SEARCH]
- AutoRemesher itself: MIT, last push 2026-12-07.

### 2.1 Instant Meshes: constraint API

`viewer.cpp:2768-2794` turns a stroke into constraints; `batch.cpp` does this only for boundaries. Core lines:

```cpp
tlocal = tangent - tangent.dot(N.col(v)) * N.col(v);  tlocal.normalize();
mRes.CQ().col(v) = tlocal;  mRes.CQw()[v] = 1.0f;           // comb: direction only
if (stroke.first == 1) { mRes.CO().col(v) = curve[i].p; mRes.COw()[v] = 1.0f; } // edge brush
mRes.propagateConstraints(rosy, posy);
```

Build **[RAN]**: cmake 4.5.1 from a venv, vendored TBB, Eigen from the nanogui submodule, no GUI sources, C++14. Compiled first time on arm64; 1.3 MB binary linking only system libraries. The patch adds an `IM_STROKES` file reader.

---

## 3. Measurements [RAN]

Fixtures: flat plane with a 30-degree line; tube with a 35-degree helix (fights curvature); sphere with an off-axis ring; Suzanne voxel-remeshed to 86,352 triangles with a ring round one eye.

- *Angle*: mean of the 4 nearest output edges against the stroke tangent, folded to 0-45 degrees (0 = follows, 22.5 = random).
- *Edge distance*: distance from the stroke to the nearest edge running along it, in output edge lengths (0 = an edge lies on the stroke; about 0.25 is what an unpinned grid averages).
- *Irregular*: interior vertices whose valence is not 4.

| Mesh | Engine, guide | Faces | Irregular | Angle | Edge distance |
|---|---|---|---|---|---|
| Plane | IM none | 6084 | 0 | 30.0 | 9.00 (cap) |
| Plane | IM comb | 6008 | 84 | 4.4 | 0.25 |
| Plane | IM edge brush | 6001 | 102 | 0.6 | 0.00 |
| Plane | AutoRemesher none | 5248 | 4 | 30.0 | 37.07 |
| Plane | QuadWild none | 16149 | 5 | 30.0 | 67.95 |
| Plane | QuadWild feature | **98** | 31 | 15.0 | 3.02 (**failed**) |
| Tube | IM none | 5957 | 9 | 35.2 | 32.40 |
| Tube | IM comb | 6063 | 111 | 6.2 | 0.26 |
| Tube | IM edge brush | 6187 | 160 | 6.9 | 0.04 |
| Tube | AutoRemesher none | 4949 | 1 | 35.0 | 28.94 |
| Tube | QuadWild none | 8740 | 0 | 37.3 | 9.00 (cap) |
| Tube | QuadWild feature | 8240 | 12 | 12.8 | 0.01 |
| Sphere | IM none | 6064 | 132 | 22.7 | 2.71 |
| Sphere | IM comb | 6104 | 167 | 9.2 | 0.32 |
| Sphere | IM edge brush | 6116 | 167 | 6.3 | 0.03 |
| Sphere | AutoRemesher none | 4810 | 18 | 23.3 | 2.04 |
| Sphere | QuadWild none | 11830 | 12 | 22.3 | 4.61 |
| Sphere | QuadWild feature | 11798 | 22 | 7.4 | 0.02 |
| Suzanne | IM none | 2968 | 134 | 23.4 | 0.88 |
| Suzanne | IM comb | 2942 | 125 | 13.6 | 0.31 |
| Suzanne | IM edge brush | 3006 | 156 | 15.4 | 0.12 |
| Suzanne | AutoRemesher none | 1853 | 48 | 25.1 | 1.18 |
| Suzanne | QuadWild none | 13085 | 55 | 22.2 | 0.77 |
| Suzanne | QuadWild feature | 13680 | 60 | 5.6 | 0.03 |

"9.00 (cap)" means no output edge ran within 25 degrees of the stroke.

Time per run: Instant Meshes 0.32-0.33 s (Suzanne); AutoRemesher 0.46-0.58 s; QuadWild 3-16 s for both stages.

The AutoRemesher rows used the sibling agent's *unguided* headless build at `work/build-headless/build/retopro-engine`. I did not test guides in AutoRemesher.

**Reading these fairly**

- Face counts are not matched. QuadWild has no face-count target, only `scaleFact`; its meshes are much denser, which flatters its angle and distance figures. Its low irregular count is despite that density.
- Instant Meshes in pure-quad mode returned about 4x the requested face count, so I requested a quarter.
- These are single runs on simple shapes, one stroke each. No noisy scan was tested.
- **Suzanne picture (`t/cmp.png`):** at about 3k faces the Instant Meshes comb does *not* make convincing concentric eye rings, though the angle improves. QuadWild puts an edge exactly on the ring, but the grid inside is still mostly a plain grid. A ring stroke alone does not give nested eye loops. That needs influence spreading inward, or a dedicated ring feature.

**Strength is not linear in Instant Meshes.** Weight 0.3 gave nearly the same result as 1.0 (tube 6.1 versus 6.2 degrees). `field.cpp:659-670` blends the constraint on every sweep, so any non-zero weight wins over many iterations. A strength slider there needs falloff or fewer constrained vertices, not just a weight.

**QuadWild failure modes**

- Flat plane, default config: it chose a remesh edge length of 0, ran over 9 minutes and grew to about 50 GB of memory before I killed it. Setting `remesh_edge_length 0.03` avoided this. Never ship it without an explicit edge length, a timeout and a memory guard.
- Flat plane with an open interior stroke: exit code 0 but only 98 faces; the log shows one non-disk patch erased. The open helix on the tube worked, so open strokes are not always fatal. The log also reports folds, so my vertex snapping may have contributed.
- `.sharp` needs strokes to be mesh edges. I used a shortest edge path and moved its vertices onto the stroke (`snap.py`).

---

## 4. Theory for guide-aligned cross fields

All methods below store the direction angle theta as a 4-fold value so that 90-degree turns are equal: `u = exp(i*4*theta)`.

### 4.1 Best fit: linear least squares (what AutoRemesher already does)

`framefield.cpp` minimises, per face f, with transport `r_fg = exp(i*rho_fg)`:

```
E(u) = sum_edges |r_fg u_f - u_g|^2  +  sum_faces c_f^2 |u_f - k_f|^2      (k = curvature direction, c in 0..1)
hard: u_f = d_f  for sharp and boundary faces
```

Add guides as one more term:

```
E_guide = sum_f  lambda * w_f * |u_f - g_f|^2 ,   g_f = exp(i*4*theta_stroke),   w_f = exp(-(dist_f / sigma)^2)
and damp curvature near strokes:  c_f^2 -> c_f^2 * (1 - s * w_f)
```

`lambda` is Guide Strength; `sigma` is influence radius in output quads. Hard "Edge Loop" strokes use `addConstraint`, as sharp edges do now. The falloff and damping forms are my proposal [INFER]; QuadForge does the same kind of damping, `1 - exp(-d/rings)` with a default radius of 4 output quads (`fields.py:1305, 1502-1511`) [READ].

**Three code facts to respect [READ]:**

1. The solve loops 5 times and **overwrites the soft targets with the previous solution** (`setEnergyRightHandSide`). Guide rows must keep their original target, or the guide will drift. Do not implement guides by just raising `certainty`.
2. `addEnergy`'s weight multiplies the squared residual directly (row scaled by `sqrt(weight)`), so pass `lambda*w_f`, not its square root.
3. `Parameterizer` accepts an external field (`m_triangleFieldVectors`, `parameterizer.cpp:368`), so a guided field can be injected without touching the solver. Singularity simplification runs *after* the field and may change it near strokes; this needs a test.

Direction alone does not place an edge on the stroke. MIQ makes the same distinction: orientation constraints in the field, plus integer constraints in the parametrisation (4.3).

### 4.2 Globally Optimal Direction Fields (Knoeppel et al. 2013)

[PDF](https://www.cs.cmu.edu/~kmcrane/Projects/GloballyOptimalDirectionFields/paper.pdf) [READ, extracted text]

```
E_{s,t}(psi) = (1 - t) E_s(psi) - t * Re<<phi, psi>>                (Eq. 9)
(A - lambda_t M) u~ = M q ,   u = u~ / ||u~|| ,   lambda_t < lambda_1   (Eq. 16)
```

`q` is the guidance field; its local magnitude is the local weight, and zero magnitude means "fill in smoothly". That is exactly the stroke semantics wanted. The paper recommends `lambda_t = 0` as a starting value. One sparse Cholesky solve; no hard constraints in this form.

### 4.3 Mixed-Integer Quadrangulation (Bommes et al. 2009)

[PDF](https://www.graphics.rwth-aachen.de/media/papers/bommes_zimmer_2009_siggraph_011.pdf) [READ, extracted text]

```
E_smooth = sum_{e_ij} (theta_i + kappa_ij + (pi/2) p_ij - theta_j)^2 ,   p_ij integer     (Eq. 1)
```

Constraints fix `theta` on chosen faces. A soft version adds `sum_f w_f (theta_f - theta_stroke)^2` [INFER; the paper uses hard constraints]. Section 5.2 covers feature lines: orientation constraints in both adjacent triangles, plus an added alignment condition in the parametrisation. The usual form is one of u or v constant and integer along the edge; the extracted text cut off before the exact equation.

### 4.4 Instant Field-Aligned Meshes (Jakob et al. 2015)

From the implementation (`field.cpp:659-670`), after averaging the neighbours:

```
(a, b) = best 4-RoSy match of (sum, CQ_i);   q_i <- normalize( proj_tangent( (1 - w) a + w b ) )
```

Constraints are propagated up the multiresolution hierarchy. Local and very fast, but no global optimum, hence the extra singularities.

### 4.5 QuadCover (Kaelberer et al. 2007)

[Paper](https://page.mi.fu-berlin.de/polthier/articles/quadCover/KNP07-QuadCover.pdf) [SEARCH]. Takes a frame field as input and makes it integrable. Guides belong in the field *before* this stage. I did not extract its formulas.

### 4.6 Directional

`power_field(tb, constSpaces, constVectors, alignWeights, N, ...)`: non-negative weight = soft, negative = hard (`power_field.h`, [tutorial 301](https://avaxman.github.io/Directional/tutorial/)). A good API shape to copy and a good test oracle.

### 4.7 Lesson from QuadForge

Marking the snapped edge path as sharp aligns the field to the zig-zag of mesh edges, not to the drawn curve. Its docstring reports 22.1 versus 2.9 degrees error (sphere) and 39.2 versus 11.1 (helix) for path versus tangent (`fields.py:253-283`). **Use the smoothed stroke tangent for direction.** These are the author's figures; I did not reproduce them.

---

## 5. The iamthatlolu1 addon

Confirmed from the post via [X's public oEmbed](https://publish.twitter.com/oembed?url=https://twitter.com/iamthatlolu1/status/2127582104384856410) (1 Dec 2026):

> Building an auto character retopology add-on for Blender. Not a remesher: it builds real, animation-ready edge flow like an artist would. Eye loops, mouth loops, ears. No markers, no wrapping. Head done, Torso done, Limbs next, then full characters in one click. (sped up, ~3 min...)

- A mirror reported about 80k views, 1,357 likes, 1,317 bookmarks and 50 replies ([fxtwitter](https://api.fxtwitter.com/iamthatlolu1/status/2127582104384856410)). Bookmarks nearly equal likes, which suggests real intent to use it. [INFER]
- A later post reportedly covers the whole body, including hands, fingers, feet and toes ([profile](https://x.com/iamthatlolu1)) [SEARCH; X returned 402].
- **Probable** seller name: RenderCraftStudio on [Superhive](https://superhivemarket.com/creators/rendercraft), whose listing has FORGE, Texture Map Gen ($20) and Retopo Gen ($21). All three match the bio, but no page states the link. [SEARCH]
- [Retopo Gen](https://blendatlas.com/products/retopo-gen-the-auto-rig-pro-companion) (the older product) reportedly projects hand-made quad presets with ready UVs onto the sculpt, with shrink-wrap and an Auto-Rig Pro bridge. [SEARCH; page 403] The new addon is pitched as the opposite: "no wrapping".
- **Not found:** price, release date, UI description, and the text of any reply. I cannot report what commenters praise or ask for.

**Expectation gap to raise with the user.** That addon apparently recognises anatomy. A guided field remesher does not: it will not find eyes or a mouth by itself. RetoPro's answer is that the artist marks them. "Similar to the video" is only met if the artist draws rings, or if a later version adds templates.

---

## 6. Recommended v1

**Guides**

- Draw on the surface. Two kinds: **Flow** (default, soft) and **Edge Loop** (hard), in two clear colours.
- Snap a nearly closed stroke to a closed ring; show that it closed.
- One slider, **Guide Strength** 0-100%. Suggested default 50% [INFER]. Put **Influence** (in quads, start near 4) under Advanced.
- With crossing strokes, treat near-90-degree crossings as compatible (a cross field allows them) and warn at other angles.
- Mirror strokes automatically when symmetry is on.
- Never ignore a guide silently: after a run, colour each stroke by measured adherence and say which were not followed.

**Ideas worth borrowing**

1. **Preview Flow** before committing (QuadForge).
2. **Retry** from the untouched source, with cached work when only guides or count changed (ZBrush).
3. **Ring round a limb** from one short cross stroke (3DCoat "Through" guides), which also cures spirals.
4. Density paint as a 0.25x-4x multiplier (Quad Remesher, Cinema 4D).
5. Material, face-set and seam boundaries as optional extra guides (Quad Remesher, QRemeshify).
6. In-panel tip: "Draw few strokes: rings at eyes and mouth, one line down each limb."
7. Non-destructive output, plus a quality report (quad %, poles, guide adherence).

**Decision point.** Build the soft guide term in the AutoRemesher fork and run these same four fixtures. If the sphere ring and helix do not get below about 10 degrees, or the poles rise sharply, switch to Instant Meshes behind the same `strokes -> mesh` interface.

---

## 7. Not confirmed

- Guide behaviour inside AutoRemesher (not tested by this agent).
- ZBrush default Curve Strength.
- Whether Quad Remesher gained curves after the 1.3 PDF.
- Replies, price and UI of the iamthatlolu1 addon.
- Engine behaviour on noisy scans, non-manifold input or multi-million-triangle sculpts.
- Blender manual retopology page (403); I used the live operator properties instead.
