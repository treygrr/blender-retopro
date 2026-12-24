# RetoPro engine contract

Version 1. This is the only interface between the Blender addon and anything it launches: the native engine,
the QuadriFlow fallback worker and the bake worker. Both sides must be implementable from this file alone.

"Must" is a requirement. Evidence tags: **[STUDY]** measured in the feasibility study (`docs/research/`),
**[ARCH]** checked by the architect on 2026-12-23, **[ASSUMED]** a safe choice that nobody has run yet.

## 1. Processes and roles

| Process | Program | Input | Output |
|---|---|---|---|
| Engine | `retopro-engine` or `retopro-engine-hard` (`.exe` on Windows) | mesh file, optional guides file, command-line options | mesh file, report |
| QuadriFlow worker | child Blender running `workers/quadriflow_worker.py` | job file, mesh file | mesh file, report |
| Bake worker | child Blender running `workers/bake_worker.py` | job file, `.blend` library | image files, report |

All three share: the job directory (section 2), the stdout protocol (section 6), the report envelope (section 7),
the exit codes (section 8) and the cancellation rule (section 9).

**There are two engines, one per guides core** (PLAN section 1, "Guides core versions"). They are the same wrapper
around two different cores, installed side by side in `addon/retopro/bin/<platform>/`:

| Program | Core | `core` (section 6.1) | The addon runs it for |
|---|---|---|---|
| `retopro-engine` | organic (`engine/`) | `organic` | Surface Type Organic |
| `retopro-engine-hard` | hard-surface (`engine/hard/`) | `hard` | Surface Type Hard Surface |

Everything in this file holds for both: the same command line, files, events, report, codes and exit codes. `tool` is
`retopro-engine` in both; they differ only in the file name and in `core`. The addon picks the program by the Surface
Type setting and never runs the other one silently. Either engine must take any mesh: a result may be poor on the
wrong kind of surface, but the rules for errors, reports and lifetime are the same.

## 2. Job directory

The addon creates one directory per job, `<bpy.app.tempdir>/retopro_<kind>_<random>/`, and deletes it when the
job ends for any reason. `RETOPRO_KEEP_JOBS=1` keeps it for debugging.

| File | Written by | Used for |
|---|---|---|
| `in.rpmesh` | addon | input triangles |
| `guides.rpguides` | addon | guide strokes (only when there are any) |
| `pair.blend` | addon | bake input objects |
| `job.json` | addon | parameters of the two Blender workers |
| `out.rpmesh` | engine, QuadriFlow worker | result mesh |
| `maps/` | bake worker | finished images |
| `report.json` | every child | result report |
| `profile/` | addon | isolated Blender user profile for child Blenders |

- Every path passed between processes is absolute. Paths may contain spaces and non-ASCII characters.
- A child writes each output to `<name>.part` in the same directory, flushes, closes, then renames it over
  `<name>`, replacing an existing file. A file with its final name is therefore always complete. Plain `rename()` fails
  on Windows when the target exists: C++ code uses `MoveFileExW` with `MOVEFILE_REPLACE_EXISTING` there, Python code
  uses `os.replace` everywhere.
- The report is renamed into place last.

## 3. Units and coordinates

- **World space, Blender units.** Mesh, guides, symmetry plane and result all use the Blender world space of the
  scene: right-handed, Z up, float32.
- **The addon applies the object transform** when it writes files, and converts the result back into the space of
  the new object when it reads them (ARCHITECTURE section 6.4). The engine never sees a matrix.
- **Winding:** counter-clockwise seen from outside. The addon reverses triangles when `matrix_world` has a
  negative determinant. Output faces follow the same rule.
- **The engine normalises internally** and must undo it before writing:
  `q = (p - c) / k`, with `c` the bounding-box centre and `k = largest side / 2`, so the longest side is 2.0.
  Radii are divided by `k`. The plane `n.p = d` becomes `n.q = (d - n.c) / k`. Everything in the report is in
  world units again.
  Reason: the core quantises positions to an absolute 1e-5 grid (`positionkey.cpp`), which is why the study's mesh
  scaled by 1e-4 lost 19% of its area. All study measurements used shapes about 2 units across.
- **Nominal quad edge** `e = sqrt(A / N)`: `A` is the surface area of the cleaned input in world units and `N` the
  requested number of quads. Both sides use this formula wherever the text says "quad edges".

## 4. Mesh file (`.rpmesh`)

Little-endian, no padding. Header of 64 bytes, then three arrays in this order.

| Offset | Type | Field |
|---|---|---|
| 0 | `char[4]` | magic `RPMF` |
| 4 | u32 | version = 1 |
| 8 | u32 | flags = 0 |
| 12 | u32 | header_size = 64 |
| 16 | u64 | nv, vertex count |
| 24 | u64 | nf, face count |
| 32 | u64 | nc, corner count |
| 40 | u8[24] | reserved, zero |
| 64 | f32[3 * nv] | co: x, y, z per vertex |
| 64 + 12 nv | u32[nf + 1] | face_offsets: face `i` owns corners `[face_offsets[i], face_offsets[i+1])` |
| then | u32[nc] | corner_verts: vertex index of each corner |

Rules:

- Total size is `64 + 12*nv + 4*(nf+1) + 4*nc` bytes.
- `nv`, `nf` and `nc` are each below 2^31, so numpy `int32` views are safe.
- `face_offsets[0] == 0`, `face_offsets[nf] == nc`, and offsets never decrease.
- **Input** faces all have exactly 3 corners. **Output** faces all have 3 or 4 corners. The core can produce a few
  larger polygons; the engine splits each into quads plus at most one triangle before writing.
- A reader must reject a file with code `bad_mesh` (exit 3) for: wrong magic, a version other than 1, `header_size` below
  64, counts of 2^31 or more, a file that is too short, or offsets that do not start at 0, decrease or do not end at `nc`.
  It must skip to `header_size` rather than assume 64, and ignore bytes after the last array. Problems with the
  content of a well-formed file have their own codes: `not_triangles`, `bad_index`, `non_finite`, `no_faces`, `zero_area`.
- No per-face or per-vertex attributes are needed in version 1. A later version appends arrays after
  `corner_verts` and announces them in `flags`. A version 1 reader ignores `flags` and the reserved bytes, as it ignores
  bytes after the last array; writers set them to zero.

Test vector: vertices (0,0,0) (1,0,0) (0,1,0) and one face 0,1,2 give 120 bytes. Bytes 0 to 39 are
`52 50 4D 46 | 01 00 00 00 | 00 00 00 00 | 40 00 00 00 | 03 00.. (8) | 01 00.. (8) | 03 00.. (8)`; after the zero
reserve and the 9 floats come `00 00 00 00 03 00 00 00` and `00 00 00 00 01 00 00 00 02 00 00 00`.

## 5. Guides file (`.rpguides`)

Binary rather than JSON: positions keep their exact float32 value, the engine needs no JSON parser, and the numpy
code mirrors the mesh file.

