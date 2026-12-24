# RetoPro: high-to-low baking in Blender 5.3.1

All measurements: headless Blender 5.3.1, M2 Max (12 CPU / 38 GPU cores, 96 GB), other agents running (load average 8-11), single runs. Treat timings as +/- tens of percent.
Working code: /private/tmp/claude-501/s/798345119775/scratchpad/work/bake-api/ (`bakelib.py` = reusable functions, `worker.py` = v1 pipeline, `uvtest.py` = seams/unwrap/pack).

## 0. Recommendation (v1)

1. Seams: normal-cone region growing (65 deg), then `uv.unwrap(MINIMUM_STRETCH, iterations=50)`, `average_islands_scale`, `pack_islands(CONCAVE, FRACTION margin)`. Validate for flipped/overlapping UVs; fall back to Smart UV Project.
2. Bake in a child headless Blender process, Cycles on **CPU**: tangent NORMAL (4 spp), then POSITION (**1 spp**), selected-to-active, same cage.
3. Height = dot(P_high - P_low, N_low) in numpy, then dilate. Write 16-bit PNG normal, 32-bit EXR height (raw), optional 16-bit PNG height plus its scale.
4. Preview material: normal-only by default, displacement as a separate mode. Do not combine.

End to end, child process including startup and file writes:

| mesh | 2K | 4K |
|---|---|---|
| Suzanne-like, 775k tris to 1981 quads | 4.1 s | 14.2 s |
| two-finger gap, 795k tris to 1945 quads | 3.9 s | 13.5 s |

UV packing is extra (about 1-8 s).

## 1. Test scenes
- `scene.py`: Suzanne, voxel remesh, smooth, subsurf, two noise displacements: 387,328 quads = **774,656 tris** (more than the 500k asked). Low: QuadriFlow 1981 quads, all manifold, plus nearest shrinkwrap. QuadriFlow took 5.6 s.
- `gap.py`: two capsules with a narrow gap on a sphere, 397,536 quads; low 1945 faces. Added because Suzanne has no surfaces close enough to expose bad cages.
- Accuracy metric (`Truth`): 60k random low-surface points, ray-cast to the high mesh, compared with the bilinearly sampled map. Normal truth uses inverse-distance interpolation of vertex normals, so ~0.3 deg is probably a floor of the metric, not of the bake.

## 2. UVs (8 px margin at 2K; Suzanne)

| layout | islands | seam length | coverage | anisotropy mean / p95 | area L2 stretch | pack s |
|---|---|---|---|---|---|---|
| Smart 45 | 80 | 57.6 | 58.8% | 1.08 / 1.19 | 1.004 | 14.4 (total) |
| Smart 66 | 42 | 40.9 | 54.1% | 1.25 / 1.63 | 1.033 | 4.5 |
| Smart 80 | 38 | 39.6 | 57.2% | 1.33 / 1.89 | 1.066 | 5.1 (total) |
| Smart 66 islands, re-unwrapped ANGLE_BASED | 42 | 40.9 | 55.9% | 1.02 / 1.05 | 1.003 | 6.0 |
| Grow 65 ANGLE_BASED | 6 | 20.7 | 52.2% | 1.03 / 1.09 | 1.015 | 1.5 |
| Grow 65 CONFORMAL | 6 | 20.7 | 50.7% | 1.03 / 1.10 | 1.086 | 2.0 |
| Grow 65 MINIMUM_STRETCH | 6 | 20.7 | 50.9% | 1.06 / 1.15 | 1.003 | 2.4 |
| Grow 45 MINIMUM_STRETCH | 13 | 30.4 | 52.4% | 1.04 / 1.10 | 1.001 | 4.9 |

(Anisotropy 1 = none. L2 1 = none. Smart 45/80 were timed as unwrap+pack.)

Bake quality at 1K, 16 spp, is a tie: mean normal error 0.59-0.62 deg for all five layouts baked (Smart 66, Smart 66 ABF, Grow 65 ABF, Grow 65 min-stretch, Grow 80 ABF). The choice is therefore about seams and robustness, not bake error. Grow 65 halves seam length.

