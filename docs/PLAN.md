# RetoPro: plan

A Blender extension that generates quad retopology for a selected high-res mesh, lets the artist steer the
edge flow with marker strokes drawn on the surface, then unwraps the result and bakes maps from the
high-res onto it.

Status: plan written 2026-12-23 after a feasibility study (reports in `docs/research/`, prototype code in
`prototypes/`). Target: Blender 5.3+.

## 1. Decisions (made by the project owner, 2026-12-23)

| Topic | Decision |
|---|---|
| Engine | Fork of AutoRemesher's C++ core (MIT), built as a headless native engine. Blender's built-in QuadriFlow is the no-guides fallback. |
| Guide strokes | Flow direction, exact edge loop, density painting, plus a Seam stroke type for UVs. |
| Platforms | macOS, Windows, Linux. Only macOS Apple Silicon can be tested on the development machine; Windows and Linux are compiled by GitHub Actions. |
| Mesh types | Mixed. Neutral defaults plus Organic and Hard Surface presets. |
| UI | Six-screen wizard with Back/Next and a clickable step indicator for jumping back to completed steps. |
| UVs | Auto unwrap. Seam strokes and exact-loop strokes cut seams; flow strokes orient the UV islands. Existing user UVs are respected. Bake is locked until the low-res has UVs. |
| Bake maps | Normal, height/displacement, ambient occlusion, colour transfer. |
| Audience | Public release: installable extension zip, licence notices, README and user guide in the first version. |
| Partial result | If the engine misses more than 10% of the surface, the partial mesh is still imported, marked with a red warning. |
| Openings | "Keep openings" is on by default. |
| Ring close gap | Tunable on the Guides screen ("Ring Close Gap"), default 25% of the model's size; it is the largest gap across which two halves of a ring are joined. |
| Models | The hardest tasks (guides in the engine core, the engine wrapper, engine integration, addon integration) run on Fable; the guides core at max effort. Everything else runs on Opus 5.6. |
| Guides core versions | Two independent implementations of the guides core were built (E1 and E1b). Both are kept as delivered in `engine/variants/` for later use; either can be built with `tools/build-engine.sh --core-root`. The owner compared results from both blind, side by side (2026-12-23): E1 looked better on every face and head model, E1b on every hard-surface model, and the judge's measurements agree that only E1b keeps sharp edges. **Decision: both ship, chosen by mesh type.** E1 is the organic core (binary `retopro-engine`), E1b the hard-surface core (live copy in `engine/hard/`, binary `retopro-engine-hard`). The Generate screen has a **Surface Type** switch (Organic or Hard Surface): the Organic and Hard Surface presets set it, and it can be flipped by hand, which makes the preset Custom. The addon never runs the other core silently. |
| Licence | GPL-3.0-or-later for the addon; the forked C++ core keeps its MIT headers. |

## 2. What the study established

Verified by building and running on this machine:

- **The engine builds headless.** AutoRemesher's core compiles with no Qt and no source patches into a
  1.2 MB executable that links only system libraries (TBB static). 500k triangles to 10k quads takes about
  1.5 s; 1.3M triangles to 10k quads about 2 s.
- **Guide strokes work in a prototype.** Median angle between output edges and the stroke fell from
  43 to 10 degrees (capsule helix), 24 to 3 (sphere) and 22 to 9 (head-like blob); 22.5 is random.
  Three later pipeline stages undo guidance unless each is protected, and strokes must be smoothed.
- **Exact loops mostly work.** Snapping a vertex path onto the stroke and reusing the sharp-edge
  constraint gave 100% median stroke coverage on the capsule and 97% on the blob (worst case 73%).
- **Density painting works for "finer".** Asking for 0.35x edge length gave 0.39x on the blob.
- **Stroke drawing** works with a Grease Pencil object set to surface placement and the stock Draw tool;
  eraser, smoothing, pressure and saving come for free.
