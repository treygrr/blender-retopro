# RetoPro architecture

How the repository is divided, what every module exposes, and what each roster agent must deliver.
`PLAN.md` holds the owner's decisions and wins over this file. `ENGINE_CONTRACT.md` ("the contract") defines
everything that crosses a process boundary and is not repeated here.

Evidence tags: **[STUDY]** measured in `docs/research/`; **[ARCH]** checked by the architect in isolated Blender 5.3.1 or
with the study's binary; **[ASSUMED]** the safer choice, not run yet, so the named owner must test it early.

## 1. Rules for every agent

1. Read `PLAN.md`, the contract, sections 1 to 5 here, your work package (section 13), and the sections it names.
2. **Edit only files you own** (section 3). If a file you do not own must change, work around it locally and list the
   exact change under "REQUESTS" in your final report. I1 applies requests.
3. Never use `mcp__blender__*` tools. Start Blender only through `tools/blender-isolated.sh` or `tools/run-tests.sh`.
4. Never install anything system-wide. Never commit. Never touch `~/Library/Application Support/Blender`.
5. Build only in `engine/build/<your agent id>/`. Put temporary files in the session scratchpad or `bpy.app.tempdir`.
   A1 to A8 run their tests with `--own` (section 12.1), so that nobody's half-edited file breaks somebody else's run.
6. Interactive behaviour cannot be seen headless: no events are dispatched and nothing is drawn on screen. Do not claim
   it works. List it under "UNTESTED" in your report.
7. Interfaces in this file are exact: names, argument order, types, return values. You may add helpers inside your own
   package, but never change or remove a listed name.
8. Python: relative imports only, 4 spaces, type hints on public functions, no third-party packages beyond Blender's own
   (numpy, OpenImageIO). Report expected problems as clear messages, never as tracebacks.
9. New Python files start with `# SPDX-License-Identifier: GPL-3.0-or-later`. Files in `engine/src` and `engine/include`
   keep or copy the MIT header; new files in `engine/cli` and `engine/dev` are MIT too.

## 2. System overview

```
 Source mesh --(A2: health check, optional fixed copy)--> engine input ----+
 Guide strokes (A3: Grease Pencil on the original) --extract()--> strokes -+--> retopro-engine --> <name>_retopo (A4)
                                                     |                                               |
                                                     +--> seams and island direction --------> UVs (A5)
 Source mesh (original) ---------------- bake worker (A6) <------------------------------------- <name>_retopo
                                              |
                                              +--> image files --> preview material (A7)
```

- The wizard (A1) shows one step at a time. Each feature package contributes one `StepDef`.
- Generate and Bake run as child processes through one job runner (S2). Everything else runs in Blender's main thread.
- The original mesh is only read. Guides, fixed copy and result are separate objects.

## 3. Repository tree and ownership

### 3.1 How ownership works

- S1 and S2 create every file listed under them. In the build phase each file has exactly one owner, in the "Build"
  column. "frozen" means nobody edits it in that phase; use a REQUEST.
- Ownership moves on only when an agent has finished: `engine/`, its tests and the build script pass from E1/E2 to **E3**,
  then to **E4**. When all A agents and E4 are done, the whole repository passes to **I1**.
- Two agents never edit one file at the same time.
- **A package may have more files than the tree lists.** The owner of a folder adds helper modules inside it as needed
  (`wizard/status.py`, `source/diagnose.py` and `repair.py`, `guides/gpencil.py` and `curves.py`, `generate/texts.py`,
  `uv/seams.py`, `topology.py`, `unwrap.py`, `layout.py` and `checker.py`, `bake/maps.py`, `result/preview.py`, `core/ui.py`).
  Other packages still import only `api.py` and `core` (section 9).

### 3.2 Tree

| Path | Creates | Build owner | Content |
|---|---|---|---|
| `docs/PLAN.md`, `docs/ENGINE_CONTRACT.md`, `docs/ARCHITECTURE.md`, `docs/research/`, `prototypes/` | done | frozen | |
| `docs/USER_GUIDE.md`, `README.md`, `LICENSE` | A8 | A8 | |
| `docs/BUILDING.md` | E4 | E4 | building on each platform, release steps |
| `.gitignore` | S2 | frozen | `engine/build/`, `addon/retopro/bin/`, `dist/`, `tests/out/`, `__pycache__/`, `.DS_Store` |
| `.gitattributes` | E4 | E4 | `export-ignore`: what a source archive leaves out (`docs/BUILDING.md`, Making a release) |
| `tests/out/skeleton/` | S2 (last step) | frozen, not in git | copy of S2's finished addon, base of every `--own` test run |
| `.github/workflows/build.yml`, `.github/scripts/*`, `.github/actions/blender` | E4 | E4 | CI, its smoke test and package check |
| **Engine** | | | |
| `engine/CMakeLists.txt` | S1 | E2 | the engine executable around either core: `retopro-engine` or `retopro-engine-hard` |
| `engine/cmake/deps.cmake`, `engine/cmake/core.cmake`, `engine/cmake/core_stamp.cpp.in` | S1 | frozen until E4 | dependencies; the `retopro_core` static library of either core; the hash of the core's sources that every program carries (12.1) |
| `engine/cmake/driver/CMakeLists.txt` | E3 | E3 | the core driver of either core: `core_driver` or `core_driver-hard` |
| `engine/LICENSE` | S1 | frozen | upstream MIT text |
| `engine/UPSTREAM.md` | S1 | E1 | upstream commit, list of our changes to the core |
| `engine/include/AutoRemesher/*` | S1 | E1 | forwarding headers, copied from upstream |
| `engine/include/retopro/core_api.h` | S1 | E1, additions only | section 10.2 |
| `engine/src/AutoRemesher/*` | S1 | E1 | the forked core, `core_api.cpp`, `guides.*`. This is the organic core |
| `engine/hard/*` | E3 | the agent of the hard-surface core | the hard-surface core with the same layout: `src/`, `include/`, `dev/core_driver.cpp`, `third_party/isotropicremesher/`, `UPSTREAM.md`. It began as a copy of `engine/variants/E1b`. Everything else is shared with the organic core |
| `engine/dev/*` | S1 (stub) | E1 | core-only driver and its own CMake project |
| `engine/cli/*` | S1 (minimal) | E2 | command-line wrapper |
| `engine/third_party/{eigen,isotropicremesher,meshoptimizer,onetbb}` | S1 | frozen, except `isotropicremesher` (E1) | vendored sources |
| **Addon** (`addon/retopro/`) | | | |
| `blender_manifest.toml` | S2 | A8 | |
| `__init__.py` | S2 | frozen | registration order only |
| `core/*` | S2, complete | frozen | shared services, section 6 |
| `workers/__init__.py`, `workers/_bootstrap.py` | S2 | frozen | import stub for child Blenders |
| `workers/quadriflow_worker.py` | S2 (stub) | A4 | |
| `workers/bake_worker.py`, `workers/bakelib.py` | S2 (stub) | A6 | |
| `wizard/*` | S2 (working shell) | A1 | |
| `source/*` | S2 (stub) | A2 | |
| `guides/*` | S2 (stub) | A3 | |
| `generate/*` | S2 (stub) | A4 | |
| `uv/*` | S2 (stub) | A5 | |
| `bake/*` | S2 (stub) | A6 | |
| `result/*` | S2 (stub) | A7 | |
| `LICENSE`, `THIRD_PARTY_NOTICES.txt`, `licenses/*` | A8 | A8 | shipped inside the zip |
| `bin/<platform>/` | S1 (build output) | not in git | see 3.5 |
| **Tools** | | | |
| `tools/blender-isolated.sh` | done | frozen | |
| `tools/build-engine.sh` | S1 | frozen until E3 | section 10.7 |
| `tools/run-tests.sh`, `tools/dev_install.py` | S2 | frozen | section 12 |
| `tools/build_extension.py` | A8 | A8 | section 13, A8 |
| **Tests** | | | |
| `tests/run.py`, `tests/harness.py`, `tests/assets.py`, `tests/fake_engine.py`, `tests/unit/*` | S2 | frozen | |
| `tests/addon/test_wizard.py` | S2 (one smoke test) | A1 | |
| `tests/addon/test_source.py`, `test_guides.py`, `test_generate.py`, `test_uv.py`, `test_bake.py`, `test_result.py`, `test_packaging.py` | S2 (one smoke test each) | A2 to A8 in this order | |
| `tests/engine/guide_metrics.py`, `tests/engine/test_core_guides.py` | E1 | E1 | |
| `tests/engine/test_cli.py` | E2 | E2 | |
| `tests/engine/test_acceptance.py` | E3 | E3 | |
| `tests/engine/hard/*` | E3 | the agent of the hard-surface core | that core's driver tests with their helpers, and the engine tests `test_engine_limits.py` and `test_hard_edges.py` |
| `tests/e2e/test_full_path.py`, `test_installed_zip.py`, `installed_run.py`, `e2e_measure.py` | I1 | I1 | 12.5. `installed_run.py` is not a test module: the second Blender of `test_installed_zip.py` runs it |
| `tests/addon/<package>_spec.py`, `tests/engine/test_contract_spec.py` | independent test authors | I1 after the build; the engine one goes with `tests/engine/` | specification tests, written from the documents alone by somebody who did not read the code. Part of the suites (12.1) |
| `tests/stress/*` | independent test authors | goes with `tests/engine/` | stress corpus (`corpus.py`, `run_corpus.py`) and hard-surface scenes with their own metric (`hard_surface.py`, `HARD_SURFACE_BASELINE.md`). Programs with their own command lines (`tests/stress/README.md`); `tools/run-tests.sh stress` runs them (12.1) |
| `engine/variants/E1`, `engine/variants/E1b` | the two E1 builders | nobody: the owner's archive | the two implementations of the guides core as delivered (PLAN section 1). Read only; either builds with `tools/build-engine.sh --core-root`. Both ship: E1 is live in `engine/` (organic core), E1b in `engine/hard/` (hard-surface core) |

### 3.3 Files that several agents would like to share

| Shared need | Solution |
|---|---|
| Registration list | `__init__.py` calls `register()` of a fixed list of packages. Each package registers its own classes |
| Scene settings | each package defines its own `PropertyGroup`; the frozen `core/scene.py` hangs them under `Scene.retopro` |
| Wizard screens | each package has a `step.py` with a `STEP` object; the frozen `core/steps.py` lists the six packages |
| CMake | three independent files: `engine/CMakeLists.txt` (E2), `engine/dev/CMakeLists.txt` (E1), `engine/cmake/*.cmake` (frozen). The core library globs its sources, so E1 adds files without editing CMake |
| Core and wrapper being edited at the same time | E2 builds against a snapshot of the core; E1 builds a driver without the wrapper (section 10.6) |
| Eight addon packages being edited at the same time | enabling the addon registers all packages, so one syntax error would fail every agent's tests. `tools/run-tests.sh --own <paths>` tests the skeleton plus only the caller's own live files (section 12.1) |
| The stroke filter, used by the core and by the measurement | both sides implement the constants of contract section 7.3. E3 checks that they agree |
| The installed engine binary | only S1, E3, E4 and I1 may install into `addon/retopro/bin/`. E1 and E2 must not |
| Blender profile | `tools/run-tests.sh` makes a fresh profile per run, so parallel runs do not collide |

### 3.4 Registration and import order

- `addon/retopro/__init__.py` calls `register()` of `core.prefs`, `core.job_operator`, `source`, `guides`, `generate`, `uv`,
  `bake`, `result`, `wizard`, then `core.scene`, and unregisters in reverse. Feature packages register their `SettingsPG` and
  operators. `core.scene.register()` then builds the two root classes (`Scene.retopro`, `Object.retopro`) and installs the
  handlers.
- To avoid circular imports, `core/scene.py` and `core/steps.py` import feature modules **inside functions**, never at the top.
  Feature packages may import `core` and other packages' `api` at the top; `api.py` files import only `core` at the top and other
  `api` modules inside functions.
- `core/exchange.py`, `core/job.py`, `core/worker_util.py`, `core/raster.py` and `core/mesh_bridge.py` import nothing but the
  standard library, numpy, `bpy`/`mathutils` where allowed, `core/constants.py` and each other, because child Blenders load them
  without the addon being registered.

### 3.5 Engine binary location

`addon/retopro/bin/<platform>/`, with the platforms `macos`, `windows-x64` and `linux-x64`: `retopro-engine` and
`retopro-engine-hard`, with `.exe` on Windows.
macOS has one folder for all architectures: the local build is arm64 only, the release build is universal2, and the path
does not change.

**There are two engines, one per guides core** (PLAN section 1, "Guides core versions"), side by side in that folder:

| File | Core | `core` in `--version` | Runs for Surface Type |
|---|---|---|---|
| `retopro-engine` (`.exe` on Windows) | organic | `organic` | Organic |
| `retopro-engine-hard` (`.exe` on Windows) | hard-surface | `hard` | Hard Surface |

A package holds both for its platform and nothing else in `bin/`. `tools/build_extension.py` takes the organic one from
`--engine` and the hard-surface one from `--engine-hard`, or without that option from the folder of `--engine` under
its own name (`tools/build-engine.sh --install` and `--build-dir` put both into one folder). The build fails, with a
message that names the file, when one of the two is missing, is for another platform, or when both are the same
program. The tool reads only the headers of the files and never starts them, so a package for another system can be
packed. `tools/dev_install.py` installs nothing of the engines: it prints which of the two are in
`addon/retopro/bin/<platform>/` and the `tools/build-engine.sh` command for a missing one.

## 4. Names and constants (`core/constants.py`)

| Thing | Name | Found by |
|---|---|---|
| Low-res result | object and mesh `<source>_retopo` | `core.scene.find_low`: the scene's link (5.1, `links`) |
| Fixed copy | `<source>_retopro_fixed` | `Scene.retopro.source.prepared` |
| Guide object | object and data `<source>_retopro_guides` | `core.scene.find_guides`: the scene's link |
| Guide materials | `RetoPro Flow`, `RetoPro Loop`, `RetoPro Density`, `RetoPro Seam` | custom property `retopro_guide_type`, and no `retopro_adherence` |
| Guide materials of tinted strokes | `RetoPro <Label> Partly Followed`, `RetoPro <Label> Not Followed` | the same `retopro_guide_type` plus `retopro_adherence` (`partly` or `not_followed`) |
| Guide layers | `Flow`, `Loop`, `Density`, `Seam` | name |
| Marker brush | `RetoPro Marker` | name |
| UV map made by us | `RetoProUV` | `Object.retopro.uv_layer` |
| Checker image and material | `RetoPro Checker` | name |
| Preview material | `<low>_preview` | custom property `retopro_preview` |
| Baked files | `<low>_normal.png` or `.exr`, `<low>_height.exr` or `.png`, `<low>_ao.png`, `<low>_color.png`, `<low>_bake.json`; the extension follows the format setting | bake manifest |
| Baked images | same as the file name without extension | bake manifest |
| Preview modifier | `RetoPro Preview Subdivision` | name |

Blender may add `.001`. **Code finds things by pointer or custom property, never by object name**, and never by role alone:
Shift-D copies `role` and `source`, so a backup copy of a retopo looks exactly like the original. The scene's `links` say
which object is the current one. An object that is not linked belongs to the user: never write to it, never delete it. `role` only
keeps our objects out of the source picker and helps when nothing is linked yet (6.1). File names replace
characters outside `[A-Za-z0-9._-]` with `_`. New objects go into the first collection of the source that belongs to the
scene, or into the scene collection when it has none. When that collection is excluded from the view layer (the source is
then seen through a second one), the new object is linked to the scene collection as well, because outside the view layer
it can be neither shown nor read. `core.scene.link_beside` does all of this.

Guide types: `KINDS = ('FLOW', 'LOOP', 'DENSITY', 'SEAM')`.

| Kind | File code | Label | Colour (RGB) | Alpha |
|---|---|---|---|---|
| FLOW | 0 | Flow | 0.00, 0.55, 1.00 | 1.0 |
| LOOP | 1 | Loop | 1.00, 0.25, 0.05 | 1.0 |
| DENSITY | 2 | Density | 0.10, 0.85, 0.30 | 0.35 |
| SEAM | not written | Seam | 1.00, 0.80, 0.00 | 1.0 |

A stroke that was not followed is tinted magenta (1.0, 0.0, 0.8), and one that was partly followed gets the colour half-way
between its own and magenta. Point colours do not show in the default Solid view, so the tint is a material: the stroke
switches to the "Not Followed" or "Partly Followed" variant of its material (see the table of names). Code that looks for
the normal guide material of a kind must skip materials that carry `retopro_adherence`.

Identifiers: operators `retopro.<snake_case>`; classes `RETOPRO_OT_*`, `RETOPRO_PT_*`, `RETOPRO_PG_*`; sidebar category
`RetoPro`. Step ids, in order: `SOURCE`, `GUIDES`, `GENERATE`, `UV`, `BAKE`, `DONE`.

Guides cores, which are also the names of the two engines (3.5): `CORES = ('organic', 'hard')`, with the labels of
`CORE_LABELS` ("Organic", "Hard Surface") for every text that names an engine. `SURFACE_CORES` maps the values of the
setting `generate.surface_type` to them: `ORGANIC` to `organic`, `HARD_SURFACE` to `hard`.

## 5. State

### 5.1 Scene settings: `context.scene.retopro`

Saved with the file and undoable. Each table is one `PropertyGroup` class in `<package>/props.py`, exported there as
`SettingsPG`. S2 creates all of them exactly as listed; afterwards the package owner owns the file.

**`.links`** (`core/scene.py`, frozen): a collection with one item per source, `{source, low, guides}`, all Object pointers.
Written only through `core.scene.set_link`. [ARCH: links still point at the original after it is duplicated, survive saving, and a
full scene copy gets links to the copied objects.]

**`.cleared`** (`core/scene.py`): a second collection of the same items, of which only `source` is used. `clear_links` records
the source there, and `set_link` takes it out again only when both the low-res and the guides of that source are linked. For
a source in this list nothing is adopted by role (6.1), so that after Start Over with "Delete retopo and guides" a leftover
backup copy does not become the current result, also not when the first new guide stroke links the guides alone.

**`.wizard`** (A1)

| Property | Type | Default | Meaning |
|---|---|---|---|
| `step` | Enum of the step ids | `SOURCE` | current screen |
| `furthest` | Int 0 to 5 | 0 | highest step index reached |

**`.source`** (A2)

| Property | Type | Default | Meaning |
|---|---|---|---|
| `object` | Pointer to Object, mesh, role `NONE` | none | the high-res original. Read it only through `source_api.get_source` |
| `prepared` | Pointer to Object | none | fixed copy, hidden. Belongs to the current source only (9.1) |
| `use_prepared` | Bool | True | feed the fixed copy to the engine when it exists and is up to date |
| `preset` | Enum `CUSTOM`, `ORGANIC`, `HARD_SURFACE` | `CUSTOM` | see 9.2 |
| `fix_method` | Enum `AUTO`, `CLEAN`, `VOXEL` | `AUTO` | |
| `voxel_resolution` | Int 50 to 1000 | 300 | voxels along the longest side |
| `drop_small` | Bool | True | "Remove Small Pieces": Fix leaves out loose pieces below 0.3% of the area of the largest piece (9.1) |
| `health_json`, `health_key` | String | empty | cached health report and the source fingerprint it belongs to |
| `settings_of` | Pointer(Object), hidden | none | the source that health report, fixed copy and progress belong to: `object` as of its last real change |

**`.guides`** (A3)

| Property | Type | Default | Meaning |
|---|---|---|---|
| `active_kind` | Enum of the kinds | `FLOW` | marker in use |
| `mirror_x` | Bool | False | mirror strokes across the source's local X |
| `strength` | Float 0 to 1 | 1.0 | for new Flow and Loop strokes. Density and Seam strokes are always stamped with strength 1 |
| `influence` | Float 0.5 to 10 | 5.0 | influence radius in quads, for new Flow and Loop strokes. Same number as the automatic radius of contract section 5, which gives the reason |
| `density` | Float 0.25 to 2.0, soft max 1.0 | 0.5 | quad size multiplier for new Density strokes; above 1 is labelled experimental, in the tooltip and on the screen while the value is above 1 |
| `density_radius` | Float 0.01 to 0.3 | 0.06 | density brush radius as a share of the source's diagonal |
| `ring_gap` | Float 0 to 1, soft 0.05 to 0.5 | 0.25 | "Ring Close Gap": widest gap between the halves of a Loop or Seam ring, as a share of the source's diagonal (8.4 step 3). 0 never joins two strokes |
| `show_flow`, `show_loop`, `show_density`, `show_seam` | Bool | True | visibility |
| `shadow_strength`, `shadow_influence`, `shadow_density` | Float, hidden | same as above | previous values, for stamping (8.3) |
| `session_json` | String, hidden | empty | what must be restored when drawing ends (8.5). Not empty means drawing is in progress, also after save and reload |

**`.generate`** (A4)

| Property | Type | Default | Meaning |
|---|---|---|---|
| `engine` | Enum `NATIVE`, `QUADRIFLOW` | `NATIVE` | |
| `surface_type` | Enum `ORGANIC`, `HARD_SURFACE` | `ORGANIC` | "Surface Type": which of the two RetoPro engines runs (3.5, 9.2). Set by the preset; a change by hand makes the preset `CUSTOM`. Plays no part with `QUADRIFLOW` |
| `target_quads` | Int 50 to 1000000, soft max 100000 | 5000 | |
| `adaptivity` | Float 0 to 1 | 0.5 | |
| `anisotropy` | Float 0 to 1 | 0.0 | advanced |
| `sharp_angle` | Float, radians, `subtype='ANGLE'` | 80 degrees | |
| `guide_strength` | Float 0 to 1 | 0.8 | |
| `symmetry_x` | Bool | False | |
| `keep_openings` | Bool | True | |
| `display` | Enum `WIRE`, `SOLID`, `HIDDEN` | `WIRE` | how the result is drawn |
| `show_advanced` | Bool | False | the "Advanced" toggle of the screen (7.2); a step cannot use `layout.panel()` (7.1) |

**`.uv`** (A5)

| Property | Type | Default | Meaning |
|---|---|---|---|
| `mode` | Enum `AUTO`, `EXISTING` | `AUTO` | Auto Unwrap or Use My UVs |
| `use_seam_strokes`, `use_loop_seams`, `orient_to_flow` | Bool | True | |
| `seam_angle` | Float, radians | 65 degrees | cone angle for automatic seams |
| `margin_px` | Int 0 to 64 | 8 | empty border around every island, in pixels at 2048; two islands are therefore at least twice as far apart (about 17 px were measured for 8) |
| `show_checker` | Bool | False | |
| `checker_low`, `checker_slots`, `checker_added_slot` | Pointer to Object, collection of `{link, material}`, Bool; all hidden | empty | the material slots of the low-res as they were before the checker was switched on (9.3). In the scene, not in the session, because `show_checker` is saved with the file |

**`.bake`** (A6)

| Property | Type | Default | Meaning |
|---|---|---|---|
| `use_normal`, `use_height` | Bool | True | |
| `use_ao`, `use_color` | Bool | False | |
| `resolution` | Enum `1024`, `2048`, `4096`, `8192` | `2048` | |
| `margin` | Int 0 to 128 | 16 | pixels |
| `cage_mode` | Enum `AUTO`, `MANUAL` | `AUTO` | |
| `cage_extrusion`, `cage_ray_distance` | Float, distance, at least 0 | 0.0 | for `MANUAL`. Switching `cage_mode` to `MANUAL` while both are 0 fills them from the cage of the last bake, or else with 2% and 4% of the source's world diagonal |
| `output_dir` | String, `DIR_PATH` | `//retopro_maps/` | |
| `normal_format` | Enum `PNG16`, `PNG8`, `EXR32` | `PNG16` | |
| `normal_convention` | Enum `OPENGL`, `DIRECTX` | `OPENGL` | |
| `height_format` | Enum `EXR32`, `PNG16` | `EXR32` | |
| `ao_samples` | Int 1 to 1024 | 32 | |

**`.result`** (A7)

| Property | Type | Default | Meaning |
|---|---|---|---|
| `preview_mode` | Enum `NORMAL`, `DISPLACEMENT`, `PLAIN` | `NORMAL` | never both effects at once |
| `use_color`, `use_ao` | Bool | True | use the map when it exists |
| `displacement_levels` | Int 0 to 6 | 4 | wanted levels; 9.6 limits what is used |

### 5.2 Object data: `obj.retopro` (`core/scene.py`, frozen)

| Property | Type | Written by |
|---|---|---|
| `role` | Enum `NONE`, `LOW`, `PREPARED`, `GUIDES` | the creator |
| `source` | Pointer to Object | the creator |
| `report_json` | String, the generate report plus the key `addon` (9.2) | A4 |
| `is_partial` | Bool | A4 |
| `uv_layer` | String | A5 |
| `uv_origin` | Enum `NONE`, `AUTO`, `USER` | A5 |
| `uv_json` | String, UV validation report plus `seams_key` (9.3) | A5 |
| `bake_json` | String, bake manifest (9.5) | A6 |

