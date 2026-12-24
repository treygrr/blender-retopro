# RetoPro: working rules

RetoPro is a Blender 5.3+ extension with a native C++ retopology engine. The owner's decisions are in
`docs/PLAN.md`; the design is in `docs/ARCHITECTURE.md` and `docs/ENGINE_CONTRACT.md`.

## Rules from the project owner

- **Never give a command a long timeout.** Do not pass a Bash `timeout` above 120000 ms (two minutes); a hook
  refuses such calls. Anything that may run longer (builds, test suites, sweeps, bakes) is started with
  `run_in_background: true` and no timeout, with its output going to a log file, and is then polled with short
  commands every 30 to 60 seconds: read the log so far, confirm it is still making progress, and stop it
  yourself if it is stuck or has clearly failed. Do not wait with a foreground `sleep` longer than 60 seconds.
- **Design questions and UI flows are run by the owner before they are built.**
- **Both implementations of the guides core are kept.** `engine/variants/E1` and `engine/variants/E1b` are the
  owner's archive of the two versions as delivered: read them freely, but never edit, move or delete them, and
  do not delete `engine/build/E1/final` or `engine/build/E1b/tree` either.
- **Both guides cores ship, chosen by mesh type** (the owner's decision of 2026-12-23 20:05, after a blind
  side-by-side comparison of results; it replaces every statement, in any task text or document, that one core
  is picked and the other dropped):
  - The **organic core** is E1. It lives in `engine/src`, `engine/include`, `engine/dev` and
    `engine/third_party/isotropicremesher`; its binary is `retopro-engine`.
  - The **hard-surface core** is E1b. Its live, editable copy is `engine/hard/` (the same layout: `src`,
    `include`, `dev`, `third_party/isotropicremesher`); its binary is `retopro-engine-hard`. The archive in
    `engine/variants/E1b` stays untouched.
  - Both are built behind the one wrapper in `engine/cli` and installed side by side in
    `addon/retopro/bin/<platform>/`. Each names its core in `--version`: `"core": "organic"` or `"core": "hard"`.
  - The Generate screen has a **Surface Type** switch (Organic or Hard Surface). The Organic and Hard Surface
    presets set it; flipping it by hand makes the preset Custom. The addon never runs the other core silently.
  - A fix that applies to both cores is made in both. `engine/build/OWNER_PICK` holds `BOTH`; the judge's verdict
    (`engine/build/EJ/VERDICT.md`) is advice and its measurements are a to-do list for each core.

## Safety

- Start Blender only through `tools/blender-isolated.sh` or `tools/run-tests.sh`, which keep it away from the
  owner's real Blender configuration. Never use the live-Blender MCP tools for development or tests.
- Never install anything system-wide. Never commit unless the owner asks.
- Do not provoke real crash signals (SIGABRT, SIGSEGV) in tests: macOS writes a crash report into the
  owner's Library for each one.
- Run an engine or a core driver on extreme, damaged or untried input only through the crash guard of
  `tests/stress/run_corpus.py` (its `Engine` class), with a time limit and a memory limit. That includes a new test
  run against an older engine.
- Crash reports were written in the night of 2026-12-24 by agents who did one of these, so never do them: starting
  a build with AddressSanitizer or ThreadSanitizer (their runtime crashes at start on this macOS, before any guard);
  running an x86_64 program with a guard library built for arm64 only (check with `lipo -archs`); giving Blender's
  QuadriFlow a mesh with tiny loose parts; touching an operator in a script after disabling the extension.

## Open defects (delete an entry when it is fixed and tested)

As measured by the independent verifier after the closing round of the review, on 2026-12-24 at 07:50 (its files
are in `engine/build/V4`; its report is `verdict` in `engine/build/recovery/review3-result.json`; the agents' full
reports of that round are in `reports6.json`; rounds one and two are in `review-result.json` with `reports4.json`
and `review2-result.json` with `reports5.json`). Suites then: unit 195, addon 1100 and e2e 12 pass; engine 873
pass, 5 fail. Snapshots of the sources, engines and package after each round are in `engine/build/snapshots`
(there are no commits to compare with). The review phase of PLAN section 5 ended with that round; what comes next
is the owner's hands-on check (`docs/HANDS_ON_CHECKLIST.md`) and the owner's decisions in PLAN section 7.