- **Baking** works in a child Blender process: about 4 s at 2K and 14 s at 4K for normal plus height on a
  roughly 780k-triangle source. Height is accurate to about 1.7e-5 units on a 2.6-unit model.
- **Packaging**: a prototype extension builds, validates, installs and passes 10 of 10 headless tests.
- **Licensing**: no GPL or LGPL code is compiled into the core.

Known limits to design around:

- **This is a guided remesher, not an anatomy generator.** The addon in the reference video advertises
  automatic eye and mouth loops with no markers. RetoPro produces those loops only where the artist draws
  ring strokes. A single ring did not give convincing nested eye loops in a quick test.
- **Exact loops are not a guarantee.** They become unreliable when the loop radius is under about
  3 to 4 quads, and clean-up passes can still break one. The UI must warn and report unfollowed strokes.
- **Density "coarser" is unreliable**; v1 ships "finer" as the supported direction and marks "coarser"
  experimental.
- **The core undershoots the requested quad count** (34 to 83% of target) and reports success even when
  it drops parts of the mesh. The engine wrapper must fit the count and check surface coverage.
- **The core fills openings** of up to 65 edges (eye sockets, sleeves). The fork needs a switch.
- **All guide tests used smooth synthetic shapes.** No real sculpt has been tested yet.
- **Not yet exercised**: anything in an interactive Blender window (headless Blender dispatches no events),
  and anything on Windows or Linux.
- **Distribution**: extensions.blender.org may not accept a custom compiled binary. Plan on a self-hosted
  zip first. macOS public distribution without Developer ID signing and notarization may be blocked by
  Gatekeeper.

## 3. The wizard

A "RetoPro" tab in the 3D Viewport sidebar. One screen at a time, Back/Next at the bottom, and a step
indicator at the top whose completed steps are clickable.

1. **Source.** Pick the high-res mesh (Use Selected). Shows triangle count and a health check
   (holes, non-manifold areas, loose pieces) with a one-click fix that works on a temporary copy. Choose a
   preset: Organic, Hard Surface or Custom. The original mesh is never modified.
2. **Guides** (can be skipped). Draw on the surface with four colour-coded markers:
   Flow (edges run along the stroke), Loop (an edge loop lies on the stroke), Density (finer quads here),
   Seam (UV seam here). Mirror X, erase, clear all, per-type visibility. Strokes are saved in the .blend.
3. **Generate.** Surface type (Organic or Hard Surface: which of the two engine cores runs; set by the
   preset, can be flipped by hand), target quad count, adaptive density, sharp-edge angle, symmetry, guide
   strength, keep openings. Generate shows a progress bar, cancels with Esc, and Blender stays responsive. The result is
   a new `<name>_retopo` object drawn as a wire overlay, with stats: quad count, percentage of quads,
   poles, and which strokes were not followed. Regenerate replaces it. Next unlocks once a result exists.
4. **UVs.** Auto Unwrap (seam and loop strokes cut seams, flow strokes orient islands, remaining seams are
   placed automatically) or Use My UVs. Checker preview. Next unlocks once the low-res has UVs.
5. **Bake.** Choose maps (Normal, Height, AO, Colour), resolution, margin, cage distance (automatic, with
   override), output folder and format. Progress per map, cancellable.
6. **Done.** Preview material with a mode switch (normal map or displacement, not both at once), open
   output folder, Start Over.

## 4. Architecture

```
blender-retopro/
  engine/        C++ engine: forked AutoRemesher core with guides, plus a command-line wrapper
  addon/retopro/ Blender extension (Python), with the engine binary in bin/<platform>/
  tests/         headless Blender tests and engine acceptance tests
  tools/         build, dev-install and isolated-Blender scripts
  docs/          plan, architecture, engine contract, user guide, research
  prototypes/    code from the feasibility study (reference only)
  .github/       CI that builds the engine for macOS, Windows and Linux
```