Gap mesh, flipped triangles: ANGLE_BASED 7, CONFORMAL 7 (max anisotropy 360-440); `no_flip=True` changed nothing; **MINIMUM_STRETCH 0**; Smart 66 had 1. The flips show up as a bad spot in the baked normal map. This is why MINIMUM_STRETCH is the default despite slightly higher angular distortion.

Packing: `shape_method='CONVEX'` took 38-51 s for 6 islands; CONCAVE ~1.5-2.5 s; AABB ~0 s at 45% instead of 52% coverage. Pack time is the main UV cost. Results vary slightly between runs.
Limit: a mesh holds at most 8 UV maps; `uv_layers.new()` returns None beyond that (hit in testing), so handle it.

Seam algorithm (`auto_seams`, ~0.02 s for 2k faces): grow from flattest faces while the normal is within 65 deg of the chart's area-weighted axis; merge charts under 24 faces into the longest-border neighbour; cut multi-boundary charts with a shortest path. Not handled: closed charts or handles inside a chart. Tested only on two genus-0 meshes.

## 3. Normal map

```python
cycles: samples=4, use_adaptive_sampling=False, use_denoising=False, device='CPU'
img = bpy.data.images.new(name, R, R, alpha=True, float_buffer=True, is_data=True)
img.colorspace_settings.name = 'Non-Color'
# low has a material with an Image Texture node -> img, and that node is nodes.active
# high selected, low selected AND active, both hide_render=False, Object Mode
bpy.ops.object.bake(type='NORMAL', use_selected_to_active=True, use_cage=False,
    cage_extrusion=ext / low.matrix_world.median_scale,   # LOCAL units
    max_ray_distance=ray,                                 # WORLD units
    margin=16, margin_type='EXTEND', use_clear=True,
    target='IMAGE_TEXTURES', save_mode='INTERNAL')
```
Requires `hide_render=False`, otherwise "Object is not enabled for rendering" (hit in testing).

| | 2K 1/4/16 spp | 4K 1/4/16 spp |
|---|---|---|
| CPU | 0.57 / 0.64 / 0.98 s | 2.68 / 3.26 / 5.00 s |
| Metal, warm | 0.97 / 0.93 / 0.94 s | 3.78 / 3.33 / 3.33 s |

- **Metal's first bake took 102.7 s**; the next process took 0.63 s. I attribute this to first-time kernel compilation, but did not isolate it. CPU has no such stall and is as fast here.
- Mean error 0.34-0.38 deg at 2K versus 7.9 deg with no map. 4 spp is chosen for antialiasing when texels are larger than high-res detail; that benefit was not demonstrated in this scene (1 spp scored marginally better).
- **Units trap**: extrusion is applied before the low matrix (`calc_point_from_barycentric_extrusion`, bake.cc), ray distance is compared in world space (`cast_ray_highpoly`). On a 2.5x-scaled pair, passing world units for both gave 7.8 deg error; the fix gave 0.46 deg. Non-uniform scale is untested: require applied scale.
- `margin_type` has no effect for tangent normals: Blender forces EXTEND (object_bake_api.cc:1912-1916). Confirmed by identical results.

### Automatic cage (`auto_cage`, ~0.06 s)
Sample 20k high vertices, find nearest low point, sign by low face normal:
```
ext = 1.2*max_outward + 0.002*diagonal
ray = ext + 1.5*max_inward + 0.002*diagonal
```
Suzanne: ext 0.125, ray 0.260, 0 misses. Gap scene: ext 0.029, ray 0.065, 0 misses, 0% wrong hits.

Gap scene, wrong hits versus a bidirectional ray-cast reference:

| ext | 0.029 (auto) | 0.05 | 0.10 | 0.20 | 0.50 |
|---|---|---|---|---|---|
| wrong | 0% | 0% | 1.28% | 2.92% | 3.71% |