| Offset | Type | Field |
|---|---|---|
| 0 | `char[4]` | magic `RPGF` |
| 4 | u32 | version = 1 |
| 8 | u32 | flags = 0 |
| 12 | u32 | header_size = 32 |
| 16 | u32 | ns, stroke count |
| 20 | u32 | np, total point count |
| 24 | u32 | record_size = 48 |
| 28 | u32 | reserved, zero |
| 32 | record[ns] | stroke records, 48 bytes each |
| 32 + 48 ns | f32[3 * np] | positions, world space |
| then | f32[3 * np] | surface normals, unit length, pointing outward; (0,0,0) means unknown |

Stroke record:

| Offset | Type | Field | Meaning |
|---|---|---|---|
| 0 | u32 | id | addon's stroke id, echoed in the report. Several records may share an id (mirrored copy, or a stroke cut where it left the surface) |
| 4 | u32 | type | 0 FLOW, 1 LOOP, 2 DENSITY. 3 is reserved for SEAM, which is addon-only and must not be written; the engine skips it with warning `seam_ignored` |
| 8 | u32 | flags | bit 0 CLOSED, bit 1 RADIUS_IN_EDGES, bit 2 MIRRORED |
| 12 | f32 | strength | 0 to 1. Multiplies the global guide strength. 0 means the stroke has no effect |
| 16 | f32 | radius | influence radius: world units, or quad edges when bit 1 is set. 0 means automatic, which is 5 quad edges, and is an error for DENSITY |
| 20 | f32 | size_multiplier | DENSITY only: wanted edge length relative to the unpainted surface, 0.25 to 2.0. Below 1 is finer, above 1 coarser (experimental). Write 1.0 for the other types |
| 24 | u32 | first_point | index of the first point |
| 28 | u32 | point_count | at least 2; at least 4 when CLOSED |
| 32 | u32[4] | reserved | zero |

- A closed stroke does not repeat its first point.
- Points are in drawing order, spaced about half a quad edge apart or closer. The engine resamples, so exact
  spacing does not matter. The engine must low-pass every stroke itself, whatever smoothing the addon applied.