- **Engine as a subprocess.** The addon writes a binary mesh file and a guides file, launches the engine,
  reads JSON progress lines, and kills the process to cancel. A crash in the engine becomes an error
  message instead of taking Blender down.
- **Engine wrapper responsibilities**: input validation, welding, unit-box normalisation, quad-count
  fitting, coverage check, hole-fill switch, deterministic output, clear exit codes.
- **Guides in the core**: strokes arrive as world-space polylines with type and strength, and are
  projected onto the internal working mesh after isotropic remeshing.
- **Guide drawing**: one Grease Pencil object parented to the source, one layer and material per stroke
  type; a single module owns all Grease Pencil API access.
- **Baking and the QuadriFlow fallback** run in child headless Blender processes with the same progress
  protocol as the engine.
- **State**: settings on the Scene, the high-to-low link on the Object, running-job state in Python.

The detailed interfaces are specified in `docs/ARCHITECTURE.md` and `docs/ENGINE_CONTRACT.md`.

## 5. Build phases

Each phase is run by task-specific agents (Claude Opus 5.6) and ends with something that runs.

1. **Design.** Architect writes the architecture and engine contract from the research; three critics
   attack it (engine, addon, wizard against the decisions above); architect revises.
2. **Scaffold.** Engine tree that builds the unmodified core behind the contract; addon skeleton with
   every module stubbed, the job runner and the wizard shell.
3. **Build**, in parallel:
   - Engine: guides in the core (flow, loop, density); command-line wrapper and robustness; then
     integration with acceptance tests; then cross-platform build and CI.
   - Addon: wizard UI; source and health check; guide drawing; generate; UVs; bake; result and preview
     material; packaging, licences and docs.
4. **Integrate.** One end-to-end headless run: source, synthetic strokes, generate, unwrap, bake, verify.
5. **Review.** Independent reviewers per area, each finding adversarially verified, then fixes.
6. **Hands-on check** in a real Blender window by the project owner (mouse and tablet).

## 6. Acceptance criteria for v1

- Engine: flow-guided median edge error at most 12 degrees on the synthetic scenes; loop coverage median
  at least 90%; output quad count within 15% of target on closed test meshes; no silent loss of surface
  (coverage check fails loudly); identical output on repeated runs.
- Addon: the full wizard path runs headless end to end on a test sculpt and produces a retopo object,
  UVs with no flipped or overlapping faces, and non-empty normal, height, AO and colour maps.
- The user's original mesh and Blender preferences are never modified.
- Extension zip builds and validates; licences and third-party notices are bundled.
- CI definitions exist for all three platforms. Windows and Linux binaries are untested until CI runs.

## 7. Open items that need the project owner

- A hands-on drawing test with mouse and tablet once the Guides screen exists.
- One or two real sculpts to test guides and loops on.
- A GitHub remote, when CI for Windows and Linux should run.
- Whether to pursue Developer ID signing and notarization for macOS releases.
- Whether to ask the Blender extensions moderators about compiled binaries, or stay self-hosted.

Raised during the build (2026-12-23), none of them blocking:

- **Wording of the Surface Type switch**, written without being shown first: description "What kind of shape the
  high-res mesh is. RetoPro has one engine for each kind"; items "Faces, bodies and sculpts: soft shapes with
  flowing edge loops" and the hard-surface counterpart; the result line "Made by the Organic/Hard Surface engine";
  the notice "Surface Type changed since this result. Regenerate to use it". There is no button that flips the
  switch from the "engine missing" box.
- **Acceptance per core**: a criterion of section 6 counts for the core that the switch sends that kind of mesh to,
  and both cores must never crash or hang on any mesh. This is the orchestrator's reading of the two-core decision.
- **Quad count on hard-surface meshes**: the hard-surface core misses the 15% limit on some (gear up to +61%,
  always with a warning). Fix before release, or accept a wider limit for hard-surface meshes.
- **Raw hand-drawn Loop strokes**: the contract asks for "followed"; both engines reach only "partly" on raw
  jittered points, and "followed" on strokes smoothed the way the addon sends them. Improve the engines, or make
  the contract say that strokes arrive smoothed.