Other cases (Suzanne): ext=0 and ray=0 (operator defaults) gives garbage (101 deg). ray=ext misses 35%.
Weakness: one global distance from a maximum, so a single region the retopo missed (lost ear, hole) inflates the cage everywhere. Warn when ext exceeds ~5% of diagonal; that threshold is a judgement, not measured.

### Not freezing the UI
Source, v5.3.1 (read, **not run interactively**: headless-only rule):
- `INVOKE_DEFAULT` starts a `WM_JOB_TYPE_OBJECT_BAKE` job, returns RUNNING_MODAL, shows progress in the status bar, Esc cancels through a modal handler.
- Python can see `bpy.app.is_job_running('OBJECT_BAKE')` and handlers `object_bake_pre/complete/cancel`. I found no Python access to the percentage in this code.
- In `-b`, INVOKE_DEFAULT ran synchronously, returned FINISHED and fired no handlers.

Recommended instead, tested: `bpy.data.libraries.write()` of the pair (~0.01 s, 27 MB), then `subprocess.Popen([bpy.app.binary_path, '-b', '--factory-startup', '--python-exit-code', '3', '--python', worker, '--', json])`. The child prints JSON progress lines; parent reads via thread+queue and a modal timer. `terminate()` returned in 0.026 s and left no output files (killed at 2 s, before the first write; use temp names plus rename for later kills). The parent-side modal operator was not built.

## 4. Height map

Cycles has no selected-to-active height pass. Results at 2K unless noted, errors in scene units (model ~2.6 wide, height range 0.14):