- **Five engine tests fail**, unchanged through all three rounds. No test is marked as an expected failure.
  - Both cores, `test_contract_spec` `EngineGuidance.test_hand_drawn` (loop): a raw jittered open Loop is only
    `partly` followed (coverage 0.739 organic, 0.735 hard). Strokes smoothed the way the addon sends them are
    followed. Whether the contract should say that strokes arrive smoothed waits for the owner.
  - Both cores, `EngineSymmetry.test_strokes_on_both_sides`: a steep Flow stroke beside the open cut of a half mesh
    is not followed (21.6 degrees; whole capsule 10.4). The frame field follows the stroke, the quad cover does not.
    Ten times the cover weight near strokes (`guideCoverBoost`) brings 13.5 degrees, but then 3 of 63 guided
    symmetric runs miss the count by over 15%: follow or count is the owner's choice (ARCHITECTURE 10.3).
  - Hard core, `hard/test_core_guides` `HandDrawn.test_jittered_s_curve`: 1 of 4 runs is `partly` (0.846, limit 0.85).
- **The hard core gives other results with x86-64 rounding** (Intel Macs; Windows and Linux compute the same way,
  measured here as x86_64 with the Eigen solver under Rosetta). The organic core passes and fails the same tests
  either way. The hard core fails four more: a thin neck at 300 quads gives 404 faces
  (`JoinedParts.test_two_spheres_on_a_thin_neck`, in `hard/test_extraction` and `test_extraction_rules`), guided
  symmetric fins lose symmetry (`CornersUnderStrokes.test_fins_and_bracket_with_strokes_and_symmetry`), and the
  visor at 500 quads gets an edge of length 0 on the symmetry line
  (`test_cli` `Symmetry.test_corner_of_an_opening_has_one_vertex`). An arm64 build with `--no-fma --no-accelerate`
  gives the same suite result test for test, so no Rosetta is needed: docs/BUILDING.md, "As Windows and Linux
  compute".
- **Density paint does nothing on flat or cylindrical surfaces** (finding OC2-1): at 0.5 the quads under the paint
  come out at 0.8 to 1.2 of the unpainted size on a plate, a capsule or a cube (a ball: 0.62, followed). A
  prototype that reaches 0.50 by halving the extracted quads inside a transition ring is in
  `engine/build/review3/DEN` (`density.diff`, `RESULTS.md`); it is not in the cores, because it costs coverage on
  thin parts (fins) and its hand-over rule needs the wrapper. Whether and how to ship it is the owner's choice.
- **`output.new_boundary_loops` counts too high where holes touch at corners** (8 one-quad holes in a diagonal
  chain give 13; bracket_raw with strokes gives 17 for 12 hole cycles), and the addon shows that number. It is
  above zero exactly when `new_openings` is sent. The count is `countNewOpenings` in `engine/cli/measure.cpp`.
- **The edge loop along a Loop stroke can lack an edge while the report says followed** (finding OC2-3): of 70 Loop
  strokes reported followed in the stress corpus, 6 have a stretch of one quad edge or more without an edge. The
  contract calls a Loop followed at coverage 0.85, so the report cannot say it; a field `loop_gap_edges` is
  proposed in PLAN section 7.
- **Thin necks with sharp edges, organic core**: no half of the model is lost any more, but two spheres on a neck
  of radius 0.015 to 0.02 at sharp angle 60 come back with a hole of 68 edges at the neck (recorded as TORN in
  `JoinedParts.test_two_spheres_on_a_thin_neck`), and the count runs 32% to 71% over on two similar scenes. Both
  cores leave a hole longer than 65 edges open, as the contract says (thin plate at some counts, up to 399 edges).
- **The organic core's results moved both ways in the closing round** (the position-key offset that cures boxes at
  odd 64ths scatters realistic meshes): stress corpus boundary edges 3003 to 3217, strokes not followed 11 to 13;
  bracket_raw unguided 548 to 713 open edges; broken with strokes and symmetry 160 to 292 (symmetry is applied
  there now); figure at 3000 with strokes and symmetry 0 to 44; head_huge at 5500 with symmetry 27.5% over the
  count. Against that: lost patches 31 to 24, symmetry 13 to 14 of 18, and the corner, neck and box scenes.