- **Small separate parts** (teeth, buttons) collapse in both engines; the warning names them. Fix in the engines,
  or have the Source screen advise remeshing such parts separately.
- **Guide line offset** from the surface: 0.001 of the model size, or larger.
- **UV seams on limbs**: a limb stays one island only at Seam Angle 180.
- **Hard-surface chamfers**: a 60 degree sharp angle does not see 45 degree chamfers.
- **oneTBB's third-party notices**: ship them or not.
- **Intel Macs**: the macOS package is arm64 only until it is built with `--universal`.
- **Website and download link** for the manifest and the user guide.

Raised by the Review phase (2026-12-24), none of them blocking:

- **Notices and questions added by the review's fixes**, written without being shown first:
  - the notice "The source or the retopo was moved, turned or scaled on its own since this result. Put it back, or
    Regenerate", its twin after a bake ("... since this bake. Put it back, or bake again"), and a question before
    Bake in the same case ("Put it back first, or bake anyway");
  - the error "NN% of the map found no surface of the high-res mesh. Is the retopo still on it? The earlier maps
    were kept" (with a hand-set cage the maps are still replaced, with a warning);
  - the notices "The shading of the retopo (smooth, flat or sharp edges) changed since this bake. Bake again" and
    "The colours of the source changed since this bake. Bake again";
  - Regenerate now also asks before it discards materials, paint, creases and custom attributes of the retopo;
  - a retopo that was edited while a Regenerate ran is kept as a hidden object "<name>_before";
  - "Unwrap Again" keeps a hand-edited map as a UV map "RetoProUV edited";
  - four Source texts ("The source is no longer a mesh. Pick a high-res mesh" and the like), and longer tooltips
    for Remove Small Pieces and Auto Unwrap.
- **Auto Unwrap blocks Blender** for up to a minute and a half on dense retopos, with no progress and no cancel.
  Either run it as a job with progress and Cancel, or ask first above a face count with an estimated time.
- **Tests whose expectations were changed** because they asserted what a review finding calls a defect: five in
  `tests/addon` (moved source, the report's addon fields, Unwrap Again over an edited map) and four in
  `tests/engine/test_cli.py` (they follow the new sentence for `new_openings`). Listed under "deviations" in
  `engine/build/recovery/reports4.json`.
- **Contract 7.4**: `new_openings` is now found by comparing opening loops, so an input that already has openings
  can get it; `asymmetric_source` is also sent for a part or patch that exists on one side only.
- **Releases**: the draft-release job needs the engine tests green, and five fail (raw hand-drawn Loop, steep
  stroke with symmetry, jittered S curve). Fix the engines, or accept the misses and change contract and tests.

Raised by the second review round (2026-12-24), none of them blocking:

- **More texts written without being shown first** (the fixers were told to add only texts that state a fact, and
  to propose everything else):
  - Generate: "Sharp edges were not kept on 1 part of the model: the quads there do not follow them" (and for N
    parts); "N loose parts of the source are missing (largest x%)"; "The result has openings that the source does
    not have"; "N openings of the source are closed in the result"; the moved notice now ends with "Put it back"
    alone when maps are baked.
  - Jobs: "Baking maps was stopped because its window was closed" (for any job); "RetoPro cannot write to Blender's
    temporary folder '...': reason".
  - Bake: the question "... moved, turned or scaled on its own since Generate, so the maps would be wrong. Put it
    back first, or bake anyway: maps that miss the source do not replace earlier maps that reached it"; the error
    "N% of the map found no surface of the high-res mesh. Is the retopo still on it? The earlier maps were kept. To
    replace them, delete them or choose another folder"; warnings for missing image files (magenta in the colour
    map), for faces outside the 0 to 1 range of the UV map, and for materials that read the object's location or
    random number. The Bake step no longer shows the moved notice.
  - The copy kept when a retopo was edited during a run is now "<name>_retopo_before", hidden and not rendered.