### 5.3 Session state: `core/runtime.py` (frozen)

Never saved.

```python
active: ActiveJob | None            # .job (Job), .kind ('generate' or 'bake'), .label (str)
cancel_requested: bool
message: tuple[str, str]            # (level, text); level is 'INFO', 'WARNING' or 'ERROR'; ('', '') when empty
drawing: dict | None                # A3: same content as guides.session_json, strings and numbers only
stale: dict[str, str]               # step id -> notice, for steps whose result no longer matches its inputs (6.8)
stale_scene: int                    # session_uid of the scene that `stale` was computed for; 0: not tied to a scene
def stale_in(scene) -> dict[str, str]   # `stale`, or {} when it belongs to another scene. The panel reads only this
def set_message(level: str, text: str) -> None
def clear_message() -> None
def tag_redraw() -> None            # all 3D viewports
def stop_active() -> None           # kill the running job and remove its directory
def remove_workdir(path: str) -> None   # honours RETOPRO_KEEP_JOBS
def reset() -> None
```

`active` is an `ActiveJob` with one more field, `workdir`, so that a job can be cleaned up without its operator.

**Notices belong to one scene.** `runtime` is session data, but results belong to a scene, and one file can hold several.
`refresh_stale` therefore records the scene, and `stale_in(context.scene)` returns nothing in any other scene, which finds its
own notices at its next navigation. Code that sets `stale` directly (tests) leaves `stale_scene` at 0 and is shown anywhere.

**Handlers** (`core/scene.py`) carry `@bpy.app.handlers.persistent`; without it Blender drops them at the first File > Open
[ARCH]. `load_pre` does nothing to a running job: Blender calls it before it knows whether the file opens, and after
a failed File > Open the scene and its job are still there. `load_post` calls `reset()`, which kills a running job and
removes its directory, and clears the memory of `core/viewport.py` (the shading to restore is also kept in the file, see
there). `undo_post` and `redo_post` call `after_undo` (from a short timer in a window, so that several steps in a
row cost one refresh): notices, the keys read from the source and the viewport shading are session state that Blender's
undo does not restore, so the keys are dropped (`source_api.forget_keys`), the notices are read again (`refresh_stale`) and
`viewport.restore_shading` runs when the restored step is neither UV nor Done. `unregister` removes the handlers and
cancels a running job; before that `job_operator.release` removes the timer and the status-bar text of a job operator
that Blender frees without calling its `cancel`.

Never keep a `bpy` object across events or in a Python global: keep `session_uid` and look it up again [STUDY].

**A pointer property keeps a deleted object alive.** Delete (X) only takes the object out of the scene; the pointer still
returns it, it is still in `bpy.data.objects`, also after saving and reloading, and `hide_set` on it raises [ARCH]. So
"exists" always means "is in the current scene": use `core.scene.alive`, `get_source`, `find_low`, `find_guides`,
`object_by_uid`, and never test a pointer against `None` alone. Tests must delete with `bpy.ops.object.delete()`
(`harness.delete_like_user`), because `bpy.data.objects.remove` clears the pointer and hides this fault.

## 6. Core services (`core/`, S2, frozen)

S2 delivers these complete and tested. `core/__init__.py` is empty.

### 6.1 `scene.py`

```python
def settings(context) -> RETOPRO_PG_scene                  # context.scene.retopro
def alive(context, obj) -> bool                            # not None and in context.scene.objects (compare identity)
def object_by_uid(context, uid: int) -> Object | None      # only objects that are alive
def set_link(context, source, *, low=None, guides=None) -> None   # creator calls it; None leaves a field as it is
def clear_links(context, source) -> None                   # Start Over with delete_results
def find_low(context, source=None) -> Object | None        # of `source`, by default the current one
def find_guides(context, source=None) -> Object | None
def remove_preview_modifier(low) -> None                   # the modifier named in section 4; no error when absent
def link_beside(context, obj, source) -> None              # collection rule of section 4
def set_stage(context, *, source: bool, low: bool, guides: bool, low_style: str = 'WIRE') -> None
def style_low(low, style: str) -> None                     # 'WIRE', 'SOLID', 'PLAIN', 'HIDDEN'
def world_diagonal(obj) -> float                           # of the evaluated bounding box, world units
def symmetry_plane(source) -> tuple[float, float, float, float]
```

- `find_low` and `find_guides` return the linked object when it is alive. When it was deleted they return `None`: a leftover copy
  is never adopted, or Regenerate would overwrite the artist's backup. Only when the link is empty (an appended object,
  for example) do they look for role and source, and accept the match only if there is exactly one. A source that
  `clear_links` has recorded in `cleared` (5.1) gets nothing by role for a field until `set_link` has linked that field again:
linking the guides alone does not make a leftover retopo the current one.
- **The low-res is always a mesh object and the guide object always a Grease Pencil object.** Object > Convert keeps the
  object, its role and the link to it, but every caller reads mesh data or layers from what it gets. So a linked object of
  another type counts as deleted, and the search by role skips such objects. The next Generate, or the next stroke, makes a
  new object and links it; the converted one is left to the user.
- The search by role looks at every object of the scene, about 1 ms per 5000 objects. It runs only while nothing is
  linked, and the panel asks no more blockers than it shows (7.1), but with thousands of objects and no result yet the
  Generate screen can still be above the budget of 7.1.
- `set_link` also drops links whose source is no longer alive, so that a deleted sculpt does not stay in the file for ever.
- `set_stage` shows or hides the three objects with `hide_set` and calls `style_low`. Both skip objects that are missing, not
  alive or not in the current view layer, instead of raising. They ask `core.mesh_bridge.in_view_layer(context, obj)`:
  `view_layer.objects.get(name)` does not know an object that was linked a moment ago, until something such as
  `visible_get()` has brought the view layer up to date [ARCH]. Packages use that function before `hide_set` as well.
- `link_beside` follows the collection rule of section 4, the excluded collection included.

Styles of the low-res:

| Style | `display_type` | `show_in_front` | `show_wire` | Used by |
|---|---|---|---|---|
| `WIRE` | `WIRE` | on | off | Generate (default), Bake |
| `SOLID` | `TEXTURED` | off | on | Generate, and after Start Over |
| `PLAIN` | `TEXTURED` | off | off | UV checker, Done; without it the material would be invisible |
| `HIDDEN` | hidden with `hide_set` | | | Generate |

`WIRE` and `SOLID` also set `show_all_edges`; otherwise Blender leaves out the edges of flat areas.

`symmetry_plane` returns the unit normal along local +X in world space and `d = n . origin`. It raises `ValueError` when
the world X axis is not perpendicular to Y and Z (sheared parents), because mirroring would not be a reflection then, and
for a scale of zero on one axis.

### 6.2 `exchange.py` (numpy only, no `bpy`)

```python
@dataclass
class Stroke:
    id: int; kind: str; closed: bool; mirrored: bool
    strength: float; radius: float; radius_in_edges: bool; size_multiplier: float
    points: np.ndarray            # (n, 3) float32, world space
    normals: np.ndarray           # (n, 3) float32, unit length
    member_ids: tuple[int, ...] = ()   # ids of all drawn strokes joined into this one (8.4); not written to the file

def write_mesh(path: str, co, corners, offsets) -> None
def read_mesh(path: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]   # co (n,3) f32, corners i32, offsets i32
def write_guides(path: str, strokes: list[Stroke]) -> int               # skips SEAM, returns the number written
def read_guides(path: str) -> list[Stroke]
def nominal_edge(area: float, quads: int) -> float
def surface_area(co, tris) -> float
```

Bad files raise `ExchangeError(ValueError)` with a `code` attribute, `'bad_mesh'` or `'bad_guides'`, by the rules of contract
sections 4 and 5.

### 6.3 `job.py` (no `bpy`)

```python
class JobError(Exception): ...           # expected failure; str() is shown to the user

@dataclass
class JobSpec:
    argv: list[str]; report: str; output: str | None; env: dict[str, str]

class Job:
    RUNNING = 'RUNNING'; DONE = 'DONE'; FAILED = 'FAILED'; CANCELLED = 'CANCELLED'
    def __init__(self, spec: JobSpec)                 # starts the process
    state: str; progress: float; message: str; elapsed: float
    warnings: list[dict]; capabilities: list[str]
    started: bool                                     # a `start` event was received
    error: str; error_code: str                       # when FAILED
    report: dict | None; partial: bool                # when DONE; partial means exit 5
    log: str                                          # last 200 lines, stderr included
    def poll(self) -> bool                            # main thread; True when something visible changed
    def cancel(self, grace: float = 0.5) -> None
    def wait(self, timeout: float | None = None) -> str   # blocking; returns state
```

Two reader threads, one per pipe, only fill queues. Success is judged as in contract section 6.2. `progress` never goes
down. On POSIX the child gets its own session; on Windows `CREATE_NO_WINDOW`.

A process that cannot be launched does not raise: the job is `FAILED` at once. That case, and a child that ends before its
`start` event, get `error_code = 'not_started'`.

`error_code` of a failed job is the `code` of the child's `error` event when there was one (contract 7.4; `internal` when
the event has none). Otherwise it is one of the job's own codes, judged in this order:

| Code | When |
|---|---|
| `not_started` | the process could not be launched, or ended before its `start` event |
| `protocol_mismatch` | `start` announced a `protocol` other than 1; the job is cancelled |
| `crashed` | ended by a signal, without an `error` event |
| `exit_code` | an exit code other than 0 or 5, without an `error` event |
| `no_done` | exit 0 or 5 without a `done` event |
| `no_report` | `report.json` is missing or does not parse |
| `no_output` | the output file is missing |

`Job.spec` is the `JobSpec` it was started with.

### 6.4 `mesh_bridge.py`

```python
def world_triangles(context, obj) -> tuple[np.ndarray, np.ndarray]       # co (n,3) f32 world, tris (m,3) i32
def flatten(context, obj, name: str) -> Mesh                             # new evaluated mesh, local space, all layers
def rigid_matrix(obj) -> Matrix                                          # location and rotation of matrix_world, no scale
def build_mesh(name: str, co_world, corners, offsets, matrix) -> Mesh    # world arrays into the space of `matrix`
def mesh_hash(obj) -> str                                                # base mesh, all layers; for "source untouched" tests
def fingerprint(context, obj, *, evaluated: bool = True, uv_layer: str = '') -> str
def evaluated_shape(context, obj) -> tuple[str, int]                     # that fingerprint and the triangle count, one read
def shading_key(me, modifiers=()) -> str                                 # sharp faces, sharp edges, custom normals, and the
                                                                         # modifier stack without our preview modifier (9.5)
def color_key(obj) -> str                                                # colour attributes, and the look (viewport colour,
                                                                         # nodes, images) of the materials that faces use (9.5)
def work_key(obj) -> str                                                 # all of a low-res that is the artist's work: mesh,
                                                                         # UVs, weights, attributes, materials; not selection
def set_colorspace(image, name) -> None                                  # 'Non-Color' via `is_data`; a name only if the
                                                                         # OpenColorIO configuration has it
def carry_object_values(target, obj) -> None                             # colour, pass index and custom properties
def in_view_layer(context, obj) -> bool                                  # see 6.1; accepts None and removed objects
```

- `world_triangles` and `flatten` read the **evaluated** object with viewport modifiers. A Multires modifier is raised to
  `total_levels` for the read and restored in `finally`. Triangles are reversed when the determinant is negative. They
  need Object mode and raise `JobError` for no faces or a zero scale axis.
- **The result object gets the source's location and rotation but scale 1**; its mesh holds scaled coordinates. So world
  units equal local units on the low-res, the cage distance is right even for a non-uniformly scaled source, and the
  study's units trap cannot occur. This replaces the prototype's copy of `matrix_world`.
- `fingerprint` is a hash of vertex positions and face corners in local space, of the evaluated object or of its base mesh,
  plus the named UV layer. It answers "is this still the same shape". It costs up to a few tenths of a second on large
  sculpts, so **only operators, `enter` hooks and `stale` functions may call it, never `draw` or `blocker`**. The evaluated
  object is read as `world_triangles` reads it: a Multires sculpt at `total_levels`, whatever the viewport shows. So an
  edit on a level that the viewport does not show is a change, changing only the viewport level is none, and the triangle
  count of the Source screen (`evaluated_shape`, the same read) is the count that Check Mesh reports. On a sculpt whose
  viewport level is lowered the read costs what the export costs.
- Use `foreach_get` and `foreach_set` with float32 and the loop-start-only polygon setup of the prototype. Avoid
  `from_pydata` [STUDY].

### 6.5 `job_operator.py`

Shared by `retopro.generate` (A4) and `retopro.bake` (A6).

```python
class JobOperator:                         # mixin: class X(JobOperator, bpy.types.Operator)
    job_kind = ''                          # 'generate' or 'bake'
    job_label = ''                         # "Generating retopology"
    confirmed: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})  # set by retopro.confirm_job
    @classmethod
    def job_blocker(cls, context) -> str                      # '' when it may run, else the reason
    def job_confirm(self, context) -> str                     # '' or a warning to agree to first; default ''
    def job_start(self, context, workdir: str) -> JobSpec     # write files, return the command
    def job_finish(self, context, job, workdir: str) -> str   # import; returns the text for the user
    def job_failed(self, context, job) -> str                 # '' or a text that replaces job.error; default ''
```

The mixin supplies `poll` (blocked while another job runs or outside Object mode), `execute` (blocking; used by scripts,
tests and background mode; never asks), `invoke` and `modal` (0.1 s timer; Esc or `retopro.cancel_job` cancels; every other event
passes through), `cancel`, the job directory and its removal, `runtime.active`, and messages. Use `bl_options = {'UNDO'}` without
`REGISTER`, so that the redo panel cannot start a blocking rerun.

- **Asking first.** When `job_confirm` returns text and `confirmed` is off, `invoke` opens `retopro.confirm_job(operator,
  message)` and returns `CANCELLED`. That operator shows the dialog, and its `execute` calls the job operator with
  `'INVOKE_DEFAULT', confirmed=True`. Do not open the dialog from the job operator itself: Blender's dialogs call `execute`,
  which here is the blocking path. [ASSUMED: dialogs cannot be shown headless; tests check the call and its arguments.]