- **Hard core, still worse than before the review**: stairs at 5000 with strokes (43 open edges for 20), gear fine
  at 2000 quads (edge coverage 0.70, hole rims 0.40; 0.84 and 1.00 after round one) and at 2800 (0.86), the test
  mesh `dirty` with symmetry (`symmetry_failed`), bracket with strokes and symmetry (sharp-edge coverage 0.885 for
  0.963, in exchange for 306 irregular vertices for 450).
- **Symmetry is dropped on some realistic meshes.** Stress corpus: applied in 14 of 18 runs with the organic core
  (not on parts, bracket_raw, monkey_voxel, scan) and 16 of 18 with the hard core (not on parts, broken).
- **Small separate parts vanish.** On `parts`, 18 of 24 islands (organic) and 11 to 16 of 24 (hard) collapse; on
  `scan` 5 to 6 of 7. The warning names them; they are still lost.
- **The hard-surface check is red**: `tests/stress/hard_surface.py --check` passes 44 of 48 runs (misses: gear fine
  at 500 and 2000, gear sliver at 2000 and 8000, the last with 111 open edges), so `tools/run-tests.sh stress`
  fails. Quad counts are within 15% except the capsule with symmetry at 500 (416, -16.8%).
- **Organic core does not keep sharp edges and tears thin plates with a sharp rim.** That is why Hard Surface work
  goes to the other core. In a sweep of 50 unguided runs at sharp angle 60 and 80, 25 are torn, each with a warning.
- **Slow spots**: a rough surface at sharp angle 40 takes 13 to 21 s for 4000 quads on both cores, and the hard
  core's clean-up still rebuilds whole-mesh maps for every accepted candidate (HRD-5). In the addon, every Ctrl+Z
  in Object Mode evaluates and hashes the source (1.2 to 2.6 s on 7.9 million triangles, finding AF2-8), Auto
  Unwrap blocks Blender (2 s at 5000 faces, 13 s at 50000) and the start of a bake blocks it for 2 s on such a
  source.
- **A stroke that lies partly off the surface is cut without a word** (a Flow stroke with 71% of its length above
  the surface is sent as the remaining 29%), and up to 30% of a Flow or Loop stroke can go without its mirrored
  copy. Both wait for the owner (PLAN section 7).
- **A failed resampling or extraction of one island is not in the report**: the hard core sets
  `IslandInfo.message`, the wrapper does not pass it on; the organic core ignores the result of `remesh()` still
  (`autoremesher.cpp`, and `fixHoleWithQuads` with the plane test that the hard core replaced).
- **Blender's own QuadriFlow crashed once in seven runs** (SIGBUS) on a sphere with six tiny loose balls at 500
  quads. The addon reports it and stays up. Do not give QuadriFlow such meshes in a test.
- **No tag can produce a draft release** while the five tests fail (finding PKG-1).
- **The macOS package is arm64 only**, but its manifest offers macos-x64 too. `tools/build-engine.sh --universal`
  works; a release needs it, built and tested with x86-64 rounding.

## After the machine crash of 2026-12-23

The machine went down at 19:10 (kernel panic) and was restarted. The project tree is intact. Everything that was
in the session scratch folder is gone: the pristine AutoRemesher clone, the feasibility study's working folders
and every agent's scratch files. `prototypes/` and `docs/research/` still hold the study's sources and reports,
and `engine/build/core_snapshot` is the scaffold's core. Keep anything that must survive in the project tree.

## Tests

`tools/run-tests.sh unit | addon | engine | e2e | all` (see ARCHITECTURE section 12). The engine suite runs once
per core; `tools/run-tests.sh engine --core organic|hard` runs one half. `tools/run-tests.sh stress` is not part of
`all` (it takes minutes): it runs `tests/stress/hard_surface.py --check` with the hard-surface engine and
`tests/stress/run_corpus.py --quick` with both (`tests/stress/README.md`). Run it after a change to an engine.

Each engine half takes the installed engine of its core and the driver in `engine/build/default`, and fails
(`DriverMatchesEngine`) when the two were built from different core sources. So install with
`tools/build-engine.sh build --install` (both cores) or `build --core organic|hard --install` in the default build
folder; a build with `--build-dir` is tested through `RETOPRO_TEST_ENGINE` and `RETOPRO_TEST_DRIVER`.