- **Proposals that were not built**, each waiting for a yes or no:
  - an advice line under the sharp-edges warning ("Raise Sharp Angle, or switch Surface Type");
  - after undo, refresh the wizard only when its objects or step changed, half a second after the last Ctrl+Z
    (today every undo hashes the source: 2.6 s on a 7.9 million triangle sculpt);
  - let another window take over a running job when its window is closed, instead of ending it;
  - a "Replace anyway" choice when a bake that missed meets good earlier maps;
  - ask before a bake whose source has missing image files, instead of warning afterwards;
  - leave loose parts that are too small for the target out of the QuadriFlow fallback and report them (Blender's
    QuadriFlow crashed once in seven runs on such a mesh);
  - a warning when the result has fewer openings than the source, with the RetoPro engines too.
- **Engine behaviour that was decided on the way**:
  - the count fitting now prefers a result without new holes and within 15% of the count over a nearer count with
    a hole, and a result that kept its sharp edges over one that did not;
  - a Loop ring along a jagged rim gives the result of the run without the stroke and is reported "partly";
  - **steep strokes beside a symmetry cut**: following them is possible (21.6 to 13.5 degrees) at the price of the
    quad count in about 1 of 20 guided symmetric runs. Follow or count?
  - **density paint on flat and cylindrical surfaces** does nothing today. Report it to the artist per stroke, or
    invest in the engines so that it works there?
  - a tear into an existing rim is announced from two far vertices in a row; a rim one quad short stays silent.
- **Rounding on Intel, Windows and Linux**: the arm64 Mac build computes slightly different meshes than x86-64
  builds, and the hard-surface core fails three tests with x86-64 rounding. Once that is fixed, all platforms can
  be built with the same rounding (`--no-fma` as the default), which changes every number measured so far a little.
- **What a source archive leaves out**: a new `.gitattributes` keeps `.claude`, `CLAUDE.md` and `prototypes` out of
  release archives (they hold paths of this machine); they would still be in the repository itself.

Raised by the closing round of the review (2026-12-24), none of them blocking:

- **Density paint on flat and cylindrical surfaces**: a prototype exists (`engine/build/review3/DEN/RESULTS.md`).
  It reaches the painted size at 0.5 and 0.25 by halving the quads under the paint inside a ring of three- and
  five-sided corners. Costs: about 20 to 46% more time on such runs, more irregular vertices under the paint, and
  on thin parts (the fins) it lost two points of coverage, so it needs a guard before it ships. Two choices: ship
  it at all, and whether finer paint adds quads to the requested count or takes them from the rest of the mesh.
- **Loop strokes with a gap**: the contract calls a Loop followed at 85% coverage, so up to 15% in one piece may
  have no edge. Proposed: a report field for the longest gap, and "followed" only when the gap is under one quad
  edge.
- **Strokes drawn partly past the surface** are cut without a message (the part on the surface is still sent).
  Proposed text when more than half is lost: "1 Flow stroke partly followed: too far from the surface".
- **Mirrored copies**: up to 30% of a Flow or Loop stroke can go without its mirrored copy when the rest
  duplicates a stroke on the other side. Sending only the part that is no duplicate would be a change of design.
- **Holes longer than 65 edges stay open** on a surface without openings, as the contract says (thin plates at some
  quad counts). Keep the limit, or close such holes too?
- **Count against coverage**: the count fitting takes the solve nearest the count, and on thin limbs that solve
  sometimes loses surface. Should it prefer, among solves within tolerance, one without a coverage warning?
- **New texts**: on the UV screen "1 seam or loop stroke could not be cut, because it is too far from the surface"
  (and for several); the line "The result has N openings that the source does not have" now also appears for a
  source with openings of its own.
- **Unwrap times in the user guide** ("about a second per 1,000 quads") look too high now: 13 s were measured for
  50,000 faces on one smooth mesh.