- **Objects.** `job_start` stores the `session_uid` of the objects it needs on `self`, and the mixin stores that of the
  scene. `job_finish` looks them up with `object_by_uid(context, uid)` and raises `JobError` ("... was deleted while the job
  was running") when one is gone.
- **Waiting for the user.** The user may enter Edit Mode or switch the scene while a job runs. Assigning `Object.data` in
  Edit Mode is silently ignored [ARCH], so when the process is done but `context.mode` is not `OBJECT` or the window shows
  another scene, `modal` does not finish. It keeps the job, shows progress 1.0 and "Leave Edit Mode to receive the result" or
  "Go back to scene X to receive the result", and tries again on every tick. Esc still cancels.
- **Errors.** Every path (`execute`, `invoke`, `modal`, `cancel`) runs its body in `try`/`except Exception` and ends in one
  `_cleanup()` that can run twice: kill the child, remove the timer, reset `runtime.active`, clear the status text (in the current workspace and, through
  `temp_override`, in the one where the job was started: Blender keeps the text per workspace, and the user may have
  switched), delete
  the job directory. `JobError`, `ExchangeError`, `OSError` and `ValueError` show their own text through
  `self.report({'ERROR'}, ...)` and `runtime.message`. Anything else (Blender raises `RuntimeError`, `TypeError`, `KeyError`)
  prints its traceback to the console and shows "Internal error: ...". `job_failed` is guarded in the same way. Otherwise one
  exception would leave `runtime.active` set and block every later job.
- After a successful `job_finish` the mixin calls `core.steps.refresh_stale(context)`.
- **A partial result** (exit 5) is imported like any other. The mixin then sets `runtime.message` to level `ERROR`, which the
  panel draws red as the contract asks, but reports it to Blender only as `WARNING`: an `ERROR` report raises in scripts,
  and the result was imported.

`retopro.cancel_job` and `retopro.confirm_job` live here as well.

### 6.6 `worker_util.py` (child Blender)

```python
def run(main, kind: str) -> None           # parses job.json, calls main(job, out), maps results to exit codes
class Out:
    def progress(self, value: float, message: str) -> None
    def warn(self, code: str, message: str) -> None
    def finish(self, fields: dict, status: str = 'ok') -> None      # writes the report, emits done
class WorkerFail(Exception): code: str; exit: int; message: str
```

`run` emits `start` first, then parses the job (a bad job file is `usage`, exit 2), then empties the scene with
`bpy.ops.wm.read_factory_settings(use_empty=True)`, for the reason given in contract section 13.1. An `ExchangeError` becomes
its own code with exit 3. A worker ends with `os._exit` after flushing its output, so that a crash or a delay in Blender's
own shutdown cannot turn a finished job into a failed one.

A worker file starts like this. It bypasses the addon's `__init__` [ARCH], so no operators are registered in the child:

```python
import os, sys
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import _bootstrap                          # puts a stub package named "retopro" into sys.modules
from retopro.core import exchange, worker_util
```

### 6.7 `engine_client.py`

```python
def platform_dir() -> str                                  # 'macos', 'windows-x64', 'linux-x64'
def engine_file(core='organic') -> str                     # 'retopro-engine' or 'retopro-engine-hard', '.exe' on Windows
def engine_command(core='organic') -> list[str]            # honours the override of this core; repairs the executable bit
def probe_engine(force: bool = False, core: str | None = None) -> tuple[str, str]
                                                           # runs --version once, caches (code, text); force repeats it
def engine_status(core='organic') -> tuple[str, str]       # the cached value; never starts a process or touches the disk
def engine_available(core='organic') -> bool               # engine_status(core)[0] == 'OK'
def engine_info(core='organic') -> dict                    # the parsed --version line from the cache, {} unless OK
def engine_argv(inp, out, report, guides, params: dict, core='organic') -> list[str]
def worker_argv(worker: str, job_path: str) -> list[str]   # worker is a file name in workers/
def child_env(workdir: str) -> dict[str, str]              # contract section 12, profile folders included
```

**Two engines.** `core` is `'organic'` or `'hard'` (`constants.CORES`; anything else raises `ValueError`), and every
function means the organic engine when none is given, as before there were two. Each engine has its own file (3.5), its
own override (`OVERRIDES`: `RETOPRO_ENGINE_CMD` for the organic one, `RETOPRO_ENGINE_HARD_CMD` for the hard-surface one,
each a JSON list that replaces the executable) and its own cached status and `--version` line. `probe_engine()` without
`core` asks both and returns the organic engine's status; with `core` it asks only that one. The command lines of the two
are the same (contract section 1): `engine_argv` differs only in the program. **No function ever falls back from one
engine to the other.** Which one runs is decided by `generate.api.core_of` (9.2) alone.

`child_env` also points `TMPDIR`, `TMP` and `TEMP` into `<job>/profile/tmp`: a killed child Blender cannot remove its session
folder, so that folder has to be inside the job directory too.

- **The extension installer drops the executable bit** [STUDY]. `engine_command` runs `chmod 755` when `os.access(..., X_OK)`
  fails. If the folder is read-only it copies the binary to `bpy.utils.extension_path_user(<addon package>, path='bin')`
  and uses that.
- **Status codes:** `UNKNOWN` (not probed yet), `OK`, `MISSING` (no binary for this platform), `BLOCKED` (the file exists,
  but `--version` cannot be launched, fails, is killed or takes longer than 10 s; an unsigned binary stopped by Gatekeeper
  looks like this), `MISMATCH` (`protocol` is not 1) and `WRONG_CORE` (see below). `probe_engine` is called by the `enter`
  hook of GENERATE (both engines), by `retopro.engine_check` (both) and by A4's `job_start` (the chosen one); `draw` uses
  only the cached functions. `force=True` is needed after the user has allowed the binary in the system settings.
- **`WRONG_CORE`: a program that names another core than its place promises is never run.** The `--version` line has
  `"core"` (contract 6.1). When it is there and is not the core that was asked for, the status is `WRONG_CORE` and the text
  names the core that was found: the organic engine under the name `retopro-engine-hard`, or a `custom` build of
  `tools/build-engine.sh --core-root`, would otherwise give the user a result of another engine than the screen says.
  This holds for an override too. A line without `core` (the first engine, the tests' plain stand-in) is accepted: the
  contract says that the file name is then all there is to go by.
- `params` uses option names with underscores (`target_quads`, `symmetry_plane`, ...). Booleans become 0 or 1, and `None`
  leaves the option out. Real numbers are written with Python's `repr`, which keeps every digit and uses an exponent for
  small values (`1e-05`); the engine accepts that (contract 6.1).
- `core` is a sub-package, so the addon package name is `__package__.rpartition('.')[0]`.

### 6.8 `steps.py`

```python
@dataclass(frozen=True)
class StepDef:
    id: str; label: str; title: str; hint: str; icon: str
    draw: Callable[[UILayout, Context], None]
    blocker: Callable[[Context], str]          # completion predicate: '' = complete, else why Next is locked
    enter: Callable[[Context], None]
    leave: Callable[[Context], None]
    stale: Callable[[Context], str]            # '' or a notice: the result of this step no longer matches its inputs

def steps() -> tuple[StepDef, ...]             # the six steps, in order
def index(step_id: str) -> int
def reachable(context, step_id: str) -> bool
def complete(context, step_id: str) -> bool
def invalidate_after(context, step_id: str) -> None   # furthest = min(furthest, index(step_id))
def refresh_stale(context) -> None                    # runtime.stale = the non-empty notices of all steps up to furthest
```

- `reachable`: `i <= furthest` and the blockers of all earlier steps are empty. So the furthest step that was reached can be
  clicked although it is not complete yet; PLAN's "completed steps are clickable" is the rest of this rule.
- `complete`: `i < furthest` and its own blocker is empty. The last step is therefore never complete.
- `invalidate_after` is called by A2 when a new source is picked (`SOURCE`), by A4 after every new result (`GENERATE`), and
  by A5 after new UVs (`UV`).
- **Out-of-date results.** The artist can go back, change guides or seams, and click Next without running anything again.
  PLAN wants Next to stay unlocked, so the wizard says it instead: `refresh_stale` runs after every navigation (A1), after
  every finished job (the mixin) and after an unwrap (A5). It may be slow, so it never runs in `draw`. Notices are not saved;
  after loading a file they come back at the next navigation. They belong to the scene they were computed in (5.3), and
  `invalidate_after` also drops the notices of the later steps of that scene. The functions are called in step order; A4's refreshes the
  source key, so A6's need not. A `stale` function returns `''` when its step has no result yet, and one that raises counts
  as `''`.

The notices. Each step returns at most one notice, the first of its rows that applies, in this order:

| Step | Owner | Notice | When |
|---|---|---|---|
| GENERATE | A4 | "Guides changed since this result. Regenerate to use them" | the Flow, Loop and Density strokes, Mirror X or the Ring Close Gap differ (`guides_key`). Not for a result of QuadriFlow (9.2) |
| GENERATE | A4 | "The source or its fixed copy changed since this result" | `input_key` differs |
| GENERATE | A4 | "Surface Type changed since this result. Regenerate to use it" | `surface_changed` (9.2). The switch itself also shows or removes this one |
| GENERATE | A4 | "The source or the retopo was moved, turned or scaled on its own since this result. Put it back, or Regenerate"; once maps are baked it ends with "Put it back" | `core.scene.has_moved` (9.2) |
| UV | A5 | "Seams changed since the unwrap. Unwrap again to use them" | the Seam, Loop and Flow strokes differ (`seams_key`), and the map to bake is the one that Auto Unwrap made (`uv_origin` `AUTO`) |
| BAKE | A6 | "The retopo, its UVs or the source changed since this bake. Bake again" | `low_key` or `source_key` differs, or another UV map would be baked now (9.5) |
| BAKE | A6 | "The shading of the retopo (smooth, flat or sharp edges) changed since this bake. Bake again" | `shading_key` differs and there is a Normal map |
| BAKE | A6 | "The colours of the source changed since this bake. Bake again" | `color_key` differs and there is a Colour map |
| SOURCE, GUIDES, DONE | A2, A3, A7 | always `''` | |

BAKE has no notice for a moved retopo: finished maps live in the UV map and stay right when it is put aside (9.5). The
next bake is another matter, so Bake asks before it starts (`job_confirm`, 9.5); GENERATE goes on saying it.

### 6.9 `raster.py` (numpy only)

Ported from `prototypes/bake-api/bakelib.py`: `rasterize(uv, width, height)`, `dilate(image, mask, pixels)`,
`lerp(attr, tri, bary)`, `normalize(v)`, plus

```python
def coverage_count(uv_tris: np.ndarray, resolution: int) -> np.ndarray   # (res, res) int32, strict interior only
```

A5 uses it to find overlaps, A6 to compute heights.

### 6.10 `viewport.py`

```python
def set_shading(context, **values) -> None     # remembers the old values once, then sets them on all 3D viewports;
                                               # they are also stored in each Screen (`retopro_shading`), so that a
                                               # file saved in UV or Done gives them back after it is opened again
def restore_shading(context) -> None
def forget() -> None                           # drop what was remembered, without restoring; `load_post` calls it
```

Used by the UV checker and the result preview. Both must restore in `leave`.

### 6.11 `prefs.py`

`AddonPreferences` with no settings: the platform with a Check button (`retopro.engine_check`, which lives here), one line
for each of the two engines with its version or its problem from the cache ("Engine, Organic: ...", "Engine, Hard Surface:
...", in alert colour unless `OK`), and two buttons that open `THIRD_PARTY_NOTICES.txt` and `USER_GUIDE.txt` **in the
addon folder** through `wm.path_open`. The COLAMD licence requires that end users can reach the notices. A8's build tool puts
both files there (the guide from `docs/USER_GUIDE.md`; the name ends in `.txt` because every system can open that). A button
whose file is missing is disabled and says "Not in this build"; the check runs once, in `register`.

### 6.12 `ui.py` and helpers in `constants.py`

```python
def draw_text(layout, context, text: str, icon: str = 'NONE', alert: bool = False) -> None    # core/ui.py
def safe_file_name(name: str) -> str           # core/constants.py: the file name rule of section 4
def addon_version() -> str                     # core/constants.py: from the manifest
```

`draw_text` wraps a long text to the width of the region; every screen uses it for sentences. Tests therefore look for a
text in `harness.screen_text(self.draw_wizard())`, which joins the lines again, not in single labels. `ui_scale` is 0 in
background mode, which `draw_text` copes with.

## 7. Wizard

### 7.1 Panel (A1)

One panel, `RETOPRO_PT_wizard`, 3D Viewport sidebar, category RetoPro. From top to bottom:

1. Step indicator: six small buttons (`retopro.step_goto`). Current one pressed, complete ones with `CHECKMARK`, those in
   `runtime.stale_in(scene)` with the warning icon instead (Blender's warning triangle, whose identifier is `ERROR`),
   unreachable ones disabled. The button of the current step is never disabled, also when an earlier step has become
   incomplete and the current one is therefore not reachable by the rule of 6.8.
2. Title and hint of the current step, and its notice from `runtime.stale`. A1 draws the notice; steps do not.
3. `runtime.message`, red for errors, with a dismiss button.
4. The step's own content: `step.draw(box, context)`. Disabled while a job runs. **A step's `draw` must not call
   `layout.panel()` or `panel_prop()`**: Blender allows them only at the full width of the region, and the steps are drawn
   in a box. The test layout rejects them. A closed sub-section is a Bool property with an arrow icon, as
   `generate.show_advanced`.
5. While a job runs: progress bar with the job's message, elapsed seconds, Cancel. A1 draws this for every job; steps do not.
6. Back and Next. When Next is locked, the blocker text appears above it.

Navigation: clear `runtime.message`, `leave(current)`, set `step`, raise `furthest`, `enter(new)`, `refresh_stale`. No
navigation while a job runs. Next needs only an empty blocker of the current step. Back needs nothing but a step before the
current one. `step_goto` to the current step does nothing and returns `CANCELLED`; to a step that is not reachable it
reports the reason (the same text as the button's tooltip: "Complete step 3 first: ...", or "Use Next to get there") and
returns `CANCELLED`.

**A hook that fails never traps the user**: the navigation still happens. The failure is reported in `runtime.message` with
level `ERROR` and as a `WARNING` report of the operator (an `ERROR` report would raise in scripts), as "Leaving <step>
failed: ..." or "Opening <step> failed: ..."; when both hooks fail, both sentences are in the one message. Expected failures
(`JobError`, `OSError`, `ValueError` with a text) show only their text, as in 6.5. Anything else prints its traceback and is
shown as "Leaving <step> failed. Internal error: <type>: <text>". A message that `enter` itself sets (a missing map file, for example) stays when nothing
failed.

**An earlier step that has become incomplete** (the user deleted the result, for example): the panel names the first such
step with its blocker text, "Step 3 (Generate) is no longer complete: ...", and offers one button to go there. When
`furthest` lies before that step, because a new result has reset it, the button leads to the furthest step instead, which
is the one that can be reached.

**The panel asks a blocker only when it shows its answer, and at most once per redraw** (`wizard/status.py`, which applies
the rules of `steps.reachable` and `steps.complete` to all steps at once). Blockers of steps behind `furthest` are not
needed for the indicator. This matters while no retopo is linked: each of the later blockers then searches the whole scene
(6.1). A blocker that raises counts as incomplete, with "Internal error: this step could not be checked" as its text; a
`draw` that raises is replaced by a line of text. In both cases the panel still draws Back, Next and Cancel and then
raises the exception again, so that Blender prints it and tests fail loudly.

`draw` and `blocker` run on every redraw: no mesh loops, no file access (not even "does it exist"), no process start, no
fingerprints, no writes to Blender data, under 2 ms. Use values that operators, `enter` or `stale` cached. Package caches hold
plain numbers and strings, never `bpy` objects.

### 7.2 Step contents

| Step | Owner | `blocker` text, or empty | `enter` | `leave` |
|---|---|---|---|---|
| SOURCE | A2 | "Pick a high-res mesh", "The source was deleted. Pick a high-res mesh", "The mesh has no faces" | show source, hide low and guides; refresh the source key | nothing |
| GUIDES | A3 | always empty (the step can be skipped) | show source and guides, hide low | finish drawing, stamp strokes |
| GENERATE | A4 | "Generate a retopology first" | show source, low, guides; style from `generate.display`; probe the engine; cache area and loop radii (9.2) | nothing |
| UV | A5 | "The retopo mesh needs UVs" while `uv_layer()` is empty | low only, `PLAIN` | checker off, restore shading |
| BAKE | A6 | "Bake at least one map" while `last_bake()` is `None` | source and low, `WIRE`; report missing map files | nothing |
| DONE | A7 | empty | low only, `PLAIN`, build the preview; report missing map files | remove our preview modifier, restore shading |

What each screen shows is fixed by PLAN section 3. Details:

- **SOURCE**: object field, Use Selected, triangle count, Check Mesh, health lines with counts, Fix with its method, voxel
  resolution and Remove Small Pieces, Discard Fix, preset. Health warnings do not block Next. When the fixed copy is out
  of date: "The fixed copy is out of date. Fix again or discard it". After Fix the screen says what it did: pieces left
  out, openings closed by the voxel method, surface lost, and what is still wrong.
- **GUIDES**: four marker buttons, Draw / Finish (Finish while `guides_api.is_drawing`), Erase, Mirror X, settings of the active
  marker only (for Loop and Seam also the slider Ring Close Gap, `ring_gap`), visibility toggles, Clear (this type, all),
  the tips "Few strokes work best: rings at eyes and mouth, one line down each limb" and, for Loop and Seam, "Rings around
  limbs: draw the front half, turn the view, draw the back half. The halves join by themselves". Warning when a closed
  loop crosses the mirror plane off-centre. Also: "The eraser also cuts strokes that are hidden behind the mesh" (Blender's
  occlusion option has no effect in 5.3.1), "Coarser quads are experimental" while `density` is above 1, and, after Finish
  was undone, "Drawing was interrupted. Continue, or finish to get your settings back" with Draw labelled "Continue".
- **GENERATE**: first the **Surface Type** switch (`generate.surface_type`, drawn expanded: Organic, Hard Surface), which
  chooses the RetoPro engine (9.2); it is not drawn while `generate.engine` is `QUADRIFLOW`. Then the settings of PLAN
  section 3; Advanced (closed, the toggle `generate.show_advanced`): engine, anisotropy.
  Before a run: the warning about loops that are too small (9.2), the state of the fixed copy, the status of the engine
  of the chosen Surface Type when it is not `OK`, "QuadriFlow ignores your guide strokes" when that engine is chosen and
  there are strokes, the off-centre loop
  warning of 8.4, and "Mirror X is on for the guides, but the mesh will not be symmetric. ..." when `guides.mirror_x` is on
  and `symmetry_x` is off (section 11). After a run: quads, percentage of quads, poles, "Made by the Organic engine" or
  "Made by the Hard Surface engine" (not for a result of QuadriFlow), and strokes that were not followed
  grouped by type with the reason. Red box when partial. Yellow box for `low_coverage` and `new_openings`, for example "2
  areas of the source are missing (largest 1.8%)" or "1 area of the source is missing (largest 1.8%)".
- **UV**: Auto Unwrap or Use My UVs, the three switches, Checker, islands, stretch, problems.
- **BAKE**: maps, resolution, margin, cage, folder, formats. Colour is disabled with a reason when the source has neither
  material nor colour attribute. The name of the UV map that will be used. After a bake: the finished maps, and the failed
  ones with their message. "Cage distance is 0: outer detail will be missed" for a manual extrusion of 0.
- **DONE**: preview mode, map list, Open Folder, Start Over. Start Over opens a confirmation with the checkbox "Delete retopo
  and guides" (off). Open Folder opens the folder of the finished maps in the system's file browser, in background mode
  too; when maps of several bakes lie in different folders it prefers the one that is `bake.output_dir` now.

### 7.3 Operators

| Owner | Operators |
|---|---|
| core | `cancel_job`, `confirm_job(operator, message)`, `engine_check` |
| A1 | `step_goto(step)`, `step_next`, `step_back`, `dismiss_message` |
| A2 | `source_use_selected`, `source_check`, `source_fix`, `source_discard_fix` |
| A3 | `guides_draw(kind)`, `guides_finish`, `guides_erase`, `guides_clear(kind)` with kind or `ALL` |
| A4 | `generate` |
| A5 | `uv_unwrap`, `uv_use_existing` |
| A6 | `bake` |
| A7 | `result_preview(mode)`, `open_output_folder`, `start_over(delete_results=False)` |

All under `retopro.`. All work through `bpy.ops` with `EXEC_DEFAULT` in background mode; the ones that need a viewport
(`guides_draw`, `guides_erase`) work under `temp_override` with a 3D viewport. That includes `open_output_folder`, which
really opens a window of the system; tests replace `bpy.ops.wm.path_open` or do not call it (12.5).

An operator that cannot run (no source, the source deleted, an empty mesh, Edit Mode, a running job, nothing to discard,
no map chosen) refuses through `poll` with a reason, or reports one sentence and returns `CANCELLED`. It never shows a
traceback and changes nothing. The exact texts are the package's own unless a section here gives them.

## 8. Guides

### 8.1 Object

- One Grease Pencil object per source, parented to it with an identity local transform, so strokes follow the source.
- Four layers and four materials. **The material decides a stroke's type**, because it is what the artist sees. Switching the
  marker sets both layer and material.
- Each layer has one key at frame -100000, and auto-key is off while drawing, so guides exist at every frame.
- Mirror display: a Grease Pencil Mirror modifier with the source as mirror object, visible only when `mirror_x` is on.
  Extraction always reads the original strokes. The built-in `use_symmetry_x` does nothing [STUDY].
- `hide_render = True`.

### 8.2 Per-stroke values

Named attributes in the `CURVE` domain of each drawing. [ARCH: custom attributes survive further drawing; new strokes
read 0; the eraser copies the values to both halves of a cut stroke; `foreach_get` and `foreach_set` work.]

| Attribute | Type | Meaning |
|---|---|---|
| `retopro_id` | INT | 0 = not stamped yet; unique per guide object, counter in `ob["retopro_next_id"]` |
| `retopro_strength` | FLOAT | 0 to 1 |
| `retopro_influence` | FLOAT | radius in quads |
| `retopro_density` | FLOAT | size multiplier |

The density radius is not stored: it is the stroke's mean point `radius` times the object's scale, so the painted width is
exactly the affected area, also after editing.

Pen pressure is ignored (`use_pressure_size` and `use_pressure_strength` off). A light hand would silently weaken guides.

### 8.3 Stamping

Blender does not tell an addon when a stroke was drawn with the stock tool. So new strokes stay at id 0 and are stamped
with the settings that were in force while they were drawn:

- `stamp(ob, strength, influence, density)` gives every unstamped stroke an id and these values. A repeated id (cut or
  copied stroke) keeps its values and gets a new id. Density and Seam strokes get strength 1 whatever the setting is: the
  Strength slider is shown for Flow and Loop only, and the engine multiplies a Density stroke's effect by its strength.
- It runs in the update callbacks of `strength`, `influence` and `density`, using the `shadow_*` values, which are updated
  afterwards; and when the marker changes, drawing finishes, or `extract` is called.

### 8.4 API (`guides/api.py`)

```python
def ensure(context) -> Object                                   # guide object of the current source; creates and links it
def has_strokes(context, kinds=KINDS) -> bool                   # cheap
def counts(context) -> dict[str, int]                           # per kind; cheap
def stroke_ids(context) -> set[int]                             # cheap
def is_drawing(context) -> bool                                 # cheap; see 8.5
def add_stroke(context, kind: str, points_world, *, closed=False, strength=1.0, influence=5.0,
               density=0.5, radius_world=0.0) -> int            # for tests and scripts; returns the id.
                                                                # radius_world 0: the width the marker would draw
def extract(context, *, kinds=KINDS, spacing: float, mirror: bool | None = None) -> list[Stroke]
def fingerprint(context, kinds) -> str                          # points, kind, per-stroke values, mirror_x; not in draw
def loop_radii(context) -> dict[int, float]                     # world length / 2 pi per closed LOOP stroke; not in draw
def off_centre_loops(context) -> int                            # count for the warning of step 7; cached, see below
def dropped(context, kinds=KINDS) -> dict[int, tuple[str, str]] # id -> (kind, reason) of strokes the last extract lost:
                                                                # 'off_surface' (most of it beside the surface, as after
                                                                # sculpting) or 'too_few_quads' (shorter than a quad).
                                                                # Generate stores them as `addon.dropped` (9.2), because
                                                                # such a stroke never reaches the engine and its report
def show_adherence(context, status: dict[int, str]) -> None     # tints partly and not_followed; {} clears
def finish_drawing(context) -> None                             # safe to call at any time, also after a reload
```

- `add_stroke` with `radius_world` 0 uses the width of the marker: `density_radius` times the diagonal for DENSITY (never 0,
  which the contract rejects), the line width of 8.5 for the others.
- `loop_radii` measures the loops as Generate will send them: after joining, so two halves of a ring are one entry under
  the smallest id, and without the mirrored copies. `{}` when the source cannot be read.
- `off_centre_loops` is 0 while neither `mirror_x` nor `symmetry_x` is on. The count is renewed by `extract` with mirroring,
  by `finish_drawing`, and a moment after `ring_gap` was changed.
- `extract`, `fingerprint` and `loop_radii` return `[]`, `''` and `{}` without a living source or guide object; `fingerprint`
  is also `''` when there are no strokes of the given kinds.
- Further public helpers that the screen and the operators use: `start_drawing`, `ready_to_draw`, `is_erasing`,
  `change_marker`, `stamp_new_strokes`, `show_kinds`, `update_off_centre`, `clear(context, kind)`.

`extract` returns `core.exchange.Stroke` objects in world space:

1. Stamp. Convert points with the guide object's and the layer's matrix. A FLOW, LOOP or SEAM stroke shorter than 2
   `spacing` is dropped as an accident; a single click with the Density marker is kept as a very short stroke.
2. Snap to the **original** source surface (evaluated, BVH). Drop points farther than `max(spacing, 2% of diagonal)`; this
   cuts strokes that ran off the silhouette into runs that share an id.
3. **Join LOOP and SEAM strokes of the same kind.** The far side of a limb is hidden, so a ring around it is always drawn as
   two or more strokes. Resample to `spacing`. Then repeatedly take the pair of free ends with the smallest gap that passes
   one of these tests, trying both directions of both strokes, and join it. `L` is the length of the shorter stroke, `D` the
   diagonal, `ring_gap` the setting of 5.1 (default 0.25), directions are taken over 4 samples:
   - *touching*: gap at most 3 `spacing`, and the direction changes by at most 100 degrees. Ends that have passed each
     other slightly are both trimmed, so that the joined line does not run backwards;
   - *gap*: gap at most `min(0.25 L, 0.1 D, ring_gap * D)`, and both end directions within 45 degrees of the gap's direction.
     Fill it with a straight segment, which step 5 snaps to the surface;
   - *ring*: both end pairs of the two strokes face each other across gaps of at most `min(0.6 L, ring_gap * D)`, all
     directions within 45 degrees of the gap. Two matching gaps are stronger evidence than one, and Blender's brush ends well
     before the silhouette, so more is allowed than for *gap*;
   - *overlap*: each end lies within `max(3 spacing, 1.5% of D)` of the other stroke's interior, the overlap is at most `0.5
     L`, and the directions there agree within 45 degrees. Cut both back to the middle of the overlap.

   Apply the same tests to the two ends of a joined stroke, so that the ring closes: across a gap of at most `min(0.6 M,
   ring_gap * D)`, where `M` is its length divided by the number of its pieces. A stroke drawn in one go closes across at most
   `min(0.1 of its length, 0.1 D)`, whatever `ring_gap` is, because it may also be meant as a C; the touching and overlap
   tests apply to its two ends as well, with an overlap of at most a quarter of its length. With `ring_gap` 0 two different strokes are never joined, also not
   when they touch or overlap; pieces of one stroke (step 2, and its mirrored copy in step 7) still are. `ring_gap` is part of
   `fingerprint` when there are LOOP or SEAM strokes of the given kinds. [ARCH: a numpy prototype joined two
   halves with 36 degree gaps, two noisy halves in opposite directions, two overlapping halves and three thirds into one
   closed ring each, and left brows, nested arcs, neighbouring eye lines and neighbouring wrists apart. Two lip lines that
   meet at a sharper corner stay two strokes, which is fine.] A joined stroke has the values of its longest member, the
   smallest id as `id`, and all ids in `member_ids`. For every other stroke `member_ids` is `(id,)`.
4. Closed when cyclic, when step 3 closed it, or when the ends of a LOOP, FLOW or SEAM stroke are within 1.5 `spacing` and
   the stroke is longer than 6 `spacing`. Resample evenly. At least 24 points for a closed stroke.
5. Light smoothing (two binomial passes), snap again, normals from the hit faces. This is for looks and seams only: the engine
   filters every stroke itself.
6. FLOW and LOOP: `radius = influence`, `radius_in_edges = True`, `size_multiplier = 1`. DENSITY: world radius,
   `radius_in_edges = False`. SEAM: radius 0.
7. **Mirror** when `mirror` is true; `None` means `guides.mirror_x or generate.symmetry_x`. Every stroke is split at the
   plane into runs, and each run is mirrored and snapped to the surface. A mirrored run is a new Stroke with the same ids and
   `mirrored = True`, closed only if the original was closed and does not cross. It is **left out** when
   - at least 70% of it lies within 4 `spacing` of an original run of the same kind: the artist drew both sides, or a ring centred
     on the plane, and two almost equal loops would fight each other. For a DENSITY stroke it is all of the run: paint
     that overlaps is no conflict (10.4), and what is left out would not be painted on the kept side. A copy that lands on the positive side, which is the
     side the engine keeps (contract 11), is compared only with what was drawn on that side: the stroke on the negative
     side that it comes from is cut away, so it must not suppress its own copy, however close to the plane it runs. The
     test uses a k-d tree over the drawn points (`curves.Near`), not all pairs of points;
   - the whole stroke lies within 2.5 `spacing` of the plane (a centre line) and is a FLOW, LOOP or SEAM stroke. The engine
     keeps such a FLOW or LOOP stroke whole but cuts a DENSITY stroke like any other (contract 11 step 2), so a DENSITY
     stroke always gets its copy;
   - it comes from a closed LOOP that crosses the plane. When its copy would not have been a duplicate the loop is off-centre,
     which the GUIDES and GENERATE screens show as "A loop crosses the mirror plane off-centre".

   The original strokes are returned unsplit. So with symmetry on, a stroke with 80% of its length on the negative side still
   arrives complete on the positive side: 20% from itself and 80% from its copy [ARCH: numpy prototype]. Finally join each
   LOOP or SEAM stroke with its own mirrored copy by the rules of step 3, so that half a mouth ring drawn up to the plane
   becomes a closed ring.

Hidden types are extracted as well: visibility is a viewing aid.

### 8.5 Drawing mode

Start from `prototypes/strokes-api/retopro_guides.py`. Required settings and traps:

- Placement `SURFACE`, offset 0.001 of the diagonal, `use_gpencil_project_only_selected` on, source **and** guide object
  selected, guide object active. Without this, strokes land on occluders or miss the surface [STUDY].
- Brush: copy the stock Marker Bold brush; a blank brush draws invisible strokes. `stroke_type='STROKE'`, `hardness=1`,
  simplify and postprocess off, `active_smooth_factor=0.35`, `use_locked_size='SCENE'`.
- `unprojected_size` is a **diameter in the guide object's local units** [ARCH]. Flow, Loop and Seam: 0.012 of the local
  diagonal. Density: `2 * density_radius * local diagonal`.
- `use_gpencil_automerge_strokes` off: Blender would join strokes by screen distance while drawing. Joining is done in `extract`.
- The brush must be marked as an asset to be activated. Remove the marker brush when guides are cleared entirely.
- **Session record.** `guides_draw` writes one dict of strings and numbers: every changed tool setting, the previous brush
  (`gpencil_paint.brush_asset_reference` as three strings), tool id, mode, the names of the active and the selected
  objects, and the name of the guide object that is drawn on (used only while that object still has the role `GUIDES`;
  without it Finish lost the guide object when the source was deleted or changed while drawing). It goes into
  `runtime.drawing` **and** into `guides.session_json`. Both are needed: the runtime copy is lost when
  the file is saved and reopened while drawing, and the scene copy is emptied by undoing past the start of drawing, while
  Blender keeps the changed tool settings through that undo [ARCH: both run].
- `finish_drawing` uses `runtime.drawing`, or else `session_json`. It leaves draw mode if our guide object is in it, restores
  what still exists, and empties both. It also copes with the user leaving the mode by hand. `is_drawing` is true while
  either record is not empty or our guide object is active and in draw mode; a runtime record of another scene does not
  count, because tool settings are kept per scene. When nothing is being drawn `finish_drawing` does nothing at all.
- **What Finish restores**: tool settings, the brush, selection, active object and the mode that was active before, also
  Sculpt Mode. Generate needs Object Mode and says so. When the user has moved on to another object by hand, the tool
  settings are restored and the present selection and mode are left alone. Blender activates a Grease Pencil brush only
  in draw mode, so after undoing past the start of drawing the previous brush is restored through a temporary Grease Pencil
  object.
- **Draw refuses** a source that is locked against selection or hidden by its collection, with a message, instead of
  changing the user's setting: strokes would silently miss the surface.
- The guide object stays unlocked and editable: Ctrl-drag erases and Shift-drag smooths in the stock tool.

## 9. Feature packages

Every feature package has `__init__.py` (`register`, `unregister`), `props.py` (`SettingsPG`, `CLASSES`), `ops.py`
(`CLASSES`), `step.py` (`STEP`) and `api.py`. **Other packages import only `api.py` and `core`**, and call functions through
the module (`from ..guides import api as guides_api`, then `guides_api.extract(...)`), so that tests can replace them.

### 9.1 `source/api.py` (A2)

```python
def get_source(context) -> Object | None              # source.object when it is alive, else None; the only way to read it
def get_engine_input(context) -> Object | None        # the fixed copy when prepared_state() is 'OK', else the source
def prepared_state(context, *, refresh: bool = False) -> str   # '', 'OK' or 'STALE'
def source_key(context, *, refresh: bool = False) -> str       # fingerprint of the source
def input_key(context, *, refresh: bool = False) -> str        # the same, plus that of the fixed copy when the engine gets the copy
def health(context) -> dict | None                    # cached; None when never checked or the mesh changed
def fixed_copy(context) -> Object | None              # the copy of the current source, in use or not
def fix_info(context) -> dict                         # what Fix did to that copy, {} without one
def triangle_count(context) -> int | None             # cheap enough for draw; None: only a refresh can tell
```

The three functions with `refresh` return the last computed value; `refresh=True` recomputes the source's fingerprint and is
allowed only in operators, `enter` and `stale`. The value is session data: before the first refresh, for example right after
loading a file, the key is `''` and means "not known", and then `prepared_state` and `health` trust what is stored.
`prepared_state` is `''` when there is no usable copy: `use_prepared` is off, `prepared` is not alive, or
`prepared.retopro.source` is not the current source. It is `STALE` when the fingerprint stored on the copy (custom property
`retopro_source_key`, written by Fix together with `retopro_copy_key`, the copy's own fingerprint) differs from the source's.
`health` compares `health_key` with the cached key. Between two refreshes `changed_since_refresh` (the sizes of the base mesh
and the modifier stack against those of the last refresh, cheap enough for draw) makes `health` return `None` and
`prepared_state` return `STALE`, so that the Source screen does not show "No problems found" on a mesh that has lost faces
since. While no key is known at all (after undo, and in a file that was just opened) they go by `shape_text`, the
same sizes stored with the health report (`health_shape`) and on the fixed copy (`retopro_source_shape`). `get_source`
returns the object only while it is a mesh; `missing_reason` tells a deleted source from one that is in
another scene of the file or was converted. Undo and redo call `forget_keys` (5.3). `prepared_state(refresh=True)` and `input_key(refresh=True)` refresh the
source key also when there is no fixed copy; when the mesh cannot be read the key becomes `''`.

**Use Selected picks, it does not check.** It takes the active object when that is selected, else another selected mesh,
else the active object; an object that RetoPro made is refused with a message. Like the object field it clears the health
data, and Check Mesh is a button of its own (12.5 step 2). Unlike the object field it can refresh the source key, so the
triangle count includes modifiers at once.

Health keys: `vertices`, `triangles`, `boundary_edges`, `holes`, `nonmanifold_edges`, `flipped_edges`, `islands`,
`small_islands`, `loose_vertices`, `degenerate`, `area`, `has_scale` (non-uniform or negative), `has_shape_keys`, `ok`.
Port `prototypes/extension-arch/dev/retopro_proto/diagnose.py`.

- The check reads what the engine would get: the evaluated source as world triangles, **not welded first**. Counts are
  those of the mesh as it is; `area` is in world units.
- `holes` are closed rings of open edges. `small_islands` are pieces with less than 0.3% of the area of the largest piece.
  `degenerate` are triangles whose smallest height is below half the weld distance (`1e-6` of the diagonal).
- `ok` is true when a fixed copy would be no better than the source: no boundary edges, non-manifold edges, flipped
  edges, small islands, loose vertices or degenerate triangles. A wanted opening (a neck, the bowl) therefore gives
  `ok` false; it is a note on the screen and never blocks Next.
- There is no key for duplicate faces: they show as non-manifold edges.
- A mesh with NaN or infinite coordinates is refused by Check with a message.
- **Known limit:** the report is kept until the source's fingerprint changes, and that is taken in local space (6.4). A
  changed object scale therefore leaves `has_scale` and `area` as they were until Check is run again.

Fix, always on a flattened copy:

- `CLEAN`: weld at `1e-6 * diagonal`, remove degenerate and duplicate faces and loose geometry, make normals consistent,
  fill holes of up to 30 edges. While `drop_small` is on it also leaves out loose pieces below 0.3% of the area of the
  largest piece (PLAN lists loose pieces among the things the fix handles) and shows how many. Closed pieces are made to
  face outward; open pieces keep the side that most of their area had. It does not cut off fins: one non-manifold edge of
  `dirty` stays.
- `VOXEL`: Remesh modifier, voxel size = longest side / `voxel_resolution`, evaluated with `new_from_object`. **The mesh is
  cleaned first and all its openings are closed**, because the modifier deletes open surfaces [the plain modifier turned
  the bowl into 156 triangles]; the screen says that openings were closed. The share of the surface that was kept is
  measured: a loss above 3% is shown, and below 20% Fix fails. The modifier can itself leave a few zero-area faces (2 on
  `dirty`).
- `AUTO`: `CLEAN`, then `VOXEL` if non-manifold edges remain. So a mesh with a neck or sleeves and one stubborn non-manifold
  edge loses its openings; the screen then recommends Clean.

The repair works in a centred space with world proportions and a longest side of 100, so that voxels are cubes in the
world on unevenly scaled objects and tiny models do not hit the modifier's smallest voxel size. A fix that fails leaves the
old copy in place.

The copy is hidden, has role `PREPARED`, carries no materials, and is parented to the source with an identity local
transform, so that it follows when the source is moved. Besides the two keys it has the custom property `retopro_fix`, a
short JSON text of what Fix did (`fix_info`). **Guides are drawn on, and maps are baked from, the original.**

**Picking another source** happens in the update callback of `source.object`, so that the object field and Use Selected
behave the same: delete the old fixed copy (it is ours), clear `prepared`, `health_json` and `health_key`, call
`invalidate_after(context, 'SOURCE')`. Without this, Generate would remesh the previous sculpt. When the object that is set
is the one the settings already belong to (`settings_of`, or the source of the fixed copy) the callback does nothing, with
or without a fixed copy, and Use Selected does not assign an object that is the source already. The fixed copy is deleted
only when no other scene of the file points at it (New Scene with Copy Settings or Linked Copy copies the pointer):
otherwise this scene just forgets it, and the other one keeps remeshing its fixed copy.
**Editing the source** makes the copy `STALE`: SOURCE and GENERATE say so, and Generate refuses (9.2) until the user runs Fix
again or discards the copy. It neither remeshes the old shape nor silently falls back to the unfixed source.

### 9.2 `generate/api.py` (A4)

```python
def apply_preset(context, preset: str) -> None
def core_of(props) -> str                             # 'organic' or 'hard': the engine that generate.surface_type stands for
def surface_changed(context) -> bool                  # the current result is from the other RetoPro engine; cheap
def report(context) -> dict | None                    # parsed report of the current low, cached by the string
def unfollowed(context) -> list[dict]                 # {id, kind, status, reason}, one per stroke that still exists
```

`unfollowed` lists every stroke whose worst status is not `followed`: `partly`, `not_followed` and `ignored`. A report value
of `null` or a missing list (the first engine writes `null` for what it does not measure, contract 6.1) is read as "nothing".

`report_json` is the engine's report plus one key `addon`: `{"guides_key", "input_key", "mesh_key", "members", "attributes",
"placement"}` (the last two: the attribute names of the mesh right after the import, and where it lay on the source; see
`job_confirm` below), `dropped` when strokes could not be sent, and for a
result of a RetoPro engine also `"core"`: `organic` or `hard`, the engine that Surface Type stood for in `job_start` and
that made the result. A result of the QuadriFlow worker has no `core`, nor has one from before there were two engines. The first
two are `guides_api.fingerprint(context, ('FLOW','LOOP','DENSITY'))` and `source_api.input_key`, both taken in `job_start`;
`mesh_key` is `fingerprint(low, evaluated=False)` right after the import; `members` maps a report id to the ids of the
strokes joined into it. `stale` compares the first two with the present values (`refresh=True`), so Fix or Discard Fix after
a run count as a change too. Changed settings are not a reason for the notice, because they are on the same screen. When
guides and source have both changed, the notice about the guides is shown. **The guides are not compared for a result of
the QuadriFlow worker** (`tool` is `quadriflow-worker`): it does not use them, so "Regenerate to use them" would be untrue.

**Surface Type is the one setting that makes a result out of date**, because it does not tune the result but says which
program makes it, and the user must never take a result of one engine for one of the other. `stale` returns "Surface Type
changed since this result. Regenerate to use it" when `surface_changed` is true: the stored `core` is not `core_of` the
present setting. It comes after the notices about guides and source. There is none for a result without `core`, and none
while `generate.engine` is `QUADRIFLOW`, because a new run would not use the switch then. Flipping the switch back takes
the notice away. `refresh_stale` (6.8) does not run when a setting changes, so the update callbacks of `surface_type` and
`engine` (`generate/props.py`) put this one notice into `runtime.stale`, or take it out, themselves. They do so only for
the scene whose notices are on the screen and when GENERATE has been reached, and they leave a notice about guides or
source alone; the check reads nothing but the stored report.

| Setting | CUSTOM at start (neutral) | ORGANIC | HARD_SURFACE |
|---|---|---|---|
| `surface_type` | `ORGANIC` | `ORGANIC` | `HARD_SURFACE` |
| `adaptivity` | 0.5 | 0.7 | 0.2 |
| `anisotropy` | 0.0 | 0.2 | 0.0 |
| `sharp_angle` | 80 | 90 | 60 |

Presets touch nothing else. The CUSTOM column is only the property defaults: `apply_preset(context, 'CUSTOM')` changes
nothing, so the Surface Type stays as it is. A2 calls `apply_preset` from the update callback of `source.preset` and does
nothing else there. Editing one of the four settings sets `source.preset` to `CUSTOM` and leaves the other three as they
are. The guard against the circle is A4's, a module variable `_syncing` in
`generate/api.py`: `apply_preset` returns at once when it is set, and sets it while it writes the four values; the four
update callbacks in `generate/props.py` return when it is set, and set it while they write `source.preset`. The study found
angles near 30 harmful even on a cube, so no preset goes below 60. E3 confirms the values.

**Which engine runs.** The owner decided that both guides cores ship and that the mesh type chooses (PLAN section 1,
"Guides core versions"): `surface_type` `ORGANIC` runs `retopro-engine`, `HARD_SURFACE` runs `retopro-engine-hard`
(3.5). `core_of(props)` is the only place that turns the setting into a core, and everything that starts, checks or names
an engine asks it. **The addon never runs the other engine in its place**: when the engine of the chosen Surface Type
cannot run, Generate does not start (see "Engine that does not start"). The two engines take the same options; the
Surface Type is not passed to them.

Parameters: `sharp_angle` is passed in degrees; `symmetry_plane` from `core.scene.symmetry_plane(source)` when `symmetry_x`
is on; the rest one to one.

`job_confirm`: "This replaces the retopo, including your own UVs and edits" when a low exists and `uv_api.has_user_work(low)`
is true, it has vertex groups or shape keys, `api.own_layers(low, addon.attributes)` is true, or its fingerprint differs
from the stored `mesh_key`. `own_layers` is true for a material that is neither the checker nor the preview material and for
every attribute that the import did not create (`addon.attributes` lists those): colour attributes, creases, bevel weights,
sharp marks, custom attributes; names with a dot, UV maps, `uv_seam` and `retopro_auto_seam` do not count. Regenerate replaces
the mesh data, so hand-made UV maps, hand-marked seams, materials, paint and manual edits would otherwise vanish without a
word. `''` after an untouched Generate or Auto Unwrap.

The question is asked before the start. **Work done while the job runs** is found in `job_finish`: `job_start` stores the
`mesh_bridge.work_key` of the low-res (mesh, UVs, weights, attributes and materials, but no selection), and when it
differs at the end, the artist's version stays on a new object `<low>_before`, hidden in the viewport and in renders,
without a role (so it is never adopted), the retopo gets the new result, and the message names the object.

The `addon` section of the report also holds `placement` (`core.scene.placement(source, low)`: the low's matrix in the
source's space, the extent of its vertices there, and up to 64 of them) and `dropped` (id -> [kind, reason] of drawn strokes that
`guides.api.extract` could not send, see `guides.api.dropped`; `unfollowed` and the tint treat them as `not_followed`).
`stale` of GENERATE returns "The source or the retopo was moved, turned or scaled on its own since this result. Put it
back, or Regenerate" (without ", or Regenerate" when maps are baked: a new result would not help them) when
`core.scene.has_moved` says that the placement differs. It goes by the recorded vertices, so a box turned by a quarter
has moved although its outline has not, and an edit with an applied transform has not: the keys are local-space shapes, the retopo
is a free object, and a bake of a pair that no longer lies on each other gives wrong maps without an error. Moving both
together, applying the low's transform and editing the low by hand are not moves.

`job_start`:

1. For `NATIVE`: `core = core_of(props)`, then `probe_engine(core=core)`, with `force=True` when the last known status of
   that engine was a failure, because the user may have
   allowed the binary in the meantime; anything but `OK` raises the text for that code (below). `core` is kept for the
   command line (`engine_argv(..., core=core)`) and for the `addon` key. Then
   `input_key(refresh=True)`, which looks at the source anew and is the key that is stored, and after it `prepared_state()`:
   `'STALE'` raises "The source changed after Fix. Fix again or discard the fixed copy".
2. Engine input -> `world_triangles` -> `write_mesh`.
3. Strokes from `guides_api.extract(context, kinds=('FLOW','LOOP','DENSITY'), spacing=0.4 * e)` with `e = nominal_edge(area,
   target_quads)` -> `write_guides`. Keep `members`, `guides_key` and `input_key`.
4. Store `M0 = rigid_matrix(source).copy()` and the uids of the source and of the present low.

`job_finish`:

1. Find source and low by the stored uids, not by the current settings. Read the mesh and build it with **M0**, because the
   file holds world coordinates from the moment of the export. Shade smooth.
2. If a low exists, swap its mesh data and keep object, name and collections; check that `low.data` really is the new mesh,
   else `JobError`. Otherwise create the object and call `set_link(low=...)`. **In both cases set `low.matrix_world =
   rigid_matrix(source)` as it is now.** So the result lies on the source even if the source or the old low was moved between
   two runs, or the source during the run.
3. Remove our preview modifier. Purge the old mesh when unused. Clear UV and bake records.
4. Store report and partial flag. `show_adherence` with the worst status per id, given to all `members` of that id.
   Before all of this, for `NATIVE`: when the engine's report names a `core` (contract 7.1) that is not the one that was
   started for, the run fails with the `WRONG_CORE` text and nothing is imported. `probe_engine` asked the same program
   before the run, so this happens only when the file was exchanged in between.
5. Call `core.scene.style_low(low, generate.display)`. The update callback of `display` does the same.
6. `invalidate_after(context, 'GENERATE')`, `furthest` at least 2.

A failed or cancelled run leaves the previous result untouched.

- **Objects that change during the run.** A source or retopo that was deleted while the job ran makes it fail with "'<name>'
  was deleted while the job was running" (6.5); nothing is written and no object is created in its place. A retopo that was
  converted to another object type meanwhile fails with "'<name>' is no longer a mesh. Generate again to make a new retopo";
  the next run then creates a new object, because `find_low` does not return the converted one (6.1).
- **Another source picked during the run.** The result is stored and styled for the source it was made from, by the stored
  uids. `furthest` and the stroke tints are left alone, because they now belong to the newly picked source.
- A source that cannot be used (none, deleted, no faces, a scale of zero, not in the view layer) is refused by `poll` or by
  the run with one sentence that names the reason.

**Loops that are too small.** PLAN asks for a warning, and the best moment is before the run. The `enter` hook caches the
area of the engine input and `guides_api.loop_radii`; `draw` compares each radius `r` with `4 * nominal_edge(area,
target_quads)`. When some are smaller: "2 loops are too small for 2000 quads. Use about 4100, or paint density there", with
the number `16 * area / r^2` for the smallest loop, rounded up to two digits. This is arithmetic on cached numbers. The
report's `too_few_quads` says the same after the run. When that number is above the maximum of `target_quads`, the advice
is only "Paint density there". The warning is not shown when QuadriFlow is selected or `guide_strength` is 0, because
loops have no effect then.

**Engine that does not start.** A missing file is rare; a file that the system refuses to run is the likely case, because
public macOS builds may be unsigned. The status is that of the engine of the chosen Surface Type
(`engine_status(core_of(props))`), and the text names that engine: `<Engine>` is "Organic" or "Hard Surface"
(`constants.CORE_LABELS`). The texts belong to A4 (`generate/texts.py`, `engine_problem`):

| Status | Text | Buttons |
|---|---|---|
| `MISSING` | "This package has no <Engine> engine for your system. Reinstall RetoPro" | "Use QuadriFlow (guides ignored)", the label of the one button in all four rows |
| `BLOCKED` | "The system refused to start the <Engine> engine. See 'Engine blocked' in the user guide" | Try Again (`engine_check`), Use QuadriFlow |
| `MISMATCH` | "The <Engine> engine does not match this version of the addon. Reinstall RetoPro" | Use QuadriFlow |
| `WRONG_CORE` | "The <Engine> engine of this package is another program. Reinstall RetoPro" | Use QuadriFlow |

- **When the other engine works** (its status is `OK`), the text ends with ", or switch Surface Type to <the other
  engine>": "This package has no Hard Surface engine for your system. Reinstall RetoPro, or switch Surface Type to
  Organic". It is advice in words. There is no button for it, and nothing flips the switch but the user and the preset.
- **When both engines are `MISSING`**, the package is for another system, and reinstalling it or flipping the switch
  would not help: the text is "This package has no RetoPro engine for your system".
- The same text is the error of `retopro.generate` when it is started anyway (a script, or a status that changed since
  the screen was drawn). No process is started, the previous result is untouched, and neither `surface_type` nor
  `engine` is changed.
- An engine that is installed later (a reinstall, or the user allowed it in the system settings) is found by the next
  Generate without a restart, because `job_start` asks again after a failure.

`job_failed` returns the `BLOCKED` text when `job.error_code` is `not_started`, the `MISMATCH` text for
`protocol_mismatch`, both for the engine that was started, and calls `probe_engine(force=True)` for it. Use QuadriFlow
only sets `generate.engine`; the addon never switches engines by itself, neither to QuadriFlow nor to the other RetoPro
engine, and never after a crash.

**QuadriFlow job.** `preserve_boundary` is `keep_openings`. `preserve_sharp` is on when `sharp_angle` is 60 degrees or less,
because QuadriFlow's own threshold cannot be set. The worker measures coverage like the engine and ends with exit 5 below
0.9; it has no count fitting, so its face count can be well off the target, and it then warns `count_off_target` (about 23%
over was seen). Its report has `tool` `quadriflow-worker`. Symmetry: contract 13.2; a mesh that the plane does not cut is
not mirrored (contract 11, step 6) and gets `symmetry_failed` and `asymmetric_source`, and a part on one side only gets
`asymmetric_source`. Like the engines the worker lists lost loose parts (`coverage.lost_islands`, `islands_lost`) and
compares openings loop by loop (`new_openings`; and `openings_closed`, a code of its own, when it was asked to keep
the openings and one is closed in the result).

**Warning texts** (`generate/texts.py`). `surface_problems` gives the lines of the yellow or red box: one for the lost
areas and one for the lost loose parts (both when the report has both; `islands_skipped` belongs here too), and the
openings. The number of new openings is `output.new_boundary_loops` when the report has it (the QuadriFlow worker writes
it too). Without that field it is printed only for a source without openings, because `output.boundary_loops`
counts the wanted ones as well. `other_warnings` gives the rest with the engine's sentence, except for the codes of the
table `_WARNINGS`, which have a text of the addon (`sharp_edges_dropped`).

### 9.3 `uv/api.py` (A5)

```python
def uv_layer(context) -> str                          # layer to bake with, '' when there is none; cheap
def validate(low, layer: str) -> dict                 # islands, flipped, collapsed, overlap_ratio, out_of_bounds, stretch, ok
def has_user_work(low) -> bool                        # a UV map that is not ours, uv_origin USER, or hand-marked seams
def edited_by_hand(low) -> bool                       # RetoProUV is the artist's: recorded by Use My UVs, or it differs
                                                      # in any way, also in its number of corners, from `uv_key`, which
                                                      # Auto Unwrap stores in uv_json and Use My UVs carries over
def keep_edited_map(low) -> str                       # copies such a map to "RetoProUV edited" before Auto Unwrap replaces
                                                      # it; returns the copy's name or ''. Use My UVs accepts such a map
def drop_needless_copy(low, name) -> None             # the unwrap failed: removes that copy, unless RetoProUV has changed
```

- `validate`: `flipped` and `collapsed` count faces that are mirrored or have no area in the map; `overlap_ratio` is the
  share of the used texels of a 2048 map that lie in more than one face; `out_of_bounds` counts faces outside 0 to 1;
  `stretch` is 1 when there is none and grows with distortion, whatever the size of the map; `ok` is true when there are no
  flipped, collapsed, overlapping or out-of-bounds faces. It needs Object Mode. For a map with extreme overlap (Blender's
  default map, every face on the full square) the overlap is searched on a coarser grid, because the full search took
  minutes.
- The screen and the operators name the problems as "3 faces mirrored", "2 faces without area", "5 faces outside the 0 to
  1 range" and "1.2% of the used area overlaps".
- `has_user_work` is also true when the artist has edited our automatic map or moved vertices after the unwrap: `uv_json`
  holds `made_key`, a fingerprint of mesh and map taken right after the unwrap. Not for `draw`.

`uv_layer` returns the recorded `obj.retopro.uv_layer` when that map still exists, otherwise the map marked active for
rendering when the low has any UV map, otherwise `''`. So UVs that the user made by hand unlock Next and Bake without a
further click, as PLAN asks.

Auto unwrap, writing only to `RetoProUV`:

1. Refuse when the low already has 8 UV maps and none is ours. Never change or delete the user's maps.
2. **Forced seams:** for each SEAM stroke (when `use_seam_strokes`) and LOOP stroke (when `use_loop_seams`), take the strokes
   from `guides_api.extract(..., spacing=0.5 * mean edge)`, which joins the halves of a ring (8.4), find low vertices within
   1.5 edges of the stroke (widening to 6), put way points every 4 edges and join them by Dijkstra with cost `length * (1 + 4
   (d / e)^2)`. Close the path for closed strokes. This is the engine's loop-embedding method applied to the low-res.
   A way point is the vertex closest to the stroke within one edge of its place along the stroke. The first and the
   last way point of an open stroke are the vertices closest to the stroke's two ends instead, so that the cut is as long
   as the stroke: on the organic engine's mesh of the blob the other rule ended the seam 1.1 edges before the end.
3. Seams the user marked by hand on the low count as forced. Seams from an earlier run are recognised by the edge
   attribute `retopro_auto_seam` and removed first.
4. **Automatic seams:** region growing with a normal cone (`auto_seams` in `prototypes/bake-api/uvtest.py`), never across a
   forced seam; merge charts under 24 faces, again not across forced seams; cut charts with several borders.
5. `uv.unwrap(method='MINIMUM_STRETCH')` with 50 iterations up to 10,000 faces, then fewer (`500000 / faces`), at least 10:
   each iteration takes seconds on a large mesh, and 10 instead of 50 changed the stretch of a 13,000-quad mesh from 1.0034
   to 1.0045. The other methods flipped faces [STUDY]. A chart on which MINIMUM_STRETCH runs away (tiny edges can turn one
   chart into a needle that crushes all others) is unwrapped apart from the others with `CONFORMAL`.
6. `average_islands_scale`.
7. **Orientation** (`orient_to_flow`): per island, average the UV direction of the flow strokes on it as an axis (double the
   angle, length-weighted) and rotate so that it is vertical, with world +Z pointing up. Islands without flow strokes are
   rotated to their smallest bounding rectangle.
8. `pack_islands(shape_method='CONCAVE', rotate=...)` with a margin of `margin_px / 2048` of the finished map around every
   island, and `rotate=False` when any island was oriented by flow. The margin is found with `margin_method='ADD'` in a few
   tries; `'FRACTION'`, which asks for it directly, is 4 to 12 times slower and only the fallback. `CONVEX` took up to 51 s
   [STUDY]. If packed islands still touch, they are packed again as boxes.
9. Validate at 2048. On flipped or overlapping faces: make the offending faces their own islands and repeat, at most three
   times; then Smart UV Project for the affected islands; faces that are still bad are unfolded one by one. Repairs
   unwrap only the affected islands again. Report what happened, on the screen and in the operator's message; a map that
   is still not clean is a warning. What is validated, and kept, is the map with its triangles without area laid flat
   (`layout.straighten`): a face with three corners in a line, as hard-surface results have them, holds such a
   triangle, the unwrap leaves its middle corner slightly beside the line, and bent inwards the triangle lies over
   the neighbouring face by a sliver. Whether a texel centre falls into the sliver changes with every placement, so
   without this step the repairs found other faces each time and never ended (the thin plate of the hard engine).

In step 4 the limit of 24 faces depends on the part: it grows to 1/400 of the part's faces on dense parts, and is never
more than 2% of them, because on an eyeball 24 faces would be most of it. Chart outlines are straightened before merging,
handles and closed surfaces are cut as well, and a merge that would leave a closed surface is refused.

A SEAM or LOOP stroke that lies off the surface is dropped by `extract` and never reaches the unwrap. The operator asks
`guides_api.dropped` for them and stores their number as `off_surface_strokes` next to `missed_strokes` (the strokes that
have no seam on at least half of their length); the screen has one line for each.

After the unwrap, `uv_json` stores `seams_key = guides_api.fingerprint(context, ('SEAM','LOOP','FLOW'))` for `stale`, and A5 calls
`core.steps.refresh_stale`.

**Use My UVs** takes the selected map (`uv_layers.active`), unless that is our own automatic map (`RetoProUV` with
`uv_origin` `AUTO`). Then it takes the map active for rendering if that is a user map, otherwise the first user map. Without
any user map: "This mesh has no UV map of your own". It validates the map and records it with `uv_origin = 'USER'`. Overlaps
and flips are shown as warnings and do not block, because mirrored UVs can be intended. The step always shows the name of the
map that will be baked. When the recorded map changes, this counts as new UVs: `bake_json` is emptied and
`invalidate_after(context, 'UV')` is called, as after an unwrap. Entering the step measures the map again when it was
edited since the last check.

**Checker**: stores the material slots of the low before it assigns the checker material, and puts them back in `leave` and
when it is switched off. They are stored in the scene (`checker_low`, `checker_slots`, `checker_added_slot`, 5.1), so that
they come back after save and reload as well.

Requirements: Object mode at entry; mode, selection, active object and tool settings restored. **The low-res itself never
enters Edit Mode**: the unwrap works on a temporary copy and writes the finished map back, so a failed run leaves the
previous UVs. "Within one edge" in tests of seams means the mean edge length of the low-res.

### 9.4 Bake job (A6)

- Requires `uv_api.uv_layer(context)`; blocked otherwise ("The retopo mesh needs UVs").
- `output_dir` starting with `//` requires a saved .blend; otherwise the message is "Save the file or choose a folder".
- The parent removes our preview modifier from the low, so that `modifiers_ignored` is only ever about the user's own
  modifiers, then writes `pair.blend` and the job file (contract 13.3), with the scene's current frame. The library holds
  the low and `<source> baked`, a copy of the source with its modifiers applied (`bake.ops.freeze`: the shape that the
  artist sees and Generate read, Multires at its highest level, with the materials, colour, pass index and custom
  properties of the source). The child Blender has no scene of the artist, so it could not evaluate a simulation, and
  the copy is removed from the session as soon as the library is written.
  Images that were painted but never saved are missing from the library; when the source uses such an image the bake still
  runs, and the manifest and the result message carry the addon's own warning `unsaved_images` with their names.
- Refused before anything starts, each with one sentence: no map chosen ("Choose at least one map"); an output folder that
  cannot be written; a source or retopo that is linked from another file; two models whose maps would get the same file
  names in the same folder, also when the names differ only in upper and lower case.

Worker, from `prototypes/bake-api/worker.py` and `bakelib.py`:

0. The scene is empty (6.6). Create a World and assign it to the scene: the AO distance lives in `world.light_settings`.
   [ARCH: with the default cube left in the scene, AO of a convex sphere averaged 0.571 instead of 1.]
1. Load both objects, and use what `data_to.objects` returns, never a lookup by name. Replace the high by
   `mesh_bridge.flatten`; only its scale and shear go into the mesh, while location and rotation stay on the object, and
   generated and object texture coordinates are carried over from the unmodified mesh, so that procedural textures keep
   their place [A6: applying the whole matrix put them 95/255 off on a mirrored source]. Remove all modifiers from the low
   (`modifiers_ignored`) and give it one bake material. `hide_render = False` on both.
2. Cage: `AUTO` as in the study. The low has scale 1, so local extrusion equals world extrusion.
3. Cycles on **CPU** (the first Metal bake took 103 s). Adaptive sampling and denoising off.
4. NORMAL at 4 samples; green channel per `convention`. **A POSITION bake runs first in every job**, also when Height is not
   wanted: a normal bake returns a flat normal where a ray misses, so only positions tell which rays hit. The miss ratio
   and the margin of all maps come from it. The margin is added in numpy (the averaging of `core/raster.dilate`) instead
   of Blender's `margin_type='EXTEND'`, which also fills texels that no ray reached.
5. HEIGHT: bake `POSITION` at **exactly 1 sample** (values are multiplied by the sample count), subtract in numpy along the
   interpolated low normal, dilate.
6. AO with `ao_samples`, distance set to half the diagonal.
7. COLOR through **emission**, not through the `DIFFUSE` colour pass: that pass is black for metallic materials and about 4%
   too dark for ordinary ones [ARCH: base colour 0.8, 0.4, 0.2 gave 0.770, 0.385, 0.193 at metallic 0 and 0, 0, 0 at metallic
   1; emission gave 0.7999, 0.3999, 0.2000 in both cases]. In the child only, for every material of the high whose active
   output's Surface comes directly from a Principled BSDF: connect what feeds Base Color (its link, or a copy of its value)
   to a new Emission node of strength 1, connect that to the output, and bake `EMIT` at 4 samples. A surface that comes
   directly from a Diffuse BSDF or an Emission node is read exactly in the same way, and Reroute nodes are followed. A
   source with a colour attribute but no material gets a temporary Emission material that reads the attribute; an empty
   material slot counts as grey 0.8. If any material has another structure (mixed shaders, groups), all of them are baked
   as `DIFFUSE` with `pass_filter={'COLOR'}`, with the warning `color_approximate`, and each material is prepared for that
   pass by itself, because the pass is black for metal: a readable material gets a Diffuse BSDF that carries its colour,
   and in the others every Principled BSDF (also inside groups) gets Metallic 0. When all materials are readable, none has
   anything connected to its colour and none reads an attribute, but the mesh has a colour attribute, the warning
   `paint_unused` says that the paint is not in the map. Convert linear to sRGB before writing. Colour is
   baked last, because it changes the materials. With `no_color_source` the map is still written and counts as good.
8. Write with OpenImageIO, rows flipped. Data maps are written without an sRGB tag, so that other programs do not convert
   their values. Report progress per map. AO and Colour are always `PNG8`; only Normal and Height have a format setting.

When no ray reaches the source at all the worker fails with `empty_result` (exit 1) and "No ray reached the source. Check
the cage distance". A map whose file cannot be written is a failed map (`map_failed`), not a `write_failed` of the job.

`job_finish` copies all files to `output_dir` under `.part` names first and only then replaces the targets with
`os.replace`, so that a full disk changes nothing. Then it loads or reloads the images with the reported colour space,
writes `<low>_bake.json`, and fills `bake_json` by the merging rule of 9.5. The loaded images have no user until the preview
material uses them, and Blender does not save images without users: after a reload A7 loads a missing one again from the
`file` of the manifest (9.6).

### 9.5 `bake/api.py` (A6)

```python
def last_bake(context) -> dict | None      # manifest from bake_json, None when it has no finished map; never touches the disk
def map_info(context, map_type: str) -> dict | None      # one entry of the manifest with `file` as an absolute path
def missing_files(context) -> list[str]    # map types whose file is gone; checks the disk
```

`draw` and `blocker` use only the first two. `missing_files` is for operators and for the `enter` hooks of BAKE (A6) and DONE
(A7), which then set `runtime.message`, for example "Normal map file is missing"; several are named in one sentence
("Normal and height map files are missing"). A missing file does not lock Done: the other maps are still good.

The manifest (`bake_json`, also written next to the images as `<low>_bake.json`):

```json
{"schema":1, "low_key":"...", "source_key":"...", "uv_layer":"RetoProUV",
 "maps":{"NORMAL":{"file":"//retopro_maps/Head_retopo_normal.png", "image":"Head_retopo_normal", "resolution":2048, "cage":{}, "...":"report fields"}},
 "failed":[{"type":"AO","message":"..."}], "warnings":[]}
```

- `maps` holds only maps with `ok` true, with all fields of the bake report, and in every entry the `cage` and the
  `miss_ratio` of its run. Failed ones go to `failed`. So a partly failed bake (exit 5) unlocks Next as soon as one map was
  written.
- The manifest has one more top-level key, `cage`: the cage of the last run, from which a manual cage is filled in (5.1).
  `warnings` holds the worker's warnings except `map_failed`, plus the addon's own code `unsaved_images` (9.4).
- `file` starts with `//` when `output_dir` does, so that the project folder can be moved; otherwise it is absolute.
- `low_key` is `fingerprint(low, evaluated=False, uv_layer=...)`, `source_key` is `source_api.source_key(refresh=True)`, both
  taken in `job_start`.
- Five more top-level keys are taken in `job_start`; a manifest without one of them (an older version) is not compared for
  it. `placement` (`core.scene.placement`): where the low lay on the source. `shading_key` (`mesh_bridge.shading_key`):
  sharp faces, sharp edges and custom normals of the low, because a tangent-space normal map fits only the normals it was
  baked with; the modifier stack of the low counts as well (Shade Auto Smooth is a modifier). `color_key`
  (`mesh_bridge.color_key`, only with a COLOR map): colour attributes of the source and the look of the materials that
  its faces use, not their names. `low_scale`: the mean world scale of the low; the displacement preview divides the node's Scale by it, because the
  map holds world distances and the node's OBJECT space multiplies by the scale at render time. `low_even`: false when
  that scale was not the same in all directions. Then the preview uses WORLD space, because OBJECT space would stretch
  the distances with the retopo, and multiplies by the mean scale of now. A HEIGHT entry that a later bake keeps gets
  the two values of its own bake (`merge`), and these come before the ones of the manifest.
- `stale` also gives a notice when `shading_key` differs and there is a NORMAL map, and when `color_key` differs and there
  is a COLOR map. A changed placement gives none: finished maps belong to the UV map and stay right when the retopo is
  moved aside. `merge` keeps
  earlier maps only for the same `shading_key` and placement, and an earlier COLOR map only for the same `color_key`.
- **Never another model's files.** `_check_names` refuses when the manifest of any other object in `bpy.data.objects`
  (another scene, a renamed retopo, a backup copy) names a file `<stem>_<suffix>` in the output folder, compared without
  case, as well as when two present names give the same stem.
- **A bake that missed.** `job_confirm` of Bake asks when the placement differs from the one that Generate stored. In
  `job_finish`, a `miss_ratio` above `MISS_LIMIT` (0.5) with the automatic cage does not replace a file that is better or
  unknown: a map of this retopo that reached the source, or a file that its manifest does not name (the job fails with
  the reason and "The earlier maps were kept. To replace them, delete them or choose another folder"). An earlier map
  that missed as well is replaced. Without earlier files the maps are saved and the message
  begins with the reason. With a manual cage nothing changes: a tight cage misses on purpose, and the worker's
  `high_miss` warning says so.
- The height is measured from the **last** triangle that covers a texel, as Blender's bake keeps the position of the last
  one: on stacked or mirrored UV islands the first one would give the distance between two parts of the model.
- **Merging:** a new bake keeps the entries of the map types it did not bake when `low_key`, `source_key` and `uv_layer` are
  all unchanged, and drops them otherwise. A new entry replaces the old one of its type; a type that failed this time keeps
  its old entry under the same condition. So baking Normal and then only AO leaves both.
- `stale` compares the two keys with the present values, and the manifest's `uv_layer` with `uv_api.uv_layer(context)`: a
  bake is out of date as well when another UV map would be used now.

A5 and A4 clear the manifest by emptying `bake_json` when they change the low.

### 9.6 Result (A7)

- The package has no functions for other packages: `result/api.py` is empty, and `result/preview.py` builds the material.
- `result.preview_mode` is the one place where the mode is kept. `retopro.result_preview(mode)` writes it, and changing any of
  the four settings rebuilds the preview through their update callbacks, so the screen can use either. The operator works
  only in the DONE step and in Object Mode; on other screens the subdivided preview would hide the edge flow.
- Entering DONE switches the 3D viewports to Material Preview (`shading.type = 'MATERIAL'`) through `core.viewport`, because
  Solid shows neither maps nor displacement; `leave` restores it.
- All image textures read the UV map of the bake through one UV Map node, so that the preview is right when another map is
  active.
- A mode whose map does not exist shows what there is: `DISPLACEMENT` without a height map and `NORMAL` without a normal map
  are the plain material, and the operator warns "There is no height map. Bake one to see the detail" (or "normal map"). A map whose file is
  missing or cannot be read (truncated, a Git LFS pointer) is left out and named in `runtime.message`, so nothing turns
  magenta. An image that the manifest names but the file no longer holds is loaded again from the manifest's `file`, with
  its `colorspace`.
- If the retopo has a material of the user's own, entering DONE leaves it alone and says "The retopo has a material of
  your own. Click a preview mode to see the maps instead"; the preview then goes into an object-linked slot, so the mesh
  keeps the user's material. If a backup copy shares the preview material, the current low gets its own copy.
- `NORMAL`: Non-Color image -> Normal Map node (tangent, `uv_map` set, `convention` from the manifest) -> Principled.
- `DISPLACEMENT`: height -> Displacement node with `midlevel` and `scale` from the manifest (its space and scale: 9.5),
  `displacement_method='DISPLACEMENT'`, and a Subdivision modifier of type **SIMPLE**. Catmull-Clark changes the surface. The
  normal map is unlinked: both together count detail twice [STUDY]. The level used is the largest one up to
  `displacement_levels` for which `quads * 4^level` is at most 2,000,000 (4 for 5000 quads, 2 for 100000), and the screen
  shows it, also when it is 0. The user's own modifiers count towards the face budget. Viewport and render level are the
  same.
- `PLAIN`: colour only, no normal map and no displacement. **AO multiplies the base colour in all three modes**, `PLAIN`
  included, while `use_ao` is on. Find nodes by `type`, never by name; our nodes carry a custom property, so that values
  the user changes on them survive a mode switch.
- Switching modes rebuilds links, adds or removes our modifier and touches nothing else on the object.
- Leaving DONE removes the modifier, and entering it in `DISPLACEMENT` mode adds it again. Otherwise the earlier steps would
  show a retopo of 256 faces per quad, whose wires no longer show the edge flow. The material stays on the object.
- **Start Over** keeps the retopo, the guides and all files unless `delete_results` is set. The fixed copy is temporary and
  always goes. `invoke` asks (7.2). The order matters, because the source is hidden in DONE and `set_stage` finds it through
  the settings:
  0. only in Object Mode, and not while a job runs;
  1. the `leave` hook of the current step;
  2. `core.scene.set_stage(context, source=True, low=True, guides=False, low_style='SOLID')`;
  3. with `delete_results`: delete the linked low and the linked guide object, then `clear_links`. Never the source, never an
     object that is not linked, never files. The preview material goes too when nothing else uses it;
  4. set `source.object` to `None` (A2's update callback deletes the fixed copy and clears the health data), clear messages,
     set step and `furthest` to the start.

## 10. Engine internals

### 10.1 Layers

```
engine/cli   (E2)  files, options, cleaning, normalising, symmetry, count fitting, measuring, report
      |            uses only include/retopro/core_api.h and Vector3
engine/src   (E1)  forked core: working mesh, guides, frame field, quad cover, extraction
```

**Two cores, one wrapper** (PLAN section 1, "Guides core versions"). The guides core exists twice, and both ship:

| Core | Folder (`src`, `include`, `dev`, `third_party/isotropicremesher`) | Engine | Driver | `core` in `--version` |
|---|---|---|---|---|
| organic (E1) | `engine/` | `retopro-engine` | `core_driver` | `organic` |
| hard-surface (E1b) | `engine/hard/` | `retopro-engine-hard` | `core_driver-hard` | `hard` |

- `engine/cli` is compiled once per core and linked with that core's `retopro_core` library. It is the same source for
  both and must stay so: it uses only `core_api.h` and `Vector3`, which both cores provide, and nothing in it may ask
  which core it has. The one thing that differs is the compile definition `RETOPRO_CORE_NAME` (`organic`, `hard`, or
  `custom` for a `--core-root` build without a name), which `events.h` turns into the `core` field of the `--version`
  line, the `start` event and the report (contract sections 1, 6.1 and 7.1).
- Eigen, meshoptimizer and oneTBB in `engine/third_party` are shared. Each core has its own copy of
  `isotropicremesher`, because both changed it.
- `engine/hard` has no CMake files of its own that are used: `engine/CMakeLists.txt` builds the engine of either core,
  and `engine/cmake/driver/CMakeLists.txt` the driver of either core from `<core>/dev/core_driver.cpp`.
- A fix that applies to both cores is made in both folders. `engine/variants/E1` and `engine/variants/E1b` are the
  owner's archive of the two cores as delivered and are never edited; either still builds with `--core-root`.
- Where this file says "the engine" or "the core" without a name, it was written for one core and holds for each.

**Count fitting lives in the wrapper** (`cli/fit.cpp`). It needs only "solve again with another scaling", and it must see the
final face count after mirroring and polygon splitting, which the core cannot know.

### 10.2 `core_api.h`

S1 creates exactly this. E1 may add fields at the end of a struct with a default value, and new functions, but nothing else.

```cpp
#pragma once
#include <AutoRemesher/Vector3>
#include <cstddef>
#include <functional>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace retopro {

using Vec3 = AutoRemesher::Vector3;
using Faces = std::vector<std::vector<size_t>>;

enum class StrokeKind { Flow = 0, Loop = 1, Density = 2 };

struct CoreStroke {
    StrokeKind kind = StrokeKind::Flow;
    bool closed = false;
    double strength = 1.0;        // 0..1, per stroke
    double radius = 0.0;          // > 0, in the units of the mesh
    double sizeMultiplier = 1.0;  // Density only
    std::vector<Vec3> points;     // closed strokes do not repeat the first point
    std::vector<Vec3> normals;    // same size as points; zero vector = unknown
};

struct WorkingParams {            // changing any of these needs a new working mesh
    size_t targetTriangles = 0;   // must be > 0
    double adaptivity = 0.5;
    double sharpDegrees = 90.0;
    double smoothNormalDegrees = 0.0;
};

struct SolveParams {              // cheap to change between solves
    double scaling = 1.0;         // quad edge relative to the working edge; faces ~ 1 / scaling^2
    double anisotropy = 0.0;
    double guideStrength = 0.8;   // 0..1; 0 disables Flow and Loop
    bool keepOpenings = true;
    bool hasCutPlane = false;     // loops on this plane are never filled; "on" is defined in contract section 10
    double cutPlane[4] = { 0, 0, 0, 0 };  // nx, ny, nz, d: n.p = d
};

struct IslandInfo {
    size_t inputTriangles = 0, workingTriangles = 0, outputFaces = 0;
    double inputArea = 0.0;
    bool failed = false;
    std::string message;
    bool sharpEdgesDropped = false;   // has a mesh, but the core gave up its sharp edges to get one (contract 7.4)
};

struct SolveResult {
    std::vector<Vec3> vertices;
    Faces faces;                  // 3 or more corners
    std::vector<IslandInfo> islands;
};

struct CoreError : std::runtime_error { using std::runtime_error::runtime_error; };

typedef std::function<void(double fraction, const char* message)> ProgressFn;  // 0..1 per call, serialised

enum Capability : unsigned { CapFlow = 1, CapLoop = 2, CapDensity = 4, CapKeepOpenings = 8, CapCutPlane = 16 };

class CoreSession {
public:
    CoreSession(std::vector<Vec3> vertices, Faces triangles, std::vector<CoreStroke> strokes);
    ~CoreSession();
    CoreSession(const CoreSession&) = delete;
    CoreSession& operator=(const CoreSession&) = delete;
    void setProgress(ProgressFn progress);
    void buildWorkingMesh(const WorkingParams& params);           // may be called again
    void solve(const SolveParams& params, SolveResult* result);   // repeatable; same input, same output
    double workingEdgeLength() const;
    size_t workingTriangleCount() const;
    void workingMesh(std::vector<Vec3>* vertices, Faces* triangles) const;
    static unsigned capabilities();
    static void setThreadCount(size_t threads);   // 0 = all cores; call once, before the first session
private:
    struct Impl;
    std::unique_ptr<Impl> m_impl;
};

}
```

Failures throw `CoreError`. An island that fails is reported in `islands` and does not throw. Input is already clean and
normalised: finite, indexed in range, consistently wound, no edge with more than two faces.

`setThreadCount` keeps a `tbb::global_control` alive for the rest of the process. It is the only way for the wrapper to serve
`--threads`: the wrapper includes no TBB header.

**S1's version** (`core_api.cpp` over the unmodified core): `buildWorkingMesh` stores the parameters, `solve` runs the whole
`AutoRemesher::remesh()` on a new object, `capabilities()` is 0, strokes and the opening and cut options are ignored. Slower
but with the same meaning, so E2 can write everything against it. `setThreadCount` really works.

The three working-mesh queries (`workingEdgeLength`, `workingTriangleCount`, `workingMesh`) are valid after
`buildWorkingMesh` in E1's version. In S1's version they are valid only after the first `solve`, from the isotropic mesh the
core keeps, and give 0 or empty before it. **The wrapper therefore calls them only after `solve`.** `--dump-dir` and
`working_triangles` in the report use them.

### 10.3 E1: changes to the core

Port `prototypes/framefield-guidance/guides_prototype_full.patch`. The copy of `guides.h` in `guides_src/` lacks the
`conformalField` member that the patch uses; take the version inside the patch. Drop the experiment switches (`loopMode` 0
and 1, `traceStroke`, soft iso-line rows, `debugFields`, `settingsSmooth`).

| # | File | Change |
|---|---|---|
| 1 | `autoremesher.*` | split `remesh()` after the isotropic phase; keep the island contexts as state, so that `solve` can run repeatedly |
| 2 | `guides.*` | stroke projection, falloff, loop embedding; replace the brute-force searches by the box tree and return the face index |
| 3 | `framefield.cpp` | guide rows with a **fixed target in all five solver rounds** (the curvature rows are reset to the previous solution each round); curvature damped inside the radius; loop edges treated as hard edges |
| 4 | `singularitysimplifier.*` | protection 1: guided faces, and faces where painted size changes, are frozen |
| 5 | `quadparameterizer.*` | protection 2: guide weight in the curl-correction regulariser; protection 3: data weight times `1 + boost * influence`; loop edges as integer constraints; absolute base size |
| 6 | `quadextractor.*` | held curves: vertices on an embedded loop slide only along it; opening classification (contract section 10) |
| 7 | `parameterizer.cpp`, `autoremesher.cpp` | density sizing in both the resampler and the quad size, renormalised to keep the total count; size term in the frame-field transport |
| 8 | `singularitysimplifier.cpp:164` | upstream bug: compare the absolute dihedral angle |
| 9 | `framefield.cpp:154` | divide certainty by its 95th percentile, clamped to 1, not by the maximum: one spike switched curvature off |
| 10 | `parameterizer.cpp:262-279` | percentile reference instead of the mean curvature, then renormalise so that the average quad area is unchanged: one fin triangle cut 2262 quads to 270 |
| 11 | everywhere | per-vertex and per-hole text on stderr only when `RETOPRO_ENGINE_LOG=1` |
| 12 | `autoremesher.cpp` | added by E3 (organic core): a parameterization that is out of scale (more than 24 integer cells per working triangle, or a value that is not finite) is solved once more without sharp-edge constraints, and the island fails if that is out of scale too. Without it the engine did not return at `--sharp-angle 0` (contract 6.1, "Small sharp angles") |

As built in the organic core (figures in `engine/UPSTREAM.md`): changes 8 and 9 were measured and **not adopted**
(more irregular vertices on the cube; worse flow and loop figures); of change 10 only the renormalisation is in, the
curvature reference stays the mean. Beyond this table the core has rim repairs at openings and at the symmetry cut
(among them the corner where the cut meets the rim of an opening, which the extraction rounds off: UPSTREAM change
20), loop protection in four clean-up passes, a "pocket rule" for small holes beside a rim (a pocket runs along less
than half of the boundary; judged by the boundary and not by the hole's length since UPSTREAM change 19, because a
toothed opening has a boundary more than twice as long as its rim), and the fix of an upstream fault
(`fixHoleWithQuads` added its last quad twice).

Mapping, with `s = guideStrength`, stroke strength `t`, geometric falloff `f = (1 - (d/r)^2)^2`:

- influence `= t * f`, used for damping, freezing (above 0.25) and boost;
- row weight `= 0.1 * 300^s * influence` (0.8 gives 9.6, the study's tested 10);
- `boost = 10 * s^5.4` (0.8 gives 3.0, 1.0 gives 10);
- no hard locking for Flow strokes: a weight of 10 was as good [STUDY].

**Known limit: a steep stroke beside a cut** (review round two, measured, not repaired). On the half of a symmetric
mesh the cut is a boundary: the field is locked along it and the cover has it as a grid line. A Flow stroke at 45
degrees that ends 3 quad edges from the cut on either side (`EngineSymmetry.test_strokes_on_both_sides`) is followed by
the frame field and not by the cover: the turn of 45 degrees has only those 3 edges to happen in, and at a data weight
of 4 to 1 the least squares puts the misfit onto the stroke, evenly along it (13 to 18 degrees in each tenth of the
stroke, not only at its ends). [Organic engine, capsule at 4000 quads, flow error of the report: with symmetry 21.6,
the half alone 21.3, the whole capsule without symmetry 10.4. Row weight times 10: 20.6. `boost` times 10 (30 at 0.8):
13.5 with symmetry and 4.7 on the whole capsule; times 30: 10.7 on the half alone.] So the weight to change is
`boost`. It was left as it is because ten times the boost costs the count on guided, symmetric meshes: of 63 runs (two
heads and the cape with strokes, 4000 to 6000 quads) 3 ended more than 15% from the count (43 to 49% in two of them,
where the fit refused every nearer solve, for its coverage or its join at the plane) against none, and the mean miss
went from 3.8% to 4.7%.

Rules:

- **Smooth strokes inside the engine**, with the filters and constants of contract section 7.3: the strong one (2 rounds of
  16 passes) for the tangents, the light one (1 round of 6 passes) for the positions of loops. `h` is the average edge of the
  working mesh here and the nominal quad edge in the wrapper; they differ by less than 10%. Changing a constant on one side
  needs a REQUEST for the other. Without the filter, jitter of a quarter edge raised the error from 3 to 19 degrees.
- Project after isotropic remeshing, never by input face index. Use the normals: a candidate face whose normal opposes the
  sample's normal is rejected. Then flood over face adjacency, so that a stroke does not pass through a thin wall.
- **Islands:** each sample belongs to the island with the nearest accepted face, and a stroke is split where that changes.
  A stroke on an eyelid must not grab the eyeball.
- Loop strokes also act as Flow strokes around themselves.
- An open loop stroke that ends within 0.6 edges of a boundary uses a boundary vertex as its end and moves it only along
  the boundary. Mirrored rings depend on this.
- Priority: sharp edges and boundaries, then guides, then curvature.
- Protecting loops inside the dozen clean-up passes is optional. Do it only if the thresholds in 12.4 are not met.

### 10.4 Density

A Density stroke is a painted area. For a surface point `p` with distance `d` to the stroke of radius `R` and multiplier `m`:

```
w = 1 - smoothstep(0.8 R, 1.2 R, d)
log size(p) = min over finer strokes (t * w * ln m)  +  max over coarser strokes (t * w * ln m)
```

Samples whose normal opposes the surface normal at `p` are skipped. The multiplier goes into the resampler's target lengths and
the quad size field, both renormalised, so painting moves quads around instead of adding them.

**Renormalise once over all islands, never per island.** The prototype does it per island, and then paint that covers a whole
separate part (an eyeball, teeth, a horn) is cancelled by its own normalisation [ARCH: a small sphere beside a large one,
painted completely at 0.5, got 264 faces instead of 250; about 3.2 times as many were due]. So: after the islands are built
and before the isotropic phase, compute one factor from the area-weighted sum over all islands and apply it to every target
length. Before the parameterise phase, compute one factor over all working meshes and pass it, with the absolute base size,
to each `Parameterizer`. The renormalisation of adaptivity (change 10) may stay per island. The transport term `4 * dual *
(logSize[b] - logSize[a])` is needed: without it 0.35 gave 0.57 to 0.71. "Coarser" stays experimental.

### 10.5 E2: wrapper pipeline

Files in `engine/cli`: `main.cpp`, `options.*`, `platform.*`, `rpmesh.*`, `rpguides.*`, `events.*`, `json_writer.h`,
`clean.*`, `symmetry.*`, `fit.*`, `surface_index.*` (closest point), `strokes.*` (the filter of contract 7.3), `measure.*`,
`pipeline.*`. S1 creates only `main.cpp`, `platform.*`, `rpmesh.*` and `events.*`.

**`platform.*` holds everything that differs between systems**, so that E4 finds it in one place: the environment variable
for Accelerate (macOS only), UTF-8 arguments, opening files through the wide API, `replaceFile` (`rename`, or `MoveFileExW`
with `MOVEFILE_REPLACE_EXISTING` on Windows), and `writeLine` for stdout, which writes, flushes, checks and calls `_exit(4)`
on failure (contract sections 2, 9 and 12). Write both branches from the start, although only the POSIX one can be run here.
`sameFile` (two paths, one file: `stat` and inode, or `GetFileInformationByHandle` on Windows) serves the rule of
contract 6.1 that a result must not be written over an input.

1. Platform setup, emit `start`, then parse options, `setThreadCount`.
2. Read and validate: format, sizes, indices, finiteness. A bad index would crash the core.
3. Clean: weld at `1e-6 * diagonal`, but never farther than 1% of the median edge of the file (a stray vertex far away
   must not weld the model itself). The weld's grid starts at the median of the vertices on each axis and its cell
   numbers are signed, mixed into one key, and never serve as the mark of an empty slot; a vertex more than 2^52 cells
   from there joins only a vertex with exactly its coordinates. [With the grid at the corner of the bounding box,
   one vertex at 1e16 pushed every other cell number past 64 bits: SIGBUS, or one cell for a million vertices.]
   Drop degenerate and duplicate triangles; where an edge has more than two faces, keep
   the oppositely wound pair with the smallest dihedral and detach the rest; make winding consistent per component and
   outward by signed volume.
   **A flat triangle with three different corners is not dropped alone** (`closeCapSlits` in `clean.cpp`). One of its
   corners lies on its long side, a T-junction that boolean tools leave. Without it the long side has one face and so
   have the two short sides: a slit without width, which the core takes for an opening. So the face across the long
   side is split at that corner. [A bracket made with booleans, closed, 114 such triangles: six "openings" in the
   cleaned input before and a hole of 22 edges in the result that no warning named, because `new_openings` was then only
   said for a closed input (it now compares the openings, contract 7.4); two slits are left (caps whose long side has no single face) and the result is closed.]
4. Count components. `zero_area` when no component has an area above `1e-12` of its own diagonal squared (not of the
   file's: a stray triangle at 1e7 must not get a sound model refused). Above 5000: `too_many_islands`. Skip debris
   smaller than `4 e^2` before the core and record it: 300 small spheres were dropped silently, and a triangle soup
   ran for 78 s.
5. Normalise to longest side 2.0. Convert radii given in edges to lengths.
6. Symmetry cut, if any (contract section 11).
7. Fit (below).
8. Split polygons, mirror, undo the normalisation.
9. Measure: topology, coverage with lost patches, strokes, asymmetry. Write mesh, then report, then `done`. `--measure-only`
   runs steps 2 to 4 and 9 with the given mesh as the result.

**Capabilities.** `flow`, `loop`, `density` and `keep_openings` follow `CoreSession::capabilities()`; `fit` is always listed;
`symmetry` is listed when the core reports `CapCutPlane`. If the wrapper can cut but the core cannot protect the cut, it
still tries and relies on the fallback, which is how E2 tests symmetry against the snapshot.

**Fitting.** With `N'` the target for the part being solved (`N`, or `N / 2` with symmetry). The core takes a triangle target
of twice the quad count, as upstream's own interface does:

```
T = 2 N';  s = 0.88;  rebuilds = 0       # the core returns about 75% of the target at scaling 1 on smooth shapes
for i = 1 .. --fit-iterations:
    solve(s); n = final face count; c = coverage ratio
    f = flaws of the result: new openings (contract 7.4) + parts that lost their sharp edges
    if n > 0: remember the candidate; those with c >= --min-coverage are preferred, then those with f == 0 and
              |n / N - 1| <= 0.15, then the smallest |ln(n / N)|; of two hits with flaws the later one is taken
              only when it has fewer, or as many and fewer boundary edges
    hit = n > 0 and |n / N - 1| <= tolerance
    if hit and c >= --min-coverage and (f == 0 or no new openings): stop
    if i is the last iteration: stop      # before changing s or rebuilding for nothing
    if hit and c >= --min-coverage:       # right count, but a hole: two solves beside the first such hit
        if retries == 2: stop
        retries += 1
        if retries == 1: s0 = s;  step = 1.03 if n >= N else 0.97;  s = s0 * step    # towards the count
        else:            s = s0 / step                                                # the other side of s0
        continue
    if hit:                               # right count, but parts are missing: a finer working mesh, same quad size
        if rebuilds == 2: stop
        T = 1.5 T;  s = s * sqrt(1.5);  rebuild the working mesh;  rebuilds += 1;  forget lo and hi
        continue
    lo = largest s so far with n > N;  hi = smallest s so far with n < N      # on this working mesh
    s = s * clamp(sqrt(n / N), 0.5, 2)
    if lo and hi exist, lo < hi, not (1.005 lo < s < hi / 1.005), and no larger s gave more faces than a smaller
       one on this working mesh:  s = sqrt(lo * hi)
    if (s < 0.6 or s > 1.6) and rebuilds < 2:
        T = T * (0.88 / s)^2;  s = 0.88;  rebuild the working mesh;  rebuilds += 1;  forget lo and hi
no candidate: `empty_result`
```

**Counts that move in steps** (review round two). A cover of few, large cells and the half of a symmetric mesh do not
give every count: the faces jump between two values, the step `sqrt(n / N)` from either of them leads to the other, and
the fit went to and fro between the same two results. So when two solves on one working mesh have the target between
them and the step leads back to one of them or past it, the next solve is half way between: the geometric mean of the
two scalings. [Hard core, `assets.cube(40)` with symmetry and the Hard Surface values at 2000: solves 2904, 1664, 2400,
1664, result 2400 before; 2904, 1664, 2400, 2088 now. Plate sliver of `tests/stress/hard_surface.py` at 500: 606
before, 519 now. Organic core, the blob's two eye rings with their copies at 1000: 1116, 876, 1130, 876 before; 1116,
876, 1012 now.] The two solves say where the target lies only while the count falls as the scaling grows. Where it goes
up and down, the plain step stays. [Hard core of round one, bracket of `hard_surface.py` at 500: 695 faces at 0.88, 934
at 1.04, 219 at 1.42; the plain step finds 447 at 0.94, half way between 1.04 and 1.42 the fit ended at 695.]

**Flaws.** A hole that the extraction leaves on a thin part (an ear, the rim of a cape) comes and goes with the scaling,
and so does nothing else that the fit knows. A result with a new opening, or with a part that lost its sharp edges
(`IslandInfo::sharpEdgesDropped`), therefore loses against one without that is within 15% of the count, and a hit with
a new opening gets up to two more solves 3% beside it: one towards the count and past it, and, when that one has a
flaw too, one on the other side of the hit. [Organic core, 63 symmetric runs of two heads and the
cape with strokes at 4000 to 6000 quads: holes in 5 runs before, in 1 now; thin plate at sharp angle 60 and 80,
eight runs: holes in 5 before, 4 now. The price is more solves where the hole stays: the plate at 60 degrees and
3000 quads takes 4 instead of 2, the eight runs together 17 to 20 s instead of 13.5.] A second solve on the same side closed nothing that the first had left, so the second one lies on the other side.
[Hard core, thin plate with the Hard Surface preset at the addon's default of 5000 quads: 4829 faces with a hole of
78 edges and 5206 with a hole beside it before; with the third solve of this kind 4968 faces and closed, on the hard
core of round one and on the one of 2026-12-24 alike. The 48 runs of `tests/stress/hard_surface.py` on the hard core
of round one: results unchanged, 62.4 s before, 62.7 and 67.0 s after (two runs).] When a solve beside the hit has a flaw too, the hit
stays unless the other has fewer flaws, or as many and fewer boundary edges: its count is no reason to change.
[Stairs of the stress corpus at 5000: one hole of 13 edges in the hit, one of 17 beside it.]

For targets above 50000 use at most 2 solves. The first guess and limits may be tuned, but only by rules that do not depend on
time. The study saw scaling 0.92 give 3032 for 3000 in one step. That a finer working mesh brings lost parts back is [ASSUMED].

**With symmetry a solve can be unusable**: the join failed (contract section 11, step 5) or the mirrored half does not cover
the source. The fit of the half then ends when nothing usable came before, and the whole mesh is solved without symmetry
with the solves that are left. One exception, added by E3: **after a failed join the half gets one more solve**, once per
fit and only when an iteration is left: at the next `s` of the loop above, or at `1.03 s` (count at or above the target) or
`0.97 s` (below) when the count was a hit, since the loop would otherwise repeat the same solve. [Organic core, blob with
its three Loop rings and their copies at 4000: fallback before, mirrored now. A half blob with its rim in the plane at
4000: the same. At 2000 the second solve fails as well and the fallback is taken.] Lost coverage gets no second solve.

**For developers, not part of the contract:** with the environment variable `RETOPRO_ENGINE_DUMP_SOLVES=<existing folder>` the wrapper writes the mesh of every fit solve there as `solve-<n>.rpmesh` (`n` from 1 over the whole run; world units, polygons split; with symmetry the half before it is mirrored and joined), and says on stderr when it cannot.

### 10.6 Building while both sides change

- S1 finishes with `tools/build-engine.sh snapshot`: a copy of `engine/src`, `engine/include` and
  `engine/third_party/isotropicremesher` in `engine/build/core_snapshot/`.
- **E2** builds with `--core-root engine/build/core_snapshot`. It never sees E1's edits.
- **E1** builds the separate CMake project `engine/dev` (the live core plus `core_driver.cpp`). It never sees E2's edits. The
  driver is `prototypes/framefield-guidance/driver.cpp` on top of `CoreSession`: OBJ and `.strokes` in, `<out>_quad.obj` and
  `<out>_iso.obj` (from `workingMesh`) out, so that the study's `measure.py` runs on it unchanged. The `.strokes` format gets
  a kind `density`, whose weight column holds the size multiplier. A `keep=1` and a `cut=nx,ny,nz,d` argument set the opening
  options.
- **E3** builds the live tree of both. Its first task is to make that compile and to bump the capabilities.
- **Since both cores ship** (10.1), the two core agents work side by side, one per core. Each core and target has its
  own CMake tree and its own program names, so both can build in one folder at the same time without seeing each
  other: `--core organic` and `--core hard` (10.7). Each agent installs only its own engine (`--core X --install`) and
  runs only its own half of the engine suite (`tools/run-tests.sh engine --core X`, 12.4). A change to `engine/cli`
  rebuilds both engines, so its owner builds and tests both.

### 10.7 `tools/build-engine.sh`

```
tools/build-engine.sh [build|snapshot] [--core organic|hard] [--core-root DIR] [--build-dir DIR]
                      [--target cli|driver] [--config Release|Debug] [--universal] [--no-accelerate]
                      [--no-fma] [--install]
```

Default: `build --build-dir engine/build/default --target cli --config Release`, no install, **both cores**.
`--no-accelerate` (macOS) leaves out Apple's Accelerate and solves with Eigen, as on Windows and Linux.
`--no-fma` rounds after every multiplication and addition, as every x86-64 build does; by default an arm64 engine
fuses them and makes other meshes (docs/BUILDING.md, Rounding).

cmake and ninja are **started** to test them (`cmake --version`, `ninja --version`), not merely looked for: first those on
`PATH`, then those of the project's own virtual environment, which is `engine/build/venv` on macOS and
`engine/build/venv-<system>` elsewhere (`venv-linux-x64`, `venv-windows-x64`), because a container may share the folder
with its host. When they do not run there either, the environment is created again with pip (`venv --clear`), which is
local to the project: its cmake is a script with the absolute path of its Python, so it is still there but does not run
after the project folder was moved. A CMake tree that was configured in another place (the folder was moved, or a
container shares it) is deleted and started again, with a line that says so.

| Call | Core folder | Programs in the build folder | `core` |
|---|---|---|---|
| `--core organic` | `engine/` | `retopro-engine`, `core_driver` | `organic` |
| `--core hard` | `engine/hard/` | `retopro-engine-hard`, `core_driver-hard` | `hard` |
| neither `--core` nor `--core-root` | both of the above, organic first | all of the target | |
| `--core-root DIR` | `DIR`, for example `engine/build/core_snapshot` or `engine/variants/E1b` | `retopro-engine`, `core_driver` | `custom` |
| `--core X --core-root DIR` | `DIR` | those of `X` | `X` |

- `--target cli` (default) builds the engine from `engine/CMakeLists.txt`; `--target driver` builds
  `<core folder>/dev/core_driver.cpp` from `engine/cmake/driver/CMakeLists.txt` (the driver of `engine/dev` when the
  core folder has none, as a snapshot). The CMake tree is `<build-dir>/cmake-<target>-<core>`, so every core and target
  can share one build folder, and two calls for different cores may run at the same time.
- `--install` copies the engines of the call to temporary names in `addon/retopro/bin/<platform>/` and renames them, so
  running tests never see a half-written file. It happens only after every engine of the call has compiled: when one of
  the two fails to build, neither installed file changes. It needs a named core (a `custom` engine is never installed)
  and `--target cli`. It **also builds the core drivers** of the same cores into the build folder, before anything is
  copied, so that the engine tests find drivers with the same core inside (12.1) and a driver that does not compile
  leaves the installed engines alone.
- `snapshot` copies the organic core (`engine/src`, `engine/include`, `engine/third_party/isotropicremesher`).

```
tools/build-engine.sh build --install                       # both engines, installed side by side, and both drivers
tools/build-engine.sh build --core hard --install           # one engine
tools/build-engine.sh build --core hard --target driver     # engine/build/default/core_driver-hard
tools/build-engine.sh build --core-root engine/variants/E1/engine --build-dir engine/build/EJ/a    # an archive
```

CMake settings from `prototypes/build-headless/src/CMakeLists.txt`: C++14 for the core and C++17 for the wrapper, static
**oneTBB 2023.3.0** (vendored, trimmed to `CMakeLists.txt`, `cmake/`, `include/`, `src/tbb/`, `integration/`, licence files),
Accelerate on macOS, `-O3 -funroll-loops`, LTO, hidden visibility, deployment target 11.0. Vendor from Eigen only `Eigen/` and the
`COPYING.*` files, not `bench/` (GPL) or `unsupported/`. Never copy anything from old AutoRemesher tags, which are GPL.

## 11. Features that cross modules

| Feature | Guides (A3) | Generate (A4) | Engine | UV (A5) |
|---|---|---|---|---|
| Symmetry | mirrored copies, also of the parts of crossing strokes (8.4 step 7) | passes the plane; warns when `mirror_x` is on but `symmetry_x` is off | half mesh, mirror, fallback (contract 11) | uses the same `extract` |
| Loop strokes | red, ring closes itself, halves drawn from two views join | sent as LOOP | embedded edge path plus integer constraint | become seams when `use_loop_seams` |
| Flow strokes | blue | sent as FLOW | direction rows plus three protections | orient islands |
| Density | green, width = area | sent with world radius | section 10.4 | not used |
| Seams | yellow, halves join | not sent | not used | forced seams |
| Results that are out of date | `fingerprint` | `stale`, compares guides and source | not involved | `stale`, compares seams |
| Lost surface | nothing | red box for `incomplete`, yellow for `low_coverage` and `new_openings` | coverage, lost patches (contract 7.3) | not involved |
| Openings | nothing | passes the switch | classification (contract 10) | boundaries are borders |

The one source of truth for "is this object still there" is `core.scene.alive`, for "is this the current result" the scene's
`links`, and for "has it changed" `mesh_bridge.fingerprint`. No package invents its own.

Symmetry needs three things from E1: loops at the cut plane are never filled, open loop strokes may end on a boundary, and
boundary vertices stay where they are. Until E3, only cuts with more than 65 output edges work.

## 12. Tests

### 12.1 Running

```
tools/run-tests.sh [--own PATHS] unit | addon | addon/test_uv | engine | e2e | all   [-k PATTERN] [--core organic|hard]
tools/run-tests.sh stress [--core organic|hard] [--out DIR]
```

Any single module works too, for example `engine/test_cli` or `addon/uv_spec`, and several suites or modules can be named
in one call. `-k PATTERN` runs only the tests whose name contains the pattern. The script calls
`tools/blender-isolated.sh --python-exit-code 1 --python tests/run.py -- <suite>` with a new temporary profile that it deletes
afterwards; the environment is passed through.

**A suite is two kinds of files.** `test_*.py` are the tests of the package's own builder and its checker. `*_spec.py`
(`tests/addon/<package>_spec.py`, `tests/engine/test_contract_spec.py`) are specification tests that an independent
author wrote from PLAN, this file and the contract alone, without reading the code; each docstring names the section it
checks. A whole suite runs both. When a specification test fails, the documents decide whether the code or the test is
wrong; a test that goes beyond the documents is marked `AMBIGUOUS` in its file. During the build phase the addon ones had
names that the runner did not pick up, so that they could not disturb the builders.

**`--own`** is compulsory for A1 to A8. `PATHS` is a comma-separated list relative to `addon/retopro/`, for example `--own
guides` or `--own bake,workers/bake_worker.py,workers/bakelib.py`. The script builds a temporary addon folder from
`tests/out/skeleton/retopro`, replaces the named paths by the live ones, links the live `bin/`, and passes the folder to
`run.py` in `RETOPRO_TEST_ADDON`. So an agent tests its own work against S2's stubs and never sees the half-edited files of
the others. S2 creates the skeleton as its last step: a copy of `addon/retopro` without `bin/`. Without `--own` the live tree
is used: that is for S2 and I1. The live paths are copied, not linked, because a worker finds its neighbours through
`realpath`. **`--own` and the skeleton belong to the build phase.** The skeleton is not kept up to date with later changes
to `core/`, so from integration on every run uses the live tree.

**The engine suite runs once per guides core.** `tools/run-tests.sh engine` runs both halves, `--core organic` or `--core
hard` one of them (the table in 12.4). The runner gives each half its programs in the environment:

| Variable | Default in a half |
|---|---|
| `RETOPRO_TEST_CORE` | the core of the half, `organic` or `hard`. Set by the caller, it does the same as `--core` |
| `RETOPRO_TEST_ENGINE` | the installed engine of that core: `addon/retopro/bin/<platform>/retopro-engine` or `retopro-engine-hard` |
| `RETOPRO_TEST_DRIVER` | the driver of that core: `engine/build/default/core_driver` or `core_driver-hard`. Without one the driver tests are skipped |

A caller who sets the engine or the driver names the programs under test, and then neither default is filled in:
`RETOPRO_TEST_ENGINE=$PWD/engine/build/E2/retopro-engine tools/run-tests.sh engine/test_cli --core organic`. A path that ends
in `.py` is started with Blender's Python, so `tests/fake_engine.py` can stand in for the engine in the protocol tests.
Engine tests also run inside Blender's Python, because numpy is there. The exit code is non-zero on failure and when no
test ran.

**Engine and driver must have the same core inside**, because the finer rows of 12.4 are measured with the driver alone.
`engine/cmake/core.cmake` puts a hash of the core's sources and of the options that change results into every program, and a half with driver tests fails as
`<core>_DriverMatchesEngine` when the two default programs differ. `tools/build-engine.sh build --install` builds both. Two
programs from before the hash give only a note.

**`stress`** runs `tests/stress/hard_surface.py --check` with the hard-surface engine and `tests/stress/run_corpus.py --quick`
with each engine, or only what belongs to `--core`. It fails when one of them does. It takes minutes, so it is not part of
`all`, and it is named alone. Results go to `--out`, by default `tests/out/stress`. Both programs start the engine under
the crash guard of `run_corpus.py` (its class `Engine`), with 300 s (`stress` gives the corpus 120 s) and 16 GB as limits;
`tests/unit/test_stress.py` checks that.

### 12.2 `tests/run.py` and `tests/harness.py`

- `run.py` enables the addon without installing it: it creates an in-memory extension repository `retopro_dev` whose
  `custom_directory` is the parent of the addon folder (`RETOPRO_TEST_ADDON`, by default `addon/retopro`), then
  `addon_utils.enable('bl_ext.retopro_dev.retopro')`. [ARCH: works under `--factory-startup`, gives real package names, and
  writes nothing to the source folder.] **Never remove that repository through Blender's operators: that deletes the source
  folder** [STUDY]. The unit and engine suites load core modules on their own, so that a broken package cannot stop them.
  A unit test file that needs the enabled addon is listed in `needs_addon()` of `run.py`: `test_harness.py`, and
  `test_core.py`, which checks the names, defaults and shared lookups of sections 5 to 9 in the live packages and S2's
  Verify list, and is therefore the first thing to run after any change to `core/`.
- `harness.py`:

```python
class RetoProTest(unittest.TestCase)            # clean scene per test; asserts no job and no job directory is left
    self.ctx                                    # bpy.context
    def viewport(self)                          # temp_override with a 3D viewport; gpu.init() done
    def draw_wizard(self) -> list               # runs the panel with a checking fake layout
    def run_modal(self, operator, events) -> set      # drives invoke() and modal() with fake events
    def use_fake_engine(self, mode: str = 'ok') -> None          # both engines become tests/fake_engine.py
    def use_real_engine(self, core: str = 'organic') -> None     # skips the test when that engine is not installed
    def assert_source_untouched(self, obj)      # context manager: mesh_hash, matrix, modifiers, materials
    def assert_preferences_untouched(self)      # context manager, see below
    def delete_like_user(self, obj) -> None     # bpy.ops.object.delete(), see 5.3
    def make_low(self, source, quads=2000, uv=True) -> Object    # role, source, link, scale 1, RetoProUV by smart_project
    def make_bake(self, low, maps=('NORMAL',)) -> dict           # tiny images on disk plus a valid bake_json
```

- `use_fake_engine` and `use_real_engine` end with `probe_engine(force=True)`, which asks both engines.
- **Two engines** (3.5). `use_fake_engine` sets both overrides (6.7): the stand-in for the organic engine is started with
  `--fake-core organic`, the one for the hard-surface engine with `--fake-core hard`, so a test can tell from the command
  line which one a job started. A failure mode is the mode of both. A test that needs them to differ (one missing, one
  that names the wrong core) sets `RETOPRO_ENGINE_CMD` or `RETOPRO_ENGINE_HARD_CMD` afterwards and calls
  `probe_engine(force=True)`; both variables are restored after each test. `use_real_engine(core)` removes both overrides,
  so that the addon finds the installed engines itself, skips when the engine of `core` is missing and fails when it does
  not start. A test of a real engine also sets `generate.surface_type`, because that is what chooses the engine.
- `engine_binary()` is `RETOPRO_TEST_ENGINE` or the installed `retopro-engine`, as before there were two.
  `engine_binary('organic')` and `engine_binary('hard')` never give the engine of another core: `RETOPRO_TEST_ENGINE`
  stands for the core that `RETOPRO_TEST_CORE` names (`tests/run.py` sets both for each half of the engine suite, 12.4),
  and for the organic one when that variable is unset; the other core's engine is the installed one.
- Further helpers: `pick_source(obj)`, `tmp(name)` (a folder that the test removes), `job_dirs()`, and the module functions
  `addon_module(name)`, `screen_text(drawn)`, `texts(drawn)`, `engine_binary()`, `core_driver()`, `python_executable()`.
  `make_low` also sets the wizard's source when none is set.
- The fake layout checks every icon, property, operator and argument against Blender, fails on any write to
  `scene.retopro` during `draw`, and rejects `layout.panel()` and `panel_prop()` inside a box, row or column (7.1).
- `assert_preferences_untouched` compares a recursive dump of `bpy.context.preferences` without the test repository and the
  addon entry, checks that `preferences.is_dirty` has not changed, and that no `userpref.blend` was written to the profile.
- `assets.py`, numpy only, returning `(co, tris)` and strokes as `Stroke` lists: `sphere`, `capsule`, `blob` (head-like),
  `cube`, `bowl` (one opening), `eye_in_head` (two islands), `two_spheres` (radius 1 and 0.3, apart), `thin_plate`, `dirty`,
  `sculpt(n_tris)`, each with the strokes of `prototypes/framefield-guidance/scenes.py`; plus `to_object(name, co, tris)`.
  Stroke builders take `radius_in_edges=None` (a number replaces the scene's world radius and sets RADIUS_IN_EDGES, for FLOW
  and LOOP only: DENSITY keeps its world radius, as the addon sends it) and `jitter=0.0` (Gaussian noise, in quad edges,
  fixed seed). Also `sculpt_color(co)`, `sculpt_object(name, n_tris)`, `mirrored(stroke)`, `make_stroke(...)` and
  `eyeball_centre()`. `bowl`, `eye_in_head`, `two_spheres`, `dirty` and the density strokes have no model in the study's
  `scenes.py`; they were defined from this text.
- **`eye_in_head` has one eyeball, in the mirror plane, sunk into the forehead**: two islands and exact symmetry in x were
  both asked for, and an eye on one side would break the symmetry.
- **The study's blob faces +X and is mirror-symmetric in Y**, but the addon mirrors across X. `assets.py` turns `blob`,
  `eye_in_head` and `sculpt`, with their strokes, by `(x, y, z) -> (y, -x, z)`: the face looks along -Y and the shape is
  exactly symmetric in local X [ARCH: every vertex has its mirror vertex].
- `sculpt(n_tris)`: the turned blob, subdivided to at least `n_tris`, displaced along its normals by a sum of sines that is
  an even function of x, amplitude 0.5% and wavelength 3% of the diagonal, with a point colour attribute `Col` = `0.5 + 0.4 *
  sin(4 * position)` per channel.
- `sculpt_strokes()`: LOOP rings around both eyes and the mouth (the study's three rings); one FLOW line down the side of the
  head at positive x, from above the ear to the jaw; one DENSITY stroke across the mouth, multiplier 0.5, crossing the plane
  in its middle; one SEAM line down the back at x = 0 from crown to base. All given by formula and projected with the blob's
  own displacement function.
- `fake_engine.py`: a Python script with the engine's command line. It decimates nothing: it writes a coarse UV-sphere-like
  quad mesh fitted to the input's bounding box, a complete report with one entry per stroke, and events. `RETOPRO_FAKE_MODE`:
  `ok`, `partial`, `gaps` (exit 0 with `low_coverage` and one lost patch), `unfollowed`, `error`, `crash`, `slow`, `no_done`,
  `no_start` (kills itself before `start`), `old_protocol`. It answers `--version`, except in `no_start`, and
  `--measure-only`, and rejects bad input with the contract's codes. It names no core, like an engine from before there
  were two, unless its command line begins with `--fake-core NAME`: then `"core": NAME` is in the `--version` line, in
  the `start` event and in the report, as with the real engines (contract 6.1, 6.2, 7.1). Any name is taken, so that a
  test can play a wrong program. `crash` dies from SIGUSR1, because macOS writes a crash
  report into the user's Library for SIGABRT and SIGSEGV; the job then says "crashed (SIGUSR1)". `RETOPRO_FAKE_SECONDS` sets
  how long `slow` takes, and `RETOPRO_FAKE_STDERR` how many lines it writes to stderr.

### 12.3 What the addon agents run against

The other feature packages are S2's skeleton (12.1). S2 implements the read-only lookups for real (section 13, S2), so
`make_low` and `make_bake` are enough to test the later steps without A4, A5 and A6.

| Agent | Until E3 finishes |
|---|---|
| A1, A2, A3 | no engine needed |
| A7 | `make_low` and `make_bake` |
| A8 | the installed S1 engine, only to see that it starts after installation |
| A4 | the fake engine for reports, strokes, partial and error cases; the installed S1 engine for real meshes; the real QuadriFlow |
| A5 | meshes built in the test (QuadriFlow or S1 engine) and `Stroke` lists from `assets.py`, by replacing `guides_api.extract` |
| A4, A5 | tests of `stale` and of small loops replace `guides_api.fingerprint` and `guides_api.loop_radii` |
| A6 | `make_low`, or the same meshes with `uv.smart_project` |

### 12.4 Engine acceptance (E3)

Guided and unguided runs with the same binary, target counts 2000, 4000, 8000, presets neutral and ORGANIC, metric code
`tests/engine/guide_metrics.py`. **Every guided scene runs twice: with the scene's world radius and with 5 quad edges**
(RADIUS_IN_EDGES), which is what the addon sends by default. Both must pass.

**With two cores** (10.1; the owner's decision in PLAN section 1) the table below is unchanged, and so are its numbers:

- A row counts for the core that the Surface Type switch sends that kind of mesh to. The hard-surface rows are for the
  **hard core**: `tests/stress/hard_surface.py --check` (sharp edges kept, closed thin parts with a sharp rim) and the
  HARD_SURFACE row of the table. Every other row is for the **organic core**, and for the hard core too wherever the
  judge's verdict (`engine/build/EJ/VERDICT.md`) shows that it meets the row today: it must not get worse.
- **Both cores hold the robustness rows on every input**, because the owner can send any mesh to either core: no crash,
  no run that never ends, a valid result or an honest error, and a truthful report (the rows on coverage, bad inputs,
  closed input, repeat runs and non-manifold edges, `Fuzz` in `test_cli.py`, and `tests/stress/run_corpus.py`).
- Nobody drops or loosens a row. A miss is reported with its number and its core.

**The engine suite has a half per core.** `tools/run-tests.sh engine` runs both, the organic one first, in one process;
`--core organic` or `--core hard` runs one, and works with a single module and `-k` as well:

| Half | Engine (`RETOPRO_TEST_ENGINE`) | Driver (`RETOPRO_TEST_DRIVER`) | Files |
|---|---|---|---|
| organic | installed `retopro-engine` | `engine/build/default/core_driver` | `tests/engine/test_cli.py`, `test_contract_spec.py`, `test_acceptance.py`, `test_extraction_rules.py`, `test_core_guides.py` |
| hard | installed `retopro-engine-hard` | `engine/build/default/core_driver-hard` | `tests/engine/test_cli.py`, `test_contract_spec.py`, `test_acceptance.py`, `test_extraction_rules.py`, and the files of `tests/engine/hard/` |

- `test_extraction_rules.py` holds the rules of the quad extraction that the two cores share (corners of an open
  boundary, parts joined by a thin neck, flat sides at plain proportions, the teeth of an opening). Where the cores are
  held to different figures (the organic core keeps no sharp edges) the file says so; it reads the core from
  `RETOPRO_TEST_CORE`. A shared file must not have the name of a file in `tests/engine/hard/`: both would be the module
  `hard.<name>`.
- The wrapper and contract files are loaded once per half, as the modules `organic.test_cli` and `hard.test_cli`, so
  every result line names its core. After the runs come one line of counts per core and one line per failed test.
- `tests/engine/hard/` holds the hard core's own driver tests with their helpers (`core_scenes.py`, `guide_metrics.py`):
  copies of `engine/variants/E1b/tests/engine`. Its `guide_metrics.py` is that core's own implementation; the one in
  `tests/engine/` is the reference that agrees with the wrapper's report (the row "Report against `guide_metrics.py`").
- The runner sets `RETOPRO_TEST_CORE` to the half's core, and `CoreName` in `test_cli.py` fails when the engine under
  test says another one. A driver that has not been built is not an error: the half prints "driver: none" and skips the
  driver tests. Build it with `tools/build-engine.sh build --core X --target driver`.
- A caller who sets `RETOPRO_TEST_ENGINE` or `RETOPRO_TEST_DRIVER` names the programs under test, and then neither is
  filled in. With `--core X` that is the half of X with those programs; without `--core` it is one run of the files in
  `tests/engine/`, as before there were two cores (the fake engine and a `--core-root` build are tested this way).
- **Every engine start in a test has a time limit**, after which the test kills the engine (SIGKILL) and fails: 60 s for
  a fuzzed mesh, 180 to 900 s elsewhere. So the suite ends by itself also with a core that does not return.
  `SharpAngle` in `test_cli.py` is the test of the rule "small sharp angles" of contract 6.1: sharp angles of 0 to 4
  degrees on the blob, cube and sphere, 180 s per run (1 to 10 s on a quiet machine).
- **`test_acceptance.py` holds the rows that need core and wrapper together**, run as the addon runs the engine (files
  written by `core/exchange.py`): the report against `guide_metrics.py` (5 scenes, world radius and 5 edges, 4000),
  count, closed input, non-manifold edges and coverage of six closed scenes (unguided at 2000, 4000, 8000 neutral and
  4000 ORGANIC; guided at 4000 with both), symmetry on the turned blob, the stroke that lies 80% on the other side,
  `eye_in_head` with `--fit-iterations 1`, and the 1.3M-triangle run. `thin_plate` is not among its closed scenes: a
  closed thin part with a sharp rim is hard-surface work. Two symmetry cases beyond the table are there as well, because
  both cores must hold them: the blob's three Loop rings with their copies at 2000, 4000 and 8000, and half models whose
  rim lies in the plane (cube, capsule, blob), which must come out closed.
- `tests/stress/hard_surface.py --check` and `run_corpus.py --quick` are run by `tools/run-tests.sh stress [--core
  organic|hard] [--out DIR]` (12.1), which is named alone and is not part of `all`. By hand they take one engine each:

```
tools/blender-isolated.sh --python-exit-code 1 --python tests/stress/hard_surface.py -- \
    --engine $PWD/addon/retopro/bin/macos/retopro-engine-hard --check --json engine/build/<agent>/hard_surface_hard.json
python3 tests/stress/run_corpus.py --engine $PWD/addon/retopro/bin/macos/retopro-engine-hard --quick --timeout 120 \
    --out engine/build/<agent>/stress_hard
```

| Check | Pass |
|---|---|
| Flow error, capsule helix | median at most 12 degrees, worst 15; unguided above 35 |
| Flow error, sphere S-curve | median at most 6, worst 12 |
| Flow error, blob rings as Flow | median at most 12, worst 20 |
| Loop coverage, capsule ring | median at least 0.95 |
| Loop coverage, blob rings | median at least 0.90, worst 0.70 |
| Loop coverage, band round the cube, HARD_SURFACE | at least 0.90 |
| Density 0.5 and 0.35 at 8000, sphere and blob | achieved at most 0.70 and 0.50 |
| Density on a whole separate part: `two_spheres` at 4000, the small one painted at 0.5 | its median edge is at most 0.70 of the unpainted value |
| Hand-drawn strokes: sphere S-curve as FLOW and as open LOOP at 5000, jitter 0.27 quad edges | reported `followed` |
| Report against `guide_metrics.py` | flow error within 0.5 degrees, loop coverage within 0.02 |
| Face count, all closed scenes, guided and unguided | within 15% of the target |
| Closed input | no boundary edges, no `new_openings` |
| Input with openings of its own (`--measure-only`, and `thin_plate` with a hole) | `new_openings` for a hole that is not at an opening of the input, none for the input's own rims |
| An open tube whose result has a slit or a bite that runs into its rim, or a hole that touches the rim in one vertex (`--measure-only`) | `new_openings`; none for a rim that is one or three quads short (`Measure.test_new_openings_that_run_into_a_rim` in `test_cli.py`) |
| A hole with a toothed outline (16 or 20 teeth of 30 to 35%) in a curved sheet, 500 to 1500 quads | the opening is kept: two boundary loops, no vertex in the hole (`MissingCapabilities.test_toothed_opening_is_kept` in `test_cli.py`) |
| Boxes whose sides are round fractions of the longest one, 3000 and 8000 quads | irregular vertices and triangles limited (`FlatSides` in `test_cli.py`) |
| The hard-surface engine with the Hard Surface preset: cube and `thin_plate` at 2000, 4000, 8000, with and without symmetry, and at 5000 (the addon's default) without | closed, coverage 0.97, count within 15% except the misses named in `HardSurfacePreset` (PLAN section 7) |
| Adaptivity, Anisotropy and Guide Strength, 0 or 0.1 against 1 | the result changes in the direction of the setting's meaning (`Settings` in `test_acceptance.py`) |
| A Loop ring on the rim of an opening (open tube, bowl), and the same ring drawn twice, Organic preset, 2000 to 8000 quads | no folded face, the rim at most 15% longer than without the stroke, no more triangles or poles than one ring gives, stroke `followed` (`RingsOnRimsAndPaths` in `test_acceptance.py`) |
| A Loop ring on the outline of a jagged opening (an icosphere of 20480 or 81920 triangles without the faces of a cap, three cuts each), Organic preset, 5000 quads | as the result without the stroke: at most 2 more folded faces and triangles, the rim at most 15% longer, the same openings, no `new_openings`; the stroke is not `ignored`, and `strokes_not_followed` is sent where it is `not_followed` (`RingsOnRimsAndPaths.test_ring_on_a_jagged_rim`; an expected failure of the hard-surface core) |
| A sphere of 20480 triangles with 1% of noise, sharp angle 30, 3000 and 5000 quads | done within 60 s, closed, coverage 0.97, count within 15%, no solve of more than four times the target, `sharp_edges_dropped` from the organic engine (`SharpAngle.test_rough_surface` in `test_cli.py`; an expected failure of the hard-surface core, which is not done in that time at 3000) |
| The blob's two eye rings with their mirrored copies, symmetry, 1000 quads | count within 8%, no two solves at nearly the same scaling (`Symmetry.test_count_that_moves_in_steps` in `test_acceptance.py`; an expected failure of the hard-surface core, which ends 9.6% off) |
| `bowl`, keep openings 1 and 0 | rim open; rim closed when at most 65 edges |
| Symmetry on the turned blob, plane 1,0,0,0, at 1000, 3000, 8000 | `applied`, no `symmetry_failed`, watertight, vertex set mirrors exactly |
| Symmetry with a flow stroke that lies 80% on the negative side, sent with its mirrored copy | the copy is `followed` or `partly` |
| Symmetry on the open `bowl` with its Loop ring, Organic preset, 2000 to 8000 quads, at 4000 and 6000 with the ring's mirrored copy too | `applied`, no `symmetry_failed`, no `new_openings`, one boundary loop, vertex set mirrors exactly, count within 15% (`Symmetry.test_open_bowl_with_a_ring`; organic engine) |
| Symmetry on an exactly symmetric sphere with debris on one side (a small ball, a stray triangle) | `asymmetry` below 1e-6, no `asymmetric_source`, `applied` (`Symmetry.test_debris_does_not_make_the_source_asymmetric` in `test_cli.py`) |
| `eye_in_head` with and without a ring on the lid, both with `--fit-iterations 1` | the output component nearest the eyeball centre has identical vertices and faces. With fitting the ring may change the global scaling, which is not a fault |
| Coverage | at least 0.97 on good scenes, no `low_coverage`; exit 5 when a third of the area is lost |
| Coverage of a result with one bump cut out (`--measure-only`) | exit 0, `low_coverage`, a lost patch at the right place |
| Repeat runs, and threads 1 against all | identical bytes |
| Bad inputs (contract 7.4) | right code, no crash, no output file |
| One vertex of a sphere at 1e12 to 3e38 on an axis; a stray triangle 1e7 or 1e20 away from a sound model | exit 0 without a crash; the stray triangle does not make the job `zero_area` (`Cleaning` in `test_cli.py`) |
| Non-manifold edges | 0 unguided; guided at most 4 and reported |
| 1.3M triangles to 10000 quads | under 15 s |

Missed thresholds are reported with numbers, not hidden by changing the test.

**Not in this table, and checked by `tests/stress/hard_surface.py --check` for the hard core:** unguided sharp edges,
flat panels and holes of hard-surface parts. The only HARD_SURFACE row of the table is a guide loop round the cube, and
10.3 does not ask the organic core to hold real sharp edges on the output (change 6 names only embedded loops); it does
not hold them, which is why Hard Surface work goes to the other core. `hard_surface.py` has eight formula scenes with
a metric for it and its `THRESHOLDS`; `tests/stress/HARD_SURFACE_BASELINE.md` says where they come from (what Blender's
QuadriFlow reaches on the same scenes). Still open there: the HARD_SURFACE sharp angle of 60 degrees (9.2) cannot see a
flat 45-degree chamfer.

### 12.5 End to end (I1): `tests/e2e/test_full_path.py`

One headless test with the real engine, driven through the operators and `step_next`, checking gating at each step:

1. `sculpt(300000)` with its colour attribute, as a rotated, non-uniformly scaled object, saved .blend in a temp folder.
2. Use Selected, Check, ORGANIC, Next.
3. `sculpt_strokes()` through `add_stroke`; save, reload, strokes still there; Next.
4. Generate 5000 with symmetry: `symmetry.applied` is true and there is no `symmetry_failed`; count within 15%, coverage at
   least 0.97, no `low_coverage`; at least two of three rings `followed`, the flow line `followed` or `partly`; stats drawn;
   nothing is stale.
5. Next is locked before UVs. Unwrap: no flipped faces, overlap 0, seams along at least 80% of the seam stroke.
6. Bake all four maps at 1024: files exist, right size and depth, none constant, miss ratio below 0.02.
   Colour within 2/255 of the formula of `Col` on average.
7. Preview in all modes. The test does not call Open Folder, or replaces `bpy.ops.wm.path_open`: the operator works in
   background mode too (7.3) and would open a window of the system. Go back to Guides, add a stroke, Next: GENERATE is
   marked out of date. Start Over keeps low and guides, and the source is visible.
8. The whole test runs inside `assert_source_untouched` and `assert_preferences_untouched`. No files outside the temp folder and
   profile. No job directory left.

Also: a second source picked after Fix on the first one is the one that gets remeshed; regenerate with a backup copy of the
low in the scene; cancel during Generate and during Bake, a run with the QuadriFlow worker, and the installed zip (A8's tool)
running step 4.

**The two Surface Types.** Both guides cores ship (PLAN section 1), so the suite walks the wizard once for each. Steps 1
to 8 run with Surface Type Organic and must be made by `retopro-engine`. A second, shorter walk (`HardSurfacePath`) takes
the bracket of `tests/stress/hard_surface.py` with a rigid transform: Use Selected, Check, the HARD_SURFACE preset, Next
twice (no strokes), Generate 5000, Unwrap. It must show that

- the program that was started is `retopro-engine-hard`, the report says `core` `hard`, the stored `addon.core` is
  `hard`, and the screen says "Made by the Hard Surface engine";
- the count is within 15%, coverage is at least 0.97, and the result is closed;
- the sharp edges were kept, by `hard_surface.measure` on the result in the space of the source, where the scene's
  feature curves are known by formula, with that file's own thresholds for the bracket: coverage at least 0.95, median
  distance at most 0.08 and 95th percentile at most 0.20 of an output edge, and nothing in `misses`;
- the UV map has no flipped and no overlapping faces.

In both walks the report is compared with the mesh in the scene (faces, quads, boundary and non-manifold edges), and the
command line of every job is recorded, so that "which engine ran" is seen and not believed.

**Files.** `test_full_path.py` has `FullPath` (steps 1 to 8), `HardSurfacePath` and `Also` (the further cases, without the
zip). `test_installed_zip.py` builds the zip with `tools/build_extension.py` from the two engines under test, has Blender
install it into an empty profile, and starts a second Blender in that profile with `installed_run.py`: step 4 for
Organic and the Hard Surface generate, each with the engine that was unpacked from the zip, and the checks of the lists
above on what it wrote. A third run there (`workers`) is for the two programs that are child Blenders: Generate with
QuadriFlow, Auto Unwrap, a bake of all four maps and the preview, with both workers started from the installed folder.
`e2e_measure.py` holds the two models and the measurements, and is used on both sides. Every walk prints one line
`E2E <name>: {...}` with what it measured.

### 12.6 Where PLAN section 6 is tested

| Acceptance criterion | Test | Owner |
|---|---|---|
| Flow error, loop coverage, count within 15% | `tests/engine/test_acceptance.py` | E3 |
| No silent loss of surface | same (coverage rows), `test_generate.py` (red and yellow box), `test_full_path.py` | E3, A4, I1 |
| Identical output on repeated runs | `test_cli.py`, `test_acceptance.py` | E2, E3 |
| Full wizard path headless | `tests/e2e/test_full_path.py` | I1 |
| UVs without flipped or overlapping faces | `test_uv.py`, `test_full_path.py` | A5, I1 |
| Non-empty normal, height, AO and colour maps | `test_bake.py`, `test_full_path.py` | A6, I1 |
| Original mesh never modified | `assert_source_untouched` in `test_source.py`, `test_generate.py`, `test_bake.py`, `test_full_path.py` | A2, A4, A6, I1 |
| Blender preferences never modified | `assert_preferences_untouched` in `test_guides.py` (draw and finish) and `test_full_path.py` | A3, I1 |
| Zip builds and validates; licences bundled | `test_packaging.py`; `tests/e2e/test_installed_zip.py` (the zip of the real engines, installed, generating with both) | A8, I1 |
| CI for three platforms | `.github/workflows/build.yml`, syntax check; it has never run on GitHub (`docs/BUILDING.md`) | E4 |

## 13. Work packages

Every report ends with: files written, commands run and their results, REQUESTS, UNTESTED, deviations.

### S1 engine-scaffold

- **Goal:** the unmodified core builds from the repository and runs behind the contract.
- **Owns:** everything marked S1 in 3.2.
- **Do:** vendor the core from commit 1068b15 and the third-party code (10.7); write CMake, `core_api.h` exactly as in 10.2,
  the plain `core_api.cpp` with a working `setThreadCount`, the minimal wrapper (`platform.*` as in 10.5; all options
  accepted except `--measure-only`; mesh reading and writing, `bad_mesh` and basic validation of indices and finiteness,
  normalisation, polygon splitting, events, report with real `output` counts, one `ignored`/`unsupported` stroke entry per
  record of the guides file, and `null` for anything not measured yet, exit codes 0 to 4 and 6), `build-engine.sh`; install
  arm64; make the snapshot. Stub `engine/dev`.
- **Start from:** `build-headless.md`, `core-pipeline.md` sections 5 and 7, `prototypes/build-headless/src`,
  `prototypes/core-pipeline/src/engine.cpp`.
- **Verify:** clean build from scratch; the test vector of contract section 4; sphere and Suzanne-like meshes; wrong magic,
  short file, bad index and NaN give exit 3 with the right code; a usage error still prints `start` first; the engine ends
  when its stdout is closed; `otool -L` shows only system libraries; two runs, and `--threads` 1 and 0, give identical files.
- **Done:** `tools/build-engine.sh build --install` works on a clean checkout and `retopro-engine --version` prints valid JSON.

### S2 addon-skeleton

- **Goal:** an addon that registers, shows six navigable steps and has every interface of sections 5 to 9.
- **Owns:** everything marked S2 in 3.2.
- **Do:** `core/` complete. Every feature package with full `props.py`, all operators registered (stubs report "Not
  implemented"), a working `STEP` (`stale` returns `''`) and `api.py`. **These lookups S2 implements for real, as
  specified**, because other packages need them in their tests: `source`: `get_source`, `get_engine_input`, `prepared_state`,
  `source_key`, `input_key`; `guides`: `ensure`, `has_strokes`, `counts`, `stroke_ids`, `is_drawing`; `generate`: `report`,
  `unfollowed`; `uv`: `uv_layer`, `has_user_work`; `bake`: `last_bake`, `map_info`, `missing_files`. The rest is neutral
  (`extract` gives `[]`, `loop_radii` gives `{}`, `fingerprint` gives `''`). The shell in `wizard/` navigates. Test harness,
  assets, fake engine, `dev_install.py`, `run-tests.sh` with `--own`. **Last step:** copy the finished addon to
  `tests/out/skeleton/retopro`.
- `dev_install.py --profile DIR` symlinks the source into a local extension repository of that profile. Without `--profile` it
  only prints the manual steps for the owner's own Blender and changes nothing.
- **Start from:** `extension-arch.md`, `prototypes/extension-arch/dev/retopro_proto`, `tests/run_tests.py`,
  `prototypes/bake-api/bakelib.py` for `raster.py`.
- **Verify:** `run-tests.sh unit` and `addon` pass; register, unregister, register again; `extension validate`; job runner against
  every fake mode, including kill and 10000 lines on stderr. With a small test operator on `JobOperator`:
  - the source is deleted like a user would (5.3) during a job and between steps: the job fails with a deleted message, the
    SOURCE step locks;
  - `job_start`, `job_finish` or `job_failed` raises `RuntimeError`: no job, timer or directory is left, and the next run works;
  - Edit Mode or another scene when the process ends: the result arrives only after leaving it; Esc still cancels;
  - `job_confirm` returns text: `invoke` calls `confirm_job` and does not start; `execute` never asks.

  Also: two files loaded in a row still run the handlers; the low is duplicated and the copy renamed to sort first:
  `find_low` returns the original, and `None` after the original is deleted; engine status for a missing file, a file that is
  not an executable, `no_start`, and `old_protocol`; both buttons of the preferences with and without their files; every
  asset turned as in 12.2 is symmetric in x; `--own` with a syntax error in another package still passes.
- **Done:** all names in sections 5 to 9 exist and import; the skeleton is in place.

### E1 engine-guides-core

- **Goal:** Flow, Loop and Density in the core, repeatable solves, opening and cut-plane rules, upstream fixes (10.3, 10.4).
- **Rely on:** `core_api.h`, prototype patch. Build with `--target driver`.
- **Start from:** `framefield-guidance.md` in full, `core-pipeline.md` sections 4 and 6, `scenes.py`, `scenes2.py`, `measure.py`.
- **Order:** split `remesh()` and prove that output is unchanged; Flow; Loop; openings and cut plane; Density; upstream fixes
  one at a time, each measured before and after, dropped if it worsens the metrics.
- **Verify:** the study's figures are reached again with real TBB, at the scene's radius and at 5 quad edges; the jitter
  test; `eye_in_head`; `thin_plate` with a stroke on one side; `two_spheres` with the small one painted at 0.5 (its median
  edge at most 0.70 of the unpainted one, 10.4); repeated `solve` calls equal fresh ones; the half blob at 1000 and 3000
  quads keeps its cut open with the 0.25 edge rule of contract section 10.
- **Done:** thresholds of 12.4 for flow, loop, density and openings hold in the driver; `UPSTREAM.md` lists every change.

### E2 engine-cli-robustness

- **Goal:** the full wrapper of 10.5 and the contract, against the core snapshot.
- **Rely on:** `core_api.h` only. Do not include other core headers except `Vector3`, and no TBB header.
- **Start from:** `core-pipeline.md` sections 3, 5 and 7, `build-headless.md` sections 5, 6 and 8,
  `prototypes/build-headless/scripts` (`make_bad.py`, `fuzz.py`), `measure.py` for the definitions.
- **Verify:** every error code, and every reject rule of contract sections 4 and 5; `start` before a usage error; stdout
  closed by the reader ends the process with 4 or SIGPIPE; scaled by 1e-4 and 1e4 gives the same face count as unscaled
  within 5%; 30% flipped faces and one fin triangle now work; count within 15% on closed meshes; with `--measure-only`: a
  flat quad grid with known lines (0, 22.5 and 45 degrees, exact coverage 1.0), the same lines as FLOW with jitter of 0.27
  quad edges (still `followed`; a jittered LOOP cannot be, on a grid that was not solved from it, see contract 7.3), a
  grid with a hole of 2% of the area (`low_coverage` with the right centre, `lost_patches`), a sphere
  with one face removed (`new_openings`); symmetry with cuts above 65 edges, and the fallback below; strokes across the plane
  and centre lines (contract 11 step 2); 60 fuzzed meshes, no crash.
- **Done:** `tests/engine/test_cli.py` passes with the snapshot, except tests marked "needs live core".

### E3 engine-integration-tests

**Changed by the owner's decision that both cores ship** (PLAN section 1; 10.1, 12.4). The package is now three:

- **E3 plumbing** (done): `tools/build-engine.sh --core`, the core name in the wrapper and the contract, both engines
  installed, the engine suite with a half per core, and a baseline list of the failing tests of each core.
- **E3 organic core**: owns `engine/src`, `engine/include`, `engine/dev`, `engine/third_party/isotropicremesher` and
  `tests/engine/test_core_guides.py` with `guide_metrics.py`, and, after the plumbing, the wrapper `engine/cli`. Builds
  with `--core organic`, tests with `tools/run-tests.sh engine --core organic`.
- **E3 hard core**: owns `engine/hard` and `tests/engine/hard/`. Builds with `--core hard`, tests with
  `tools/run-tests.sh engine --core hard` and `tests/stress/hard_surface.py --check` (12.4).
- The files that both halves use (`engine/cli`, `engine/CMakeLists.txt`, `engine/cmake`, `tools/build-engine.sh`,
  `tests/run.py`, `tools/run-tests.sh`, `tests/engine/test_cli.py`, `test_contract_spec.py`) have one owner at a time,
  the owner of the wrapper; the other agent sends a REQUEST. A change to any of them is built and run for both cores.

**State of the organic half after E3 (2026-12-23).** Two tests of `tools/run-tests.sh engine --core organic` fail, both
in `test_contract_spec.py`, both for both cores, and neither is a row of 12.4 as the table words it:

- `EngineGuidance.test_hand_drawn (kind='loop')`: loop coverage 0.739 on the raw jittered points, `partly`. On the
  stroke as the addon resamples it the engine reports 0.97 to 0.99, `followed`. The row needs its input defined by the
  owner (raw points or the addon's resampled stroke).
- `EngineSymmetry.test_strokes_on_both_sides`: the capsule's 45 degree helix, drawn on the dropped side and sent with
  its copy at 4000: flow error 21.6 degrees against 20, `not_followed` (17.5 with `--guide-strength 1`, 18.9 at 8000;
  10 to 14 without symmetry). The stroke runs 3 to 9 quad edges beside the cut at 45 degrees to it, and the cut must be
  an edge loop. The row of 12.4 itself (a stroke 80% on the other side, with its copy) passes in `test_acceptance.py`.

Changed by E3 in the wrapper, for both cores: the corner of an opening at the cut, flat triangles at T-junctions
(10.5 step 3), the same-file rule (contract 6.1), a mesh that the plane does not cut, the stricter join check and the
second solve after a failed join (contract 11; 10.5). In the organic core: change 12 of 10.3.

Each of the two does what the list below says, for its core and its rows of 12.4.

- **Goal:** one engine that meets 12.4. Owns all of `engine/`, `tests/engine/`, `tools/build-engine.sh`.
- **Do:** build live core and wrapper together, capabilities, acceptance suite, fix what fails, tune the fit constants and
  presets (REQUEST for changes to A4's table or A3's default influence; the automatic radius of the contract must stay equal
  to it), install the binary, tell what thresholds are missed.
- **Verify:** the whole engine suite, the study's unguided inputs, timing.
- **Done:** suite passes or each miss is documented with numbers; the installed binary reports all capabilities.

### E4 engine-crossplatform-ci

- **Goal:** portable build and CI. Owns `engine/`, `.github/`, `docs/BUILDING.md`, `tools/build-engine.sh`.
- **Do:** universal2 (`-DCMAKE_OSX_ARCHITECTURES="arm64;x86_64"`); MSVC with `/bigobj`, `/fp:precise` (`/fp:fast` can break
  the finiteness checks), static runtime, `wmain`, wide file access; check the Windows branch of `platform.*` line by line,
  because it has never been compiled: no `setenv`, `MoveFileExW` with `MOVEFILE_REPLACE_EXISTING`, `_exit(4)` when stdout is
  gone (there is no SIGPIPE), stdout in binary mode; `long` is 32 bits on Windows (`positionkey.h`), use `int64_t`; Linux in
  a manylinux container with static libstdc++ and `x86-64-v2`. Workflow: build three platforms, run a smoke test on each (it
  also overwrites an existing output file and closes the reading end of stdout), call `build_extension.py` per platform,
  upload zips and the matching source archive.
- **Verify:** universal binary under Rosetta; the non-Accelerate path locally, including the acceptance suite; workflow syntax.
- **Done:** CI file complete; `BUILDING.md` states plainly that Windows and Linux have not been run.

### A1 wizard-ui

- **Goal:** the panel of 7.1 with correct gating. Owns `wizard/`, `tests/addon/test_wizard.py`.
- **Rely on:** `core.steps`, `core.runtime`, the stubs.
- **Start from:** `extension-arch.md` sections 3 and 4, its `ui.py`, the fake layout test.
- **Verify:** reachable and complete for all combinations of blockers; jumping back and forth; exceptions in hooks and in
  `stale`; job display and Cancel with the slow fake engine, also while a finished job waits for the user to leave Edit Mode;
  invalidation; a step that is out of date gets the warning icon and its notice, and Next stays unlocked; the source deleted
  like a user would; every icon and property exists.
- **Done:** all states draw through the checking layout; nothing is written during `draw`.

### A2 source-prep

- **Goal:** screen 1 and 9.1. Owns `source/`, its test.
- **Start from:** `extension-arch.md` section 6, `diagnose.py`.
- **Verify:** all defects of `dirty` are found and fixed; source untouched; Multires level restored; 1M triangles checked in
  under 2 s; a changed mesh invalidates the health cache. Fix A, then pick B: `get_engine_input` returns B and the copy is
  gone, by the object field as well as by Use Selected. Fix A, then edit A: `prepared_state(refresh=True)` is `STALE` and
  `get_engine_input` returns A. Move A after Fix: the copy follows and stays `OK`. Source deleted like a user would: the
  blocker says so. The preset callback calls `apply_preset` once (with a replaced `generate_api`).
- **Done:** screen complete and tested.

### A3 guides

- **Goal:** screen 2 and section 8. The only package that touches the Grease Pencil API. Owns `guides/`, its test.
- **Start from:** `strokes-api.md` in full, `retopro_guides.py`, `t_guides.py`, `last.py`.
- **Do first:** `api.py` with `add_stroke` and `extract`, because A5 and I1 depend on it.
- **Verify:** real brush strokes through `bpy.ops.grease_pencil.brush_stroke` in the viewport override for all four types;
  erase; stamping when settings change between strokes; save and reload; scaled and rotated source; occluder; run off the
  silhouette; everything restored on finish, also after leaving the mode by hand, after save and reload while drawing, and
  after undoing past the start of drawing; undo of a stroke; `assert_preferences_untouched` around draw and finish. Joining:
  two half rings drawn from opposite views of a capsule give one closed stroke with both ids in `member_ids`; the cases that
  must stay apart (8.4 step 3). Mirroring: an open flow stroke with 80% of its length at negative x arrives with its full
  length on the positive side; a centred ring and a centre line get no copy; half a ring up to the plane becomes one closed
  ring; an off-centre ring gives the warning.
- **Done:** `extract` output passes `write_guides` and `read_guides` unchanged; UNTESTED lists mouse and tablet feel.

### A4 generate

- **Goal:** screen 3, 9.2 and the QuadriFlow worker. Owns `generate/`, `workers/quadriflow_worker.py`, its test.
- **Start from:** `extension-arch.md` sections 3, 5 and 6, `op_remesh.py`, `quadriflow_worker.py`.
- **Verify:** all fake modes; the S1 engine with rotated, scaled and mirrored sources (error below 1e-4 of the diagonal in
  world space), also when the source or the low is moved between two runs and the source during one; regenerate keeps the
  object and leaves a duplicated low unchanged; a failed run keeps the old result; cancel; source and low deleted like a user
  would during the run; QuadriFlow with tiny edges and with symmetry on a rotated source; command line for every setting.
  Presets in both directions, and `apply_preset(context, 'CUSTOM')` changes nothing. `job_confirm` has text for a user UV
  map, a hand-marked seam and an edited low, and is empty after an untouched Generate. A stale fixed copy is refused. The
  too-small-loop warning: the blob rings at 2000 (all three) and at 8000 (none). An added stroke makes the result stale, and
  a new run clears it. `gaps` shows the yellow box. Texts for a missing, a blocked and a mismatched engine. Statuses reach
  all members of a joined stroke.
- **Done:** works with fake and S1 engine and needs no change when the guided engine arrives.

### A5 uv

- **Goal:** screen 4 and 9.3. Owns `uv/`, its test.
- **Start from:** `bake-api.md` section 2, `uvtest.py`.
- **Verify:** sphere, capsule, blob, cube, bowl, two islands, and a torus (handles are untested in the study): no flipped or
  overlapping faces; seam and loop strokes become seams within one edge; a flow stroke makes its island vertical within 10
  degrees; user maps and hand-made seams survive; 10000 quads in under 15 s; auto unwrap, add a user map, Use My UVs:
  `uv_layer()` returns the user map; a changed seam stroke makes the step stale and a new unwrap clears it; the checker
  leaves the material slots as they were.
- **Done:** `validate` is ok on all test meshes.

### A6 bake

- **Goal:** screen 5, 9.4 and 9.5. Owns `bake/`, `workers/bake_worker.py`, `workers/bakelib.py`, its test.
- **Start from:** `bake-api.md` in full, `worker.py`, `bakelib.py`, `gap.py`.
- **Verify:** height against ray-cast truth below 1e-3 of the diagonal (the 99th percentile over random texels); the
  two-finger scene without wrong hits; a non-uniformly scaled source; colour within 1/255 for a flat base colour at
  metallic 0 and 1 (every texel) and for a known colour attribute (on average, because it varies inside a texel), and
  `color_approximate` for a mixed shader; AO of a convex sphere at the origin is 1.0 everywhere, and not
  constant on `sculpt`; both conventions; PNG16 and EXR scale values; cancel leaves the output folder empty; a failing map
  gives a partial result that still unlocks Next; low with a modifier. Merging: Normal, then only AO: both are there; change
  the UVs, bake AO: only AO remains. A deleted file is reported on entering the step and does not lock it. `draw` and
  `blocker` work with the output folder removed. Switching to a manual cage fills in the automatic values.
- **Done:** all four maps correct from the operator in blocking and modal form.

### A7 result-materials

- **Goal:** screen 6 and 9.6. Owns `result/`, its test.
- **Rely on:** `bake/api.py` (S2's version is complete) and `harness.make_bake`.
- **Start from:** `bake-api.md` sections 4 and 5, `build_material` in `bake3d.py`.
- **Verify:** node links per mode; never both effects; switching ten times leaves no extra nodes, modifiers or materials;
  rendered comparison of low, NORMAL and high at low resolution; leaving DONE in `DISPLACEMENT` mode leaves no RetoPro
  modifier, and coming back restores it; the level limit at 5000 and 100000 quads; a missing map file is reported; Start Over
  in both forms: the source is visible and selectable afterwards, a duplicated low survives `delete_results`.
- **Done:** all modes work with any subset of maps.

### A8 packaging-docs

- **Goal:** a legal, installable package and documentation. Owns the files marked A8, including the manifest.
- **`tools/build_extension.py`:** `--platform macos|windows-x64|linux-x64 --engine PATH [--engine-hard PATH] --out DIR [--addon DIR] [--blender
  PATH]`. Copies the addon to a staging folder (from `--addon DIR`, by default `addon/retopro`; the tests pass
  `RETOPRO_TEST_ADDON`) without tests, caches or other platforms' binaries, puts both engines in `bin/<platform>/` (3.5):
  the organic one from --engine, the hard-surface one from --engine-hard or from the folder of --engine; fails when one is
  missing, is for another platform, or both are the same file, sets
  `platforms` (`macos-arm64` and `macos-x64` for macOS), copies `docs/USER_GUIDE.md` to `USER_GUIDE.txt` in the staging
  folder, fails when `LICENSE`, `THIRD_PARTY_NOTICES.txt`, `licenses/` or the user guide is missing, runs `extension
  validate` and `extension build` through `blender-isolated.sh` when it is available [ARCH: works], and names the zip
  `retopro-<version>-<platform>.zip`. Standard library only, and it runs on Python 3.9.
  - "When it is available": when `tools/blender-isolated.sh` or Blender itself is missing, as on a CI runner, the tool packs
    a zip with the same contents by itself and warns on stderr that Blender has not validated it. A Blender that was named
    with `--blender` or `BLENDER` and does not exist stops the build.
  - It replaces the one `platforms` line of the manifest, creates `--out` when it is missing, and may be run again into the
    same folder. It uses a temporary Blender profile of its own, never the caller's.
  - It reads the header of the engine file and refuses one that is not a program for `--platform`. **A macOS package
    always lists `macos-arm64` and `macos-x64`**, also when it is packed with the local arm64-only engine (3.5); the tool
    warns about that, and only packages with the universal engine are for release.
- **Legal:** `license-audit.md` sections 7 and 8. Manifest lists only `SPDX:GPL-3.0-or-later`. Say where Eigen's source is.
  Adjust the TBB notice to oneTBB 2023.3.0, Apache-2.0. Do not ship `ACKNOWLEDGEMENTS.html`. `licenses/` holds one file per
  vendored component (`AutoRemesher.txt`, `Eigen.txt`, `isotropicremesher.txt`, `meshoptimizer.txt`, `oneTBB.txt`); the two
  files by licence name that the audit suggests are inside `Eigen.txt` and `oneTBB.txt`. The notices include the two that
  the audit first missed, Eigen's `AlignedBox.h` and PNPOLY in `isotropicremesher/vector2.h`, and the "modified version"
  line of the SuperLU notice.
- **Docs:** README and user guide for artists, honest about the limits in PLAN section 2 (not an anatomy generator, loops not
  guaranteed below 3 to 4 quads radius, coarser is experimental, macOS signing; both documents name all four, and say
  that Windows and Linux are untested). The user guide needs a section **"Engine
  blocked"** (what Gatekeeper and SmartScreen show, how to allow the engine, then Try Again), because A4's message points to
  it, and one on drawing rings around limbs in two halves.
- **Verify:** zip installs into an isolated profile (check for the operator, because the installer returns 0 on failure), the
  engine starts after installation (`probe_engine` gives `OK`), tagline and permission text at most 64 characters. Contents
  of the zip: `LICENSE`, `THIRD_PARTY_NOTICES.txt`, `USER_GUIDE.txt`, one file in `licenses/` for each vendored component
  (AutoRemesher, Eigen, isotropicremesher, meshoptimizer, oneTBB), exactly one `bin/<platform>/` folder, no tests or caches.
- **Done:** the zip of the skeleton plus A8's files passes these checks. The Generate run with the installed zip needs A4 and
  is I1's (12.5).

### I1 integration

- **Goal:** 12.5 passes. Owns the whole repository.
- **Do:** first run every suite on the live tree without `--own`: the packages have never run together before. Then apply
  REQUESTS, write the end-to-end test, fix cross-module faults at their cause, correct these documents where the code rightly
  differs.
- **Done:** `tools/run-tests.sh all` passes with the installed engine; remaining limits are listed for the owner.

## 14. Pitfalls found by the study

| Pitfall | Handled in |
|---|---|
| Guides are undone by three later stages | 10.3, changes 4 and 5 (E1) |
| Curvature targets drift over the solver rounds; guide targets must stay fixed | 10.3, change 3 (E1) |
| Jittery strokes add dozens of irregular vertices | 10.3 rules (E1), light smoothing in 8.4 (A3) |
| Core reports success when parts are missing | coverage and lost patches, contract 7.3 (E2) |
| Quad count 34 to 83% of the request | 10.5 fitting (E2) |
| Bad index crashes, NaN gives nothing, tiny scale loses area | 10.5 steps 2 and 5 (E2) |
| Unwelded or flipped input breaks into thousands of islands | 10.5 step 3 (E2) |
| Openings up to 65 edges are closed, symmetry cuts too | contract 10 and 11 (E1) |
| Multithreaded Accelerate changes results | contract 12 (S1, E2, S2) |
| stderr can fill its pipe | two reader threads, 6.3 (S2) |
| Installer drops the executable bit | 6.7 (S2) |
| Installer returns 0 on failure | A8, E4 |
| Removing a custom-directory repository deletes the source | 12.2 (S2) |
| Child Blender may touch the user's profile | contract 12, 6.7 (S2) |
| `bpy` references die across events | 5.3 (all) |
| Delete leaves the object behind every pointer; duplicating copies `role` and `source` | `alive` and `links`, 5.3 and 6.1 (S2, all) |
| Assigning mesh data in Edit Mode does nothing and says nothing | the mixin waits, 6.5 (S2) |
| Handlers without `persistent` vanish at the first file load | 5.3 (S2) |
| Undo empties scene properties but keeps tool settings | two session records, 8.5 (A3) |
| A Multires fingerprint at the viewport level misses sculpting on higher levels and takes a level change for an edit | read at `total_levels`, as the engine gets it, 6.4 (review) |
| Blank brush draws invisible strokes; occluders catch strokes; frames hide guides | 8.1, 8.5 (A3) |
| Cage extrusion is local, ray distance is world | scale 1 on the low, 6.4 (S2), A6 |
| POSITION bake is multiplied by samples | 9.4 step 5 (A6) |
| Factory startup has a cube that shadows AO; the `DIFFUSE` colour pass is black for metal | empty scene, 6.6 (S2); emission, 9.4 step 7 (A6) |
| First Metal bake stalls | CPU only, 9.4 (A6) |
| ANGLE_BASED flips faces, CONVEX packing is slow, 8 UV maps at most | 9.3 (A5) |
| Normal map and displacement together count detail twice | 9.6 (A7) |
| QuadriFlow rejects short edges and is not repeatable | contract 13.2 (A4) |
| `Material.use_nodes` is deprecated | call it only when `node_tree` is `None` (A5, A6, A7) |

## 15. Risks and non-goals

### 15.1 Risks

| Risk | Consequence | Answer |
|---|---|---|
| Only smooth synthetic shapes were tested | guides may be weaker on real sculpts | `sculpt()` asset; owner tests two real sculpts (PLAN 7) |
| Loops drawn across the symmetry plane [ASSUMED] | rings may not close at the centre | E1 rule for boundary ends; per-stroke report; fallback |
| Fitting by scaling with guides and paint [ASSUMED] | more than 15% off | rebuild rule; honest `count_off_target` |
| Stroke joining was tried on synthetic arcs only | halves stay apart, or two strokes join that should not | the tolerances of 8.4 step 3; the unfollowed report; owner's hands-on test |
| The Windows branch of `platform.*` is written blind | the first CI run fails or an engine outlives Blender | all of it in one file; smoke test in CI (E4) |
| Half-mesh symmetry on asymmetric sculpts | the mirrored side misses the surface | `asymmetric_source` warning; the cage absorbs small differences |
| Interactive drawing, timers and redraw are unseen | surprises in the first real session | owner's hands-on test; UNTESTED lists |
| An arm64 Mac fuses multiply-adds, x86-64 builds do not, and the tests run on an arm64 Mac | Intel Macs, Windows and Linux get other meshes, and the hard core fails tests there that pass here | `tools/build-engine.sh --no-fma` rounds as they do; run the engine suite with it before a release (`docs/BUILDING.md`, Rounding) |
| Many strokes, high counts | seconds become minutes | cancel always works; guides use the box tree |
| Automatic seams on models with handles | overlaps | fallback ladder in 9.3 |
| Gatekeeper, SmartScreen, unsigned binaries | users cannot start the engine | `BLOCKED` status with advice and Try Again (9.2); user guide; owner decides on signing |

### 15.2 Not in version 1

Automatic detection of eyes or mouths; nested loops from one ring; guaranteed loops; reliable coarser density; symmetry in Y
or Z, or a choice of the source side; a mirrored second ring for a closed loop that crosses the mirror plane off-centre;
protecting loops in every clean-up pass; user-marked sharp edges as input; live flow preview; several retopology versions per
source; texture sets or UDIMs; GPU baking; Multires output; FBX or glTF export; a listing on extensions.blender.org; the
engine as an in-process library.