- The addon writes FLOW and LOOP with RADIUS_IN_EDGES set, so influence follows the quad count, and DENSITY with a
  world radius, because it describes a painted area. The automatic radius and the addon's default influence are the same
  number. It is 5 because 3 misses PLAN's 12 degree limit: on the capsule helix 3 quad edges gave a median of 12.4 degrees
  (worst 13.5) and 5 gave 9.4 (worst 10.5), with loops and the other scenes no worse [ARCH: 90 runs of the study's binary].
- A radius of more than 500 times the longest side of the model's bounding box acts like that value: nothing
  larger is given to a core. Within the model the two cannot be told apart.
- **`bad_guides` (exit 3) rejects the whole job** for: wrong magic or version; `header_size` below 32; `record_size` below
  48; a file that is too short; `first_point + point_count` above `np`; `point_count` below the minimum; a non-finite
  point, normal, strength, radius or size_multiplier; a negative radius; a type above 3; DENSITY with radius 0.
- Not errors: strength is clamped to 0..1 and size_multiplier to 0.25..2.0; unknown flag bits, reserved fields and bytes
  after the last array are ignored. Readers step by `record_size` and skip to `header_size`.
- Example size: one stroke of two points is `32 + 48 + 24 + 24 = 128` bytes.

## 6. Engine command line and stdout protocol

### 6.1 Command line

```
retopro-engine --input in.rpmesh --output out.rpmesh --report report.json [options]
retopro-engine --version
```

`retopro-engine-hard` takes exactly the same command line (section 1).

Every option takes exactly one value, as a separate argument. Unknown options, missing values and values out of range
are usage errors (exit 2). Numbers use a decimal point in every locale.

- Real numbers may be written with an exponent (`1e-05`), because that is how Python prints small values. Integer options
  take digits only: `500.0` is a usage error.
- An empty path is a usage error.
- When an option is given twice, the last one counts.
- `--version` is answered only when it is the sole argument. Among other arguments it is an unknown option.
- The normal of `--symmetry-plane` must be within 1e-3 of unit length, else it is a usage error; the engine normalises it.
- A file that is written (`--output`, `--report`) must not be a file that is read (`--input`, `--guides`,
  `--measure-only`), and `--output` and `--report` must be two files. Otherwise it is a usage error (exit 2) and no file
  is touched: the job would destroy its own input. Two paths name the same file when their text is equal, or when both
  exist and are one file on disk (a link, `..`, another spelling). The addon never does it.
  Each result is written under a temporary name first, `<path>.part` (section 2), and these two names count as written
  files in the same way: neither may be a file that is read, nor the other result or its temporary name.

| Option | Range | Default | Meaning |
|---|---|---|---|
| `--input` | path | required | triangles, section 4 |
| `--output` | path | required | result, section 4 |
| `--report` | path | required | report, section 7 |
| `--guides` | path | none | strokes, section 5 |
| `--target-quads` | 50 to 1000000 | 5000 | wanted number of faces in the final mesh, including the mirrored half |
| `--adaptivity` | 0 to 1 | 0.5 | how strongly quads shrink on curved areas |
| `--anisotropy` | 0 to 1 | 0 | stretch of quads along flat directions |
| `--sharp-angle` | 0 to 180, degrees | 90 | dihedral angle above which an edge is a hard feature; 180 switches it off |
| `--guide-strength` | 0 to 1 | 0.8 | global strength of FLOW and LOOP strokes; 0 ignores them: their entries are `ignored` with reason `disabled`, and the mesh is the one of a run without them. DENSITY strokes are not affected |
| `--keep-openings` | 0 or 1 | 1 | 1 keeps the input's open boundaries open, section 10 |
| `--symmetry-plane` | `nx,ny,nz,d` | none | mirror across `n.p = d` in world space, section 11 |
| `--fit-tolerance` | 0.01 to 0.5 | 0.08 | stop count fitting when the face count is this close to the target |
| `--fit-iterations` | 1 to 8 | 4 | maximum number of solves; 1 means no fitting |
| `--min-coverage` | 0 to 1 | 0.9 | below this the result is `incomplete`, section 7.3 |
| `--threads` | 0 to 256 | 0 | worker threads, 0 is all cores |
| `--dump-dir` | existing directory | none | developer option: write `working.obj` (the working mesh) and `raw.obj` (the core's result before mirroring) of the chosen solve there |
| `--measure-only` | path | none | developer option: skip remeshing, take this `.rpmesh` as the result, measure it against `--input` and `--guides`, and write output (a copy) and report (`fit` and `symmetry` are `null`). Tests of section 7.3 use it |

`--version` prints one JSON line and exits 0:

```json
{"tool":"retopro-engine","version":"0.1.0","protocol":1,"capabilities":["flow","loop","density","keep_openings","symmetry","fit"],"core":"organic"}
```

`core` names the guides core that this program was built with: `organic` (`retopro-engine`), `hard`
(`retopro-engine-hard`), or `custom` for a build from any other core folder (`tools/build-engine.sh --core-root` without
`--core`: a snapshot, or an archive in `engine/variants`). The same value is in the `start` event (6.2) and in the report
(7.1). A `custom` engine is for development and is never installed. Readers must accept a version line without `core`:
the first engine (roster S1) and the tests' stand-in do not send it, and then the file name is all there is to go by.

**Small sharp angles.** At `--sharp-angle 0`, and at a few degrees on a curved surface, every edge is a hard feature and the
features contradict each other. The engine must still return in bounded time with a result or an error of section 7.4,
never run without end. A core does that by a rule that does not depend on time: when the parameterization of a part comes
out far out of scale with its sharp edges (more than 24 integer cells per working triangle; a sound one has 4 to 8), the
part is solved once more without sharp-edge constraints, and it fails as a part if that is out of scale too. No warning
is sent: the result is the one of a larger angle. Between about 2 and 4 degrees a curved surface can still give a count
that is off, with `count_off_target`. [Organic core: checked on the blob, cube, sphere, thin plate, bowl and
`eye_in_head` at 0 to 4 degrees. The hard core has its own rule for this, see `tests/engine/hard/test_engine_limits.py`;
`SharpAngle` in `tests/engine/test_cli.py` passes with both.]

`capabilities` lists what this build really does. If the addon asks for something that is missing, the engine still runs and
emits a warning: `guides_unsupported`, `symmetry_unsupported`, or `keep_openings_unsupported` (the last only when the input
has open boundaries). A missing capability means "not promised", not "not attempted": an engine without `symmetry` may still
cut and mirror and rely on the fallback of section 11, so `symmetry.applied` can be `true` next to `symmetry_unsupported`
(ARCHITECTURE section 10.5). The first engine (roster S1) reports an empty list, writes `null` for report values it does not
measure, and answers `--measure-only` with a usage error. Readers must accept `null` for every value inside `fit`,
`coverage`, `symmetry` and `strokes`.

### 6.2 Events

stdout carries UTF-8 text with one JSON object per line, flushed after every line. Any line that does not start with
`{` or does not parse is log text. stderr is log text only. The addon must read both pipes all the time on separate
threads, because the core writes a lot to stderr.

| Event | Fields | When |
|---|---|---|
| `start` | `protocol` (1), `tool`, `version`, `pid`, `capabilities`, `core` | always the first event, before options or files are looked at |
| `progress` | `progress` 0..1, `message` | never decreases; at most about 20 per second plus every message change |
| `warning` | `code`, `message` | any time; repeated in the report |
| `error` | `code`, `exit`, `message` | at most once, just before a failing exit |
| `done` | `progress` (1.0), `message`, `status` (`ok` or `incomplete`) | last event, after all files are in place |

```
{"event":"start","protocol":1,"tool":"retopro-engine","version":"0.1.0","capabilities":["flow"],"core":"organic","pid":4711}
{"event":"progress","progress":0.34,"message":"Solving frame field"}
{"event":"warning","code":"count_off_target","message":"4120 faces instead of 5000"}
{"event":"done","progress":1.0,"message":"Done","status":"ok"}
```

- `start` is always emitted, also before a usage error, so an `error` event without a `start` is a protocol fault. Only
  `--version` prints no events. A child that ends without a `start` event never ran properly (blocked by the system, wrong
  architecture, missing library); the addon treats that as "could not be started" (ARCHITECTURE section 6.7).
- `message` is short English for the user. The addon shows it as is and never parses it. Program logic uses `code`,
  `status` and the exit code. Every message of the engine has at most 60 characters, and the tests hold it to that.
  The workers keep theirs short as well, but the limit is not theirs: a warning of the bake worker that must name what
  it is about (a material, an attribute) is longer, as `paint_unused` and `color_approximate` are (section 13.3). A
  reader must not cut a message or rely on its length.
- Readers ignore unknown events and unknown fields.
- `protocol` other than 1: the addon cancels the job and reports a version mismatch.
- Child Blenders print their own text to stdout, sometimes without a newline. Workers therefore write
  `"\n" + json + "\n"`, and readers skip empty lines.

**Success** means all of: exit code 0 or 5, a `done` event was received, `report.json` parses, and the output file
exists. Anything else is a failure. The message shown to the user is the `error` event's message; without one it is
"crashed (SIGNAME)" or "exited with code N".

### 6.3 Progress bands of the engine

| Band | Stage |
|---|---|
| 0 to 0.05 | read, validate, clean |
| 0.05 to 0.25 | working mesh |
| 0.25 to 0.60 | first solve |
| 0.60 to 0.95 | each further solve takes half of what is left |
| 0.95 to 1.0 | measure, write |

A rebuilt working mesh counts as part of the solve it belongs to.

## 7. Report

One JSON object, UTF-8, no NaN or Infinity (use `null`).

### 7.1 Envelope, common to all three children

```json
{"schema":1, "tool":"retopro-engine", "version":"0.1.0", "status":"ok",
 "warnings":[{"code":"count_off_target","message":"..."}], "seconds":1.84}
```

The engine's report also has `"core"`, with the value of its `--version` line (section 6.1): `organic`, `hard` or
`custom`. The two Blender workers do not write it.

`status` is `ok` or `incomplete`. The report is written for exit codes 0 and 5 only. Output and report belong together:
the report is renamed last (section 2), and when it cannot be written the engine removes the output it has just written
before it ends with `write_failed`. What a failed or cancelled job leaves of an output or report file that was there before
it started is not defined: the addon uses a new job directory for every run.

### 7.2 Engine and QuadriFlow fields

```json
{
 "input":  {"vertices":81922,"triangles":163840,"used_triangles":163838,
            "welded_vertices":0,"removed_degenerate":2,"removed_duplicate":0,"reoriented":0,
            "nonmanifold_edges":0,"islands":3,"islands_skipped":1,"boundary_loops":0,
            "area":12.61,"diagonal":3.47},
 "output": {"vertices":4990,"faces":4988,"quads":4982,"tris":6,"quad_ratio":0.9988,
            "irregular_vertices":42,"boundary_edges":0,"boundary_loops":0,"new_boundary_loops":0,
            "nonmanifold_edges":0,"islands":2,"area":12.55,"median_edge":0.0503,"split_ngons":1},
 "fit":    {"target":5000,"achieved":4988,"error":-0.0024,"within_tolerance":true,
            "solves":[{"working_triangles":10120,"scaling":0.88,"faces":5230}]},
 "coverage":{"ratio":0.998,"threshold":0.9,
            "lost_islands":[{"center":[0.1,0.4,1.2],"area_ratio":0.004,"coverage":0.0}],
            "lost_patches":[{"center":[0.1,0.4,1.2],"area_ratio":0.004}]},
 "symmetry":{"requested":true,"applied":true,"asymmetry":0.0012},
 "strokes":[
  {"index":0,"id":7,"type":"loop","mirrored":false,"status":"followed","reason":"",
   "length":1.21,"length_in_edges":24.1,"flow_error_deg":4.2,"loop_coverage":0.97,
   "size_requested":null,"size_achieved":null}]
}
```

- `input.removed_degenerate`: triangles of the file without area. One with three different corners (a corner on the
  opposite side, as boolean tools leave it at a T-junction) is counted here too, but its corner is kept: the triangle
  across that side is split there, so no slit opens and `used_triangles` can be larger than `triangles` minus what was
  removed. `input.boundary_loops` and the rest of `input` describe the mesh after this cleaning.
- `irregular_vertices`: interior vertices whose valence is not 4. The UI calls them poles.
- `output.new_boundary_loops`: an integer, the number of openings of the output that the input does not have, counted
  by the rule of `new_openings` (section 7.4): 0 exactly when that warning is not sent. It is not
  `output.boundary_loops - input.boundary_loops`: an opening of the input may be closed in the output, and a tear into
  a rim adds no loop. Both engines and the QuadriFlow worker write it; a reader must accept a report without it
  (an engine built before 2026-12-24).
- `fit.error`: `achieved / target - 1`.
- `coverage.lost_islands`: at most 20 entries, largest first, for input islands whose own coverage is below 0.5,
  including islands skipped as debris. `area_ratio` is the island's share of the input area.
- `coverage.lost_patches`: at most 20 connected uncovered areas, largest first, wherever they are (section 7.3).
- `input.welded_vertices`: vertices are welded when they are closer than `1e-6 * diagonal`, but never farther apart than
  1% of the median edge length of the file. Without that limit one vertex that flew off, 1e5 model sizes away, made the
  welding distance larger than the model's edges, and most of the model was welded away without a warning. A vertex
  with a very large finite coordinate is an input like any other: it must neither crash the engine nor slow the weld
  down. Where it lies, single precision is coarser than the welding distance, so it is welded only to a vertex with
  exactly its own coordinates. [Round one's limit made the weld's grid so fine that one vertex at x = -1e16 crashed
  both engines with SIGBUS.]
- `input.diagonal` is that of the bounding box of everything in the file. **The model's diagonal** is that of the parts
  that are remeshed, debris left out; the two differ when a stray bit lies far away.
- `symmetry.asymmetry`: mean distance between mirrored input samples and the input surface, divided by the model's
  diagonal. Samples on debris are left out, as debris is left out of the result. [Before, a skipped ball of 0.6% of
  the area at 8 units from an exactly symmetric sphere gave 0.0128 and `asymmetric_source`.]
- `strokes`: one entry per record of the guides file, in file order; `index` is the record index. The addon groups by
  `id`; the worst status among the records wins, and `ignored` records count only when all of them are ignored.
- `type` is `flow`, `loop`, `density` or `seam`. A SEAM record gets an entry like any other: `ignored`, reason `unsupported`.
- `length` is the length of the record's points as they are in the file, in world units: not filtered, and not shortened
  by the symmetry cut. `length_in_edges` is `length` divided by the nominal quad edge of section 3.
- A value that does not apply is `null`: `loop_coverage` for FLOW and DENSITY, `flow_error_deg` for DENSITY,
  `size_requested` and `size_achieved` for FLOW and LOOP, and every measurement of a SEAM record. An `ignored` record of
  another type may still carry the measurements of what the mesh does along it; readers go by `status`.
- The QuadriFlow worker fills the fields it can compute and writes `[]` or `null` for the rest. `strokes` is `[]`.

### 7.3 Measurements

All are taken on the final mesh, after count fitting, mirroring and polygon splitting. When symmetry was applied, only the
part of a stroke on the kept side is measured, because the other half of the mesh follows the mirror image and not a
hand-drawn, slightly uneven stroke.

**The intended stroke.** The engine follows a low-passed stroke, so it must be measured against that one. Against the raw
points of a hand-drawn stroke the tangents are noise and a well followed stroke would be reported as `not_followed`
[ARCH: noise of 0.27 quad edges, same output meshes: 20.8 degrees against the raw stroke, 4.1 against the filtered one]. The
wrapper filters a copy of every stroke, after the symmetry cut and thus the same points that the core gets, with the filter
that the core uses:

- *One round* = resample evenly at `h / 4`, with `h` the nominal quad edge, then `n` passes of the binomial filter
  `[1/4, 1/2, 1/4]`. Closed strokes wrap around. The end points of open strokes stay fixed. A stroke with fewer than 5
  samples is left as it is.
- *Strong filter* = 2 rounds of 16 passes. *Light filter* = 1 round of 6 passes.
- **Flow error** uses positions and tangents of the strong filter. **Loop coverage** uses positions of the light filter,
  because the strong one shrinks small loops, with tangents of the strong filter at the same normalised arc length.
  [ARCH: at 0.27 quad edges of noise this gives a flow error of 4.1 degrees and a loop coverage of 0.92, both `followed`.]
  **These figures are for meshes that were solved from the same noisy stroke**, so the edge loop runs where the filtered
  stroke runs. On a mesh that was not, a perfect grid for example, a jittered FLOW stroke is still `followed` (the error
  stays near 4 degrees), but a jittered LOOP is not: its filtered line wanders up to a quarter of an edge from the straight
  row, and the tolerance of loop coverage is 0.15 edges [40 seeds per point spacing: mean coverage 0.64 to 0.72].

**Coverage.** 20000 area-weighted sample points on the cleaned input, from a fixed pseudo-random sequence. A sample is
covered when an output face lies within `max(1.0 * median output edge, 0.01 * D)` and its normal has a positive
dot product with the sample's normal. `D` is the diagonal of the bounding box of the loose part that the sample lies on
(for a mesh in one piece: of the mesh). It is not the diagonal of the file: one stray triangle 200 model sizes away
would make the distance larger than the model, and then nothing can be missing. The ratio is covered samples over all samples. Debris skipped before remeshing
counts as input, so it cannot vanish unnoticed. Known limits: the distance grows with the output edge, so on a wall
thinner than one output edge a sample can count as covered by faces that belong to its surroundings, and coverage is
optimistic there. And small separate parts (teeth, buttons) can all vanish at a ratio of 0.99: each is below the 0.2% of a
lost patch. Only `islands_lost` and `islands_skipped` (section 7.4) reveal that.

**Lost patches.** The core can drop a connected piece of a one-piece sculpt (it keeps only the largest component after its
clean-up), and a missing ear is far below `1 - min-coverage`. So uncovered samples are grouped: two of them belong together
when they are closer than `4 * sqrt(A / 20000)`. Groups of at least 0.2% of the input area are listed in `lost_patches`.

**Flow error.** Measured per record, for FLOW and LOOP. Take the output edges

- whose midpoint is nearer to this record than to any other FLOW or LOOP record, and within this record's radius;
- whose normal (mean of the two end vertex normals) has a positive dot product with the stroke's normal at the nearest
  sample; the normal comes from the file, or from the nearest input face when it is unknown there (a face farther away
  than the input's diagonal is not looked for: such a sample has no normal, and its edges are not tested for the side);
- for which `|tangent . normal|` is below 0.8.

The error is the angle between the edge and the tangent at the nearest sample, both in the tangent plane, folded modulo 90
degrees into 0 to 45 and averaged weighted by edge length. 22.5 is random. `null` when fewer than 4 edges qualify. The
study's `measure.py` pools all strokes and does not test the side of the surface, so its figures are close to these but not
equal. `tests/engine/guide_metrics.py` implements the definition given here.

**Loop coverage.** The share of stroke samples (every quarter of a nominal quad edge) that have an output edge within 0.15
median output edges and within 20 degrees of the stroke tangent.

**Achieved size.** Median edge length of edges closer than 0.7 radius to the stroke, divided by the median of edges
farther than 1.3 radius from every density stroke. `null` when either set has fewer than 8 edges.

**Stroke status:**

| Type | `followed` | `partly` | `not_followed` |
|---|---|---|---|
| flow | error at most 15 degrees | at most 20 | above 20 |
| loop | coverage at least 0.85 | at least 0.60 | below 0.60 |
| density, multiplier below 1 | achieved at most 1.35 x requested | at most 1.7 x | above, or null |
| density, multiplier above 1 | achieved at least 0.75 x requested | at least 0.6 x | below, or null |

A flow error or loop coverage of `null` (too few edges near the stroke) is `not_followed`. A density multiplier of exactly
1.0 asks for nothing and is `followed`.

`ignored` is used when the record had no effect at all, and its `reason` says why: `unsupported` (a SEAM record, or a type
that this build cannot follow), `disabled` (strength 0, or `--guide-strength 0` for FLOW and LOOP), `other_side` (symmetry
dropped it because it lies wholly on the other side; its mirrored copy is the one that counts), or `too_few_quads` (what
the symmetry cut left of it on the kept side is shorter than one quad edge). A stroke that lies wholly off the surface
is not `ignored`: it was given to the core and is measured, so it is `not_followed` with `off_surface`.

`reason` for `partly` and `not_followed`: `too_few_quads` (a closed loop with radius `length / 2 pi` under 4 median edges,
or a stroke shorter than 4), `conflict` (another flow or loop stroke passes within half an edge at 20 to 70 degrees),
`off_surface` (more than half of its points are farther than 2 quad edges from the input), or `unknown`. When several
apply, the first in this order wins. Among the reasons of an ignored record the order is `too_few_quads`, `unsupported`,
`disabled`, `other_side`; so a stroke with strength 0 is `disabled` however short it is, unless the cut left nothing of it.

### 7.4 Codes

Warnings: `guides_unsupported`, `keep_openings_unsupported`, `symmetry_unsupported`, `guides_ignored` (QuadriFlow),
`seam_ignored`, `count_off_target` (more than 15% off), `low_coverage`, `new_openings`, `islands_lost`, `islands_skipped`,
`nonmanifold_input`, `nonmanifold_output`, `strokes_not_followed`, `symmetry_failed`, `asymmetric_source`,
`opening_on_symmetry_plane`, `sharp_edges_dropped`, `openings_closed` (QuadriFlow). Bake: section 13.

- `low_coverage`: the coverage ratio is below 0.97, or a lost patch is larger than 1% of the input area. It is emitted with
  exit 0 as well as with exit 5; the addon must show it in the result box, never only in a log.
- `new_openings`: the output has an opening where the input has none. The boundary edges of the output are grouped into
  loops (connected through vertices). A loop belongs to an opening of the input when at least half of its vertices lie
  within 1.5 edges of a boundary edge of the cleaned input, debris left out; the edge is the larger of the output's
  median edge and the loop's own mean edge. Every other loop is new, and so is every loop but one of several that belong
  to the same boundary loop of the input (a hole torn beside a rim). A loop that belongs to an opening is still new
  where it leaves that opening: two or more of its vertices in a row, joined by boundary edges, that all lie farther
  than those 1.5 edges from every boundary edge of the input are a slit or a bite that runs into the rim, and each
  such stretch counts as one new opening. A rim that is one quad short somewhere has no such stretch. Before the loops
  are formed, a vertex where more than two boundary edges meet is taken apart, one end per edge, so that a hole
  which reaches the rim with one corner is judged as a loop of its own. The pieces that one rim falls into in this
  way are not all holes, though: where the rim of an opening touches itself in a vertex (between two teeth of a
  toothed opening that are closer together than a quad is wide), the piece beyond that vertex is the opening's own
  rim. So of the pieces of one rim that belong to the same boundary loop of the input, the largest is that opening
  (of two as large, one that lies on the input's rim), and another piece is new only when it leaves the input's rim:
  when one of its vertices lies farther than half an edge (a third of the 1.5) from every boundary edge of the input.
  [Before, the hard-surface
  engine's result for an opening with 16 teeth at 1200 quads, which has the two loops of the input, came back with
  `new_openings`: its rim touched itself once, and the 11 vertices beyond that point, none farther than 0.2 edges
  from the input's rim, were counted as a second loop of the same opening.] So a closed input with any boundary edge in the
  output gets the warning, and an input with openings of its own gets it for holes elsewhere and for tears into its
  rims. [Before, a tear that joined the rim's loop was never announced: an open tube with a slit of 35 quads from its
  rim, or with a bite 2 quads wide and 18 deep, came back with exit 0 and no warning.] [Before, only a closed
  input could get it: `thin_plate` with a round hole in its top, organic core at 4000 quads and 60 degrees, came back
  with one to three slits of up to 77 edges at its rim, exit 0 and no warning.]
- `openings_closed` (QuadriFlow worker only, and only when `preserve_boundary` is true): openings of the source are
  closed in the result. The message says how many: "1 opening of the source is closed in the result" or "N openings
  of the source are closed in the result". The engines do not send it.
- `sharp_edges_dropped`: at least one loose part of the result was remeshed without its sharp edges, although
  `--sharp-angle` asked for some: the quad cover that kept them was unusable or far out of scale, so the core solved
  that part again without them (as with `--sharp-angle 180`). The message says on how many parts. It happens with a
  sharp angle near 0, on damaged parts, and on a rough surface with a sharp angle of 20 to 45 degrees, where every
  bump counts as an edge. Among the solves of the count fit one that kept its edges is preferred, so the warning means
  that the chosen result had no such alternative within 15% of the count. [Before, the report said nothing: hard core,
  blob at sharp angle 1; organic core, a sphere with 1% noise at 30 degrees, which also took minutes.]
- `asymmetric_source`: symmetry was asked for and (a) `symmetry.asymmetry` is above 0.01, or (b) a connected group of
  input samples (grouped as lost patches, section 7.3) of more than 1% of the input area has its mirror images farther
  from the input than `max(median output edge, 0.01 * the model's diagonal)`, or (c) a loose part that is not debris
  has most of its mirror image that far from the input (up to 16 of its triangles are asked). Debris counts in none
  of the three: it is not in the result, so it cannot make the mirrored side misfit. (b) and (c) catch what the
  mean hides: a part on one side only, which section 11 step 6 mirrors when it lies on the kept side. [A ball of 2% of
  the area beside a sphere: asymmetry 0.0018, a second ball in the result, and no warning before.]
- `islands_skipped`: at least one loose part of the input was left out before remeshing as debris, because its area is
  below `4 e^2` and it would get fewer than four quads (`e` of section 3; `input.islands_skipped` has the count). When every
  part is that small the job is rejected with `no_faces`.
- `islands_lost`: at least one loose part that was not skipped has a coverage of its own below 0.5 in the result. Both kinds
  are listed in `coverage.lost_islands`. A result in which a part of the input is missing carries one of the two warnings.

Errors, with exit code:

| Code | Exit | Meaning |
|---|---|---|
| `usage` | 2 | bad command line or job file |
| `bad_mesh` | 3 | mesh file is malformed (section 4) |
| `no_faces` | 3 | no usable triangle: the file has no faces, or every loose part is debris (above) |
| `not_triangles` | 3 | input face without exactly 3 corners |
| `bad_index` | 3 | corner index out of range |
| `non_finite` | 3 | NaN or infinite coordinate |
| `zero_area` | 3 | the surface has no area: the file has faces, but all of them are degenerate, or no loose part has an area above `1e-12` of its own diagonal squared. The size of the file does not count: a sound model with a stray triangle millions of sizes away is remeshed |
| `too_many_islands` | 3 | more than 5000 loose parts after welding |
| `bad_guides` | 3 | guides file is malformed (section 5) |
| `not_manifold` | 3 | QuadriFlow refused the mesh |
| `read_failed` | 4 | a file cannot be opened or read; its content is never the reason |
| `write_failed` | 4 | a file cannot be written or renamed |
| `empty_result` | 1 | no solve produced a face |
| `internal` | 6 | exception |

## 8. Exit codes

| Code | Meaning | Output and report |
|---|---|---|
| 0 | success, possibly with warnings | written |
| 1 | empty result | none |
| 2 | usage error | none |
| 3 | input rejected | none |
| 4 | read or write error, or nobody reads stdout any more (section 9) | none |
| 5 | incomplete: coverage is below `--min-coverage`, or a requested map failed | written, `status` is `incomplete` |
| 6 | internal error, including an uncaught Python exception | none |
| killed by a signal | crash or cancellation; Python sees a negative code on POSIX and 1 on Windows after `TerminateProcess` | none |

Exit 5 is the loud coverage failure of PLAN section 6. The addon still imports the mesh, so that the artist can see
what is missing, but marks it partial and shows a red message. It is never presented as a normal success.

## 9. Cancellation and lifetime

- **Cancel is a kill.** The addon calls `terminate()` (SIGTERM, or `TerminateProcess` on Windows), waits 0.5 s, then
  calls `kill()`. Children install no handler, need no cleanup, and leave at most `.part` files in the job directory.
- The addon knows that it cancelled, so no exit code is reserved for it.
- **If Blender dies, the child must end by itself.** The engine checks the result of writing and flushing every stdout line,
  on every platform. On failure it calls `_exit(4)` at once and writes no further file. On POSIX the default SIGPIPE action
  usually ends it first and must not be changed; Windows has no SIGPIPE, so there the check is the only protection against
  an engine that keeps running for minutes. Python workers treat `BrokenPipeError` and `OSError` on stdout the same way.
- Only one job runs at a time per Blender session.

## 10. Openings

The core closes every boundary loop of up to 65 output edges [STUDY], which shuts eye sockets and sleeves. Simply
switching that off would leave accidental holes from extraction, so loops are classified.

A boundary loop of the raw extracted mesh is a **real opening** when at least half of its vertices lie within one
working-mesh edge of a boundary edge of the working mesh. All other loops are **artefacts**.

| Loop | `--keep-openings 1` | `--keep-openings 0` |
|---|---|---|
| artefact | filled if at most 65 edges | filled if at most 65 edges |
| real opening | kept | filled if at most 65 edges |
| on the symmetry cut | kept until mirroring | kept until mirroring |

The last row wins over the others. A loop is **on the symmetry cut** when at least two consecutive vertices of it lie within
0.25 working-mesh edges of the plane. Such a loop is never filled, even if the rest of it is an opening or an artefact.
[ASSUMED value; cut vertices of the study's binary ended within 0.4% of an edge, so there is a wide margin. E1 confirms it.]

## 11. Symmetry

`--symmetry-plane nx,ny,nz,d` with a unit normal. The side `n.p >= d` is kept and mirrored. The addon passes the
source object's local X = 0 plane with the normal pointing to local +X.

The engine must do this [ARCH: checked with the study's binary on a sphere and a head-like blob; cut vertices ended
within 0.4% of an edge length from the plane]:

1. Snap vertices closer than `1e-6` of the model's diagonal (section 7.2) to the plane onto it, clip triangles exactly at the plane, share the new
   vertices between neighbours, keep the positive side. The engine also snaps a vertex that is nearer to the plane than
   a tenth of its shortest edge: the cut would otherwise get sliver edges, and a core keeps boundary vertices where they
   are. It moves the surface by less than a tenth of an input edge. [Measured with both guides cores on 16 symmetric
   runs, with and without this extra snap. A sphere whose vertices lie 1e-5 and 1e-3 beside the plane, 2000 quads,
   organic core: 8 irregular vertices and all quads with it; 90 and 59 irregular vertices, triangles, and 38 and 12
   vertices of the result a little beside the plane without it. Hard core: 8 against 20 and 36. So it stays.]
2. Clip strokes the same way: split them at the plane, drop the negative parts, put the cut points exactly on the plane.
   A closed ring that crosses the plane becomes an open stroke with both ends on it. A closed stroke that is wholly on
   the positive side stays closed. Pieces shorter than one quad edge are dropped. A FLOW or LOOP stroke that lies wholly within
   one quad edge of the plane (a centre line) is not cut and not given to the core, because the cut itself is already an
   edge loop there; it is measured as usual, against the whole mesh.
3. Remesh the half with target `N / 2`. The cut boundary must never be filled, whatever `--keep-openings` says.
   [ARCH: with the unmodified core, every cut loop of 65 edges or fewer was closed and the result was useless.]
4. Move the vertices of loops on the symmetry cut (section 10) that are closer than half an edge to the plane exactly
   onto it. Mirror the rest. The two halves share the plane vertices, so there is no welding tolerance. Reverse the
   winding of the mirrored faces.
   **Corner of an opening.** Where an opening of the input crosses the plane, the boundary of the half turns from the
   cut into the rim of the opening. The vertex of the rim next to the cut is moved to the point where the input's rim
   crosses the plane, when it is within one working-mesh edge of that point, and counts as a plane vertex from then
   on (unless a whole face would come to lie in the plane). Without this the mirrored rim can have a notch at the plane:
   the core does not always put a vertex into that corner [bowl at 1000 quads: notches 1.1 and 1.4 edges deep, with
   both cores]. **A corner takes one vertex:** of several rim vertices near the same corner the nearest, and none when
   the move would leave an edge shorter than 0.2 working-mesh edges. When that short edge would end in a plane vertex
   that lies within half an edge of the corner, the cut already ends there: that vertex slides along the plane into the
   corner, and the rim vertex stays. [Sphere with an opening across the plane, 500 to 1000 quads, and the `dirty`
   asset: the rim vertex was moved into a corner that the cut's last vertex already held, which left an edge of 0.0
   to 0.08 median edges on the symmetry line.]
5. Accept only if no output edge has more than two faces because of the join, and no boundary edge remains at the
   plane except where the input had an opening there. "At the plane" is: its middle within half an edge of the plane,
   or one of its ends on it (a face is missing at the cut, and its mirror image with it). An edge of the input's
   boundary that step 1 put into the plane is part of the cut and no opening: the rim of a half model does not excuse
   a hole beside it. [Hard core, half cube at 1000 and 2000 quads and half blob at 500 and 1000: mirrored results with
   holes of 4 to 8 edges at the plane were accepted before these two rules.]
   **One more solve.** When the join of a solve fails and no earlier solve of the fit was usable, the half is solved
   once more at another scaling before step 6, if `--fit-iterations` allows another solve: the next scaling of the fit,
   or, when the count was already within the tolerance, 3% coarser or finer, towards the target. A hole at the cut
   comes and goes with the scaling. [Organic core, the blob's three Loop rings with their copies at 4000 quads: the
   half had a hole of 13 edges where the mouth ring meets the cut; the second solve joins.] A second failure, or a half
   that does not cover the source, goes to step 6 at once.
6. **Fallback:** if step 5 or the coverage check fails, remesh the full surface without symmetry in the same process,
   set `symmetry.applied` to `false` and warn `symmetry_failed`. The coverage check uses `--min-coverage`. A plane that
   leaves nothing on the kept side takes the fallback as well. So does **a mesh that the plane does not cut**: no vertex
   on the other side, and no edge in the plane. Its mirror image would be a second, separate copy, surface that the
   source does not have, so nothing is mirrored. A half model whose open rim lies in the plane is not such a mesh: it has
   edges in the plane, and it is mirrored and joined there like any cut (the source then counts as asymmetric and
   `asymmetric_source` says so). Loose parts are not judged one by one: with parts on both sides, a part wholly on the
   kept side is mirrored, as for two eyeballs; when the source has no such part on the other side, the result has one
   more part than the source and `asymmetric_source` says so (section 7.4). The addon's plane is the source's local
   X = 0.

The addon sends strokes together with their mirrored copies whenever symmetry is on, and for a stroke that crosses the plane
it sends the mirrored parts as separate records (ARCHITECTURE section 8.4). So dropping the negative side loses nothing, and
it does not matter on which side the artist drew. The one exception is a closed loop that crosses the plane off-centre: only
its positive part counts, and the addon warns about it. Known limit: with `--keep-openings 0`, an opening that crosses the
plane merges with the cut and stays open; the engine warns `opening_on_symmetry_plane`.

## 12. Determinism and environment

Two runs of the same binary on the same machine with the same files and options must write byte-identical `.rpmesh`
files, for any `--threads` value. Results may differ between platforms and architectures.

- Multithreaded Accelerate makes results vary [STUDY]. On macOS only (`#ifdef __APPLE__`; MSVC has no `setenv`) the engine
  calls `setenv("VECLIB_MAXIMUM_THREADS", "1", 1)` as the first statement of `main`. The addon also sets the variable in the
  child's environment.
- No wall-clock decisions: count fitting is limited by iterations, never by time.
- Random sampling uses a fixed seed. Results never depend on the order of an unordered container or on addresses.

| Variable | Read by | Effect |
|---|---|---|
| `VECLIB_MAXIMUM_THREADS` | Accelerate | must be 1 |
| `RETOPRO_ENGINE_CMD` | addon | JSON list that replaces the organic engine executable, `retopro-engine` (tests use it for the fake engine). It does not replace the hard-surface one |
| `RETOPRO_ENGINE_HARD_CMD` | addon | the same for the hard-surface engine executable, `retopro-engine-hard` |
| `RETOPRO_ENGINE_LOG` | engine | `1` enables the core's verbose stderr |
| `RETOPRO_KEEP_JOBS` | addon | `1` keeps job directories |
| `BLENDER_USER_RESOURCES`, `_CONFIG`, `_SCRIPTS`, `_EXTENSIONS` | child Blender | always set by the addon to subfolders of `<job>/profile` so that a child never touches the user's files |

On Windows the engine converts its wide command line to UTF-8 and opens files through the wide API.

## 13. Blender workers

### 13.1 Launch

```
<bpy.app.binary_path> -b --factory-startup --python-exit-code 6 --python <worker.py> -- <job.json>
```

with the environment of section 12. Common job fields:

```json
{"schema":1, "kind":"quadriflow", "report":"/abs/report.json"}
```

A worker with an unknown `schema` or `kind` exits 2. Workers use the shared helper `core/worker_util.py`
(ARCHITECTURE section 6.6), which emits events, empties the scene, turns exceptions into an `internal` error with exit 6, and
writes the report.

**Every worker starts from an empty scene.** `--factory-startup` still loads the default cube, light and camera, and the cube is
hit by bake rays [ARCH: AO of a convex sphere at the origin averaged 0.571 with the cube present and 1.000 without it]. The
helper therefore calls `bpy.ops.wm.read_factory_settings(use_empty=True)` before the job starts. An empty scene has no World.

### 13.2 QuadriFlow job

```json
{"schema":1,"kind":"quadriflow","report":"...","input":"/abs/in.rpmesh","output":"/abs/out.rpmesh",
 "target_quads":5000,"seed":0,"preserve_sharp":false,"preserve_boundary":true,
 "symmetry_plane":[1.0,0.0,0.0,0.0],"had_guides":true}
```

- `symmetry_plane` is `null` or `[nx,ny,nz,d]`. QuadriFlow mirrors only across local X = 0, reads the axis from the mesh
  (`mesh.use_mirror_x`; `use_mesh_symmetry=True` alone does nothing), keeps the negative X side and leaves the two halves
  unconnected. So the worker moves the mesh so that the plane becomes X = 0 with the kept side of section 11 on negative X,
  runs QuadriFlow, moves the result back, joins the halves at the plane and checks the result as in section 11. When that
  fails it remeshes the whole surface, sets `symmetry.applied` to `false` and warns `symmetry_failed`.
- `preserve_boundary` is the addon's Keep Openings. `preserve_sharp` is on when the sharp angle is 60 degrees or less;
  QuadriFlow's own threshold cannot be set.
- The worker measures coverage as in section 7.3 and ends with exit 5 below 0.9. It does no count fitting; it warns
  `count_off_target` like the engine. Its report has `tool` `quadriflow-worker`.
- Its report has the fields of section 7.2 as the engine's has them: `coverage.lost_islands` (at most 20 entries) with
  the warning `islands_lost`, `symmetry.asymmetry` with the warning `asymmetric_source`, and
  `output.new_boundary_loops` with the warning `new_openings`, counted loop by loop as in section 7.4.
  `coverage.lost_patches` is always empty. With `preserve_boundary` true it also warns `openings_closed` (section 7.4)
  when openings of the source are closed in the result.
- A mesh that the symmetry plane does not cut is solved without symmetry (section 11, step 6): `symmetry.applied` is
  `false`, and the worker warns `symmetry_failed` and `asymmetric_source`.
- QuadriFlow rejects edges shorter than about 1e-4 units and calls that "not manifold" [STUDY]. The worker scales the
  mesh so that its shortest edge is at least 1e-3, then scales back. Zero-length edges give `not_manifold`.
- `had_guides` true adds the warning `guides_ignored`.
- The result is not repeatable [STUDY], so the determinism rule does not apply.

### 13.3 Bake job

`pair.blend` is written by `bpy.data.libraries.write(path, {low, high}, path_remap='ABSOLUTE', fake_user=False)`.

```json
{"schema":1,"kind":"bake","report":"...","library":"/abs/pair.blend",
 "low":"Head_retopo","high":"Head","uv_layer":"RetoProUV",
 "resolution":2048,"margin":16,
 "cage":{"mode":"AUTO","extrusion":0.0,"ray_distance":0.0},
 "maps":[
  {"type":"NORMAL","file":"/abs/maps/Head_retopo_normal.png","format":"PNG16","samples":4,"convention":"OPENGL"},
  {"type":"HEIGHT","file":"/abs/maps/Head_retopo_height.exr","format":"EXR32"},
  {"type":"AO","file":"/abs/maps/Head_retopo_ao.png","format":"PNG8","samples":32},
  {"type":"COLOR","file":"/abs/maps/Head_retopo_color.png","format":"PNG8"}]}
```

- `low` and `high` are object names inside the library. The worker uses the objects that the library load returns, never a
  lookup by name, and only these two are render-enabled. `cage.mode` is `AUTO` or `MANUAL`; the two distances are world
  units and are used only for `MANUAL`.
- `high` names `<source> baked`: a copy of the source with its modifiers applied, which the addon makes and writes into
  `pair.blend` in place of the source object itself. (The example above shows the name of the source for short.)
- Optional: `frame` (integer) and `subframe` (0 to 1), the time at which an animated source is baked. Without them it is
  the scene's first frame. The addon sends the current frame.
- `format`: `PNG8`, `PNG16`, `EXR32`. HEIGHT allows `PNG16` and `EXR32`. The addon offers a choice for NORMAL and HEIGHT
  only; AO and COLOR are always `PNG8`.
- `convention`: `OPENGL` (green up) or `DIRECTX` (green flipped).
- Maps are written inside the job directory. The addon moves them to the user's folder after success, so a cancelled
  or failed bake never touches that folder.

Report fields next to the envelope (`tool` is `bake-worker`):

```json
{"maps":[
  {"type":"NORMAL","file":"...","format":"PNG16","width":2048,"height":2048,"colorspace":"Non-Color",
   "convention":"OPENGL","seconds":0.7,"ok":true},
  {"type":"HEIGHT","file":"...","format":"EXR32","width":2048,"height":2048,"colorspace":"Non-Color",
   "midlevel":0.0,"scale":1.0,"min":-0.07,"max":0.06,"seconds":1.3,"ok":true}],
 "cage":{"mode":"AUTO","extrusion":0.029,"ray_distance":0.065,"max_outward":0.021,"max_inward":0.018,"diagonal":3.4},
 "miss_ratio":0.0002, "uv":{"flipped":0,"overlap_ratio":0.0,"out_of_bounds":0}}
```

- **Height** is the signed distance along the low-res surface's interpolated normal, in world units, positive
  outwards. `EXR32` stores it raw (midlevel 0, scale 1). `PNG16` stores `0.5 + h / (2 S)` with `S = max |h|`
  (midlevel 0.5, scale `2 S`). Consumers always read `midlevel` and `scale` from the report.
- `colorspace` is `sRGB` for COLOR and `Non-Color` for the rest. PNG files of the other maps carry no sRGB tag, so that
  no program converts their values.
- `convention` is present only for NORMAL; `midlevel`, `scale`, `min` and `max` only for HEIGHT.
- `cage`: `max_outward` and `max_inward` are the measured distances behind an `AUTO` cage and `null` for `MANUAL`.
- `miss_ratio`: the share of the texels inside UV islands whose ray did not reach the source. **When no ray at all reaches
  it, the job fails** with `empty_result` (exit 1) and "No ray reached the source. Check the cage distance", instead of
  writing empty maps.
- A map that fails gets `"ok":false`, a `message`, `"file":null` and a `map_failed` warning. The others continue, and the
  worker exits 5. If no map succeeded it exits 1 (`empty_result`). A map file that cannot be written is such a failed
  map, not a `write_failed` of the job; `write_failed` is for the report.
- With `no_color_source` the COLOR map is still written (the default grey) and counts as good.
- `uv.out_of_bounds`: the number of faces of the low-res that lie outside the 0 to 1 range of the UV map. They are
  missing in the maps, and the worker warns `uvs_outside_image`.
- Warnings: `large_cage` (extrusion above 5% of the diagonal), `high_miss` (miss ratio above 0.02), `flipped_uvs`,
  `overlapping_uvs`, `uvs_outside_image`, `no_color_source` (the source has neither material nor colour attribute),
  `color_approximate` (a material's base colour could not be read directly, so its colours can be too dark, or black
  where it is metallic; also sent for a material that reads the location or the random number of the object through
  Object Info, which a bake cannot give it),
  `paint_unused` (the source has a colour attribute, but every material shows one plain colour and none reads an
  attribute, so the paint is not in the COLOR map; the message names the attribute), `map_failed`,
  `modifiers_ignored` (the low-res had modifiers of the user's own). One warning is not the worker's: the addon
  itself adds `missing_images` to the bake's manifest when image files of the source's materials were not found.

## 14. Versioning

`protocol`, the two file `version` fields and `schema` are separate integers, all 1. Adding an event, a field, a code or
an option with a default does not change them. Any change that would make an old reader misread a new file does.