| method | time | mean err | p99 |
|---|---|---|---|
| **(b) Cycles POSITION, 1 spp + numpy** | 0.28 s bake + 0.67 raster + 0.30 dilate | 1.7e-5 | 1.0e-4 |
| (b') EMIT of Geometry Position, 1 spp | 0.92 s bake + same numpy | 1.7e-5 | 1.0e-4 |
| (b') EMIT, 16 spp | 1.72 s + numpy | 3.0e-5 | 1.5e-4 |
| (a) mathutils BVH ray-cast | 3.5 s | 1.7e-5 | 1.0e-4 |
| (c) Multires + reshape + bake_image | 3.1 s setup + 0.65 s | 5.8e-4 (lores on), 1.2e-3 (off) | 4.4e-3, 7.2e-3 |

At 4K: (b) 2.1 + 2.4 + 1.2 s CPU; (a) 13.4 s. (a) and (b) agree to 2.4e-7 mean.

- **POSITION trap**: values are multiplied by the sample count (max 1.29, 5.16, 20.65 at 1, 4, 16 spp; CPU and Metal alike). Use 1 spp. EMIT does not have this problem, so it is the fallback if behaviour changes.
- (a) needs no Cycles, gives easy progress/cancel and can do bidirectional rays (1.1M rays in 0.92 s). Good fallback; it blocks Python unless chunked.
- (c) loses because its base is a subdivided surface with different normals. It also normalises by an unreported maximum, so the scale had to be fitted. Multires itself matched the high mesh to ~1e-8 at shared vertices, which makes it a good separate "Multires output" feature. New 5.3 API: `scene.render.bake.use_multires`, `.type='DISPLACEMENT'`, `bpy.ops.object.bake_image()`.

### Format and scale convention
| file | mean err | max round-trip err | size 2K |
|---|---|---|---|
| EXR 32f raw | 1.66e-5 | 0 | 10 MB |
| EXR 16f raw | 1.66e-5 | 3.1e-5 | 3.5 MB |
| PNG 16 encoded | 1.67e-5 | 1.9e-6 | 3.3 MB |
| PNG 8 encoded | 1.7e-4 | 4.7e-4 | 0.4 MB |

- EXR: raw signed object-space distance; Midlevel 0, Scale 1. Nothing to lose.
- PNG16: `v = 0.5 + h/(2S)`, S = max|h|; Midlevel 0.5, Scale 2S. Never 8-bit.
- Scale depends on resolution (outliers), so store it per bake: custom properties on image and object, plus a sidecar JSON.
- Normal map: PNG16 0.38 deg, PNG8 0.40 deg; 8-bit is acceptable for games.
- Write with bundled OpenImageIO (flip rows). `Image.save()` also wrote 16-bit PNG and 32-bit EXR from a float image. `save_render()` was avoided because it is expected to apply the view transform; not tested.

### Does a Displacement node reproduce the surface?
Distance to the high mesh:

| | mean | p99 |
|---|---|---|
| low, undisplaced | 2.35e-3 | 1.38e-2 |
| ideal: along interpolated low normals | 1.6e-5 | 9.6e-5 |
| Displace modifier, SIMPLE x5 | 5.3e-4 | 4.0e-3 |
| Displace modifier, CATMULL_CLARK x5 | 1.8e-3 | 9.7e-3 |
| Cycles Displacement node, SIMPLE x5 | 5.7e-4 | 4.8e-3 |

(Cycles row compares against its own undisplaced 2.3e-3.) The map is accurate; the residual appears after subdivision, most likely because the subdivided mesh has different normals. So displacement recovers about 75% of the mean gap, not all. Use **SIMPLE**, not Catmull-Clark. EXR and PNG conventions gave identical results.

## 5. Preview material
Median pixel difference against a render of the high mesh (plain low 0.039):

| setup | median | RMSE |
|---|---|---|
| **normal map only** | 0.008 | 0.049 |
| displacement only, SIMPLE x5 | 0.012 | 0.022 |
| both, Normal Map `base='ORIGINAL'` | 0.024 | 0.031 |
| both, `base='DISPLACED'` (the default) | 0.039 | 0.046 |

Displacement has the lower RMSE, normal-only the lower median; I think silhouettes and shadows explain that. Combining double-counts detail.
- Mode A (default): Image (Non-Color) to Normal Map (TANGENT, uv_map set, convention OPENGL) to Principled Normal. Displacement unlinked.
- Mode B: Image to Displacement (OBJECT, midlevel/scale above) to Output; `material.displacement_method='DISPLACEMENT'`; Subsurf SIMPLE.
- For DirectX export flip green (`normal_g='NEG_Y'`, not tested). The Normal Map node now has a `convention` property.
- `Material.use_nodes` warns that it will be removed in 6.0.

## 6. Extras (2K)
- Base colour: `type='DIFFUSE', pass_filter={'COLOR'}`, 1.1-1.2 s. Only non-black output was checked, not colour accuracy.
- AO: CPU 5.0 s at 16 spp, 19.0 s at 64; Metal 1.7 s and 3.8 s. The only step where Metal helps, subject to the first-run stall. The low mesh is hidden from render by the bake code (line 1651).

## 7. User settings

| setting | default |
|---|---|
| Resolution | 2048 (1K/2K/4K/8K; 8K untested) |
| Maps | Normal on, Height on, AO off, Base Colour off |
| UVs | Auto (or Keep Existing, Smart UV) |
| Cage | Auto; manual Extrusion and Ray Distance under Advanced |
| Margin | 16 px at 2K, scaled with resolution |
| Normal format / convention | PNG 16-bit / OpenGL |
| Height format | EXR 32-bit (option PNG 16-bit) |
| Samples | normal 4, AO 16; height fixed at 1 |
| Device | CPU (Metal offered for AO) |
| Preview | Normal (or Displacement) |
| Output folder | beside the .blend, else packed |

Pre-flight: both meshes render-enabled, scale applied, non-overlapping UVs. After bake report miss %, cage distance and flipped UV count.

## 8. Not verified
Interactive modal behaviour; real AutoRemesher output; open/non-manifold or genus>0 meshes; multi-million-triangle sculpts; non-uniform scale; 8K; hard-edged models; DirectX flip; other hardware. Packing margins were compared visually and by coverage only.
