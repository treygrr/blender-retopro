# Stress corpus

Realistic, hard input meshes with guide strokes, and a runner that puts an engine binary through them. The other
engine tests use smooth synthetic shapes; this is the counterweight.

```
tools/run-tests.sh stress                      # both engines
tools/run-tests.sh stress --core hard --out engine/build/<agent>/stress
```

This runs `hard_surface.py --check` with the installed hard-surface engine and `run_corpus.py --quick` with both, and fails
when one of them does. All of them run in any case, and the last lines say which failed. It took 14 minutes
on a busy machine, so it is not part of `tools/run-tests.sh all`. Results go to `--out`, by default `tests/out/stress` (`organic/`, `hard/`, and the shared `meshes/`);
two runs at the same time need different folders. `RETOPRO_TEST_ENGINE` with `--core` names another engine. **It fails
today:** the hard-surface engine misses thresholds of `hard_surface.py` in four of the six gear runs (2026-12-24).

| File | Content |
|---|---|
| `corpus.py` | the meshes and strokes: `make(name, size) -> (co, tris, strokes, notes)` |
| `run_corpus.py` | runs an engine over them and writes `results.md` and `results.json` |
| `make_report.py` | joins several `results.json` into one report, with the change against an earlier run |
| `REPORT.md` | the last full run of both engines, written by `make_report.py` |
| `hard_surface.py` | eight hard-surface parts with sharp edges known by formula, and a metric for them. `--check` applies its `THRESHOLDS`, the face count included; a run in `KNOWN_COUNTS` (empty now) may miss the count and fails only when it gets worse |
| `HARD_SURFACE_BASELINE.md` | where these thresholds come from |
| `guarded.py` | writes scripts that start an engine or a core driver under the crash guard, for the engine suite with programs that have never been run (docs/BUILDING.md, "As Windows and Linux compute") |

## Use

```
python3 tests/stress/run_corpus.py --engine /abs/retopro-engine --quick      # 5000 quads, 2 or 3 settings per mesh
python3 tests/stress/run_corpus.py --engine /abs/retopro-engine              # all meshes, 1500, 5000 and 20000 quads
python3 tests/stress/run_corpus.py --engine ... --only figure,shirt --targets 3000,8000
python3 tests/stress/run_corpus.py --engine .../retopro-engine-hard --preset HARD_SURFACE   # that engine's own settings
python3 tests/stress/run_corpus.py --check                                   # test the corpus itself, no engine
python3 tests/stress/run_corpus.py --list
```

The script restarts itself in an isolated headless Blender. Other options: `--out` (default `tests/out/stress`, not in
git), `--timeout` (300 s per run), `--memory-limit` (16 GB), `--size-factor`, `--engine-args "--fit-iterations 1"`,
`--preset` (the same settings for every mesh; default is the preset that fits the mesh, `notes['preset']`), `--no-repeat`,
`--meshes DIR` (share one folder of generated meshes between runs). There are two engines (contract section 1); run the
corpus on both. The Surface Type switch sends the `HARD_SURFACE` meshes to `retopro-engine-hard` and the rest to
`retopro-engine`, but the artist can send any mesh to either.
Generated meshes are cached in `<out>/meshes` and rebuilt when `corpus.py`, `assets.py` or `exchange.py` changes. Each run
keeps its files in `<out>/jobs für alle/<mesh>_<run>/`; the space and umlaut are deliberate (contract section 2).

The exit code is 1 when a run crashed, timed out, wrote a bad file, lost surface silently, was not repeatable, or when its
report says something that the output file does not bear out. Poor
quality alone is a remark in the table and does not change the exit code.

## Meshes

| Name | Default triangles | Hard because |
|---|---|---|
| `head` | 300k | undercut eye sockets, open mouth cavity, thin ear flaps, flat cut neck |
| `sculpt_1m`, `sculpt_3m` | 1M, 3M | the head with lumps, wrinkles, creases, pores and grain finer than a quad, not symmetric |
| `head_tiny`, `head_huge`, `head_far` | 100k | the head at 1e-4, at 1e4, and 2300 units from the origin |
| `figure` | 400k | whole body, long limbs, separate fingers about two quads around |
| `cape`, `fins` | 240k, 600k | closed shells much thinner than a quad; five plates side by side |
| `shirt` | 300k | one open sheet: neck, two sleeves, hem, and seven button holes smaller than a quad |
| `parts` | 300k | head, eyeballs, 16 teeth, buttons, nose ring: 24 parts, some tiny |
| `chain`, `lattice`, `mug` | 160k, 250k, 250k | 9 interlocked links; genus 28; a handle on a thin wall |
| `bracket`, `bracket_raw` | 250k, 3k | bevels, panels, creases, round holes; the raw one keeps the boolean's needles |
| `stairs` | 200k | terraces from a blocky remesh, and a surface that cuts itself |
| `monkey_voxel` | 60k | Suzanne through Blender's voxel remesh |
| `scan` | 60k | decimated: very uneven triangles, needles, open base, four holes, floating debris |
| `broken` | 80k | non-manifold, partly unwelded, doubled, flipped and zero-area triangles, all at once |

- `size` is a target. Shapes made on a grid land within a few percent, others up to about 30% off. Far below the default,
  thin parts fall under the grid and the mesh can become non-manifold.
- Everything is deterministic on one machine and Blender version. `--check` proves it by building each mesh twice.
- `notes` says what is true by construction: openings, parts, mirror plane, fitting preset. See the top of `corpus.py`.

## Strokes

Cast onto the finished mesh by rays, as surface drawing does, so they follow every pore. Each has a slow wobble of 0.6% of
its own size. FLOW and LOOP carry 5 quad edges of influence, as the addon sends them. Every mesh has FLOW, LOOP and
DENSITY strokes, and one that crosses the mirror plane. Some are hard on purpose: a ring around a finger, two nested eye
rings, a flow line against the folds of the cape, a holding edge beside a bevel. A stroke reported as not followed there is
information, not necessarily a defect.

With symmetry on, the runner adds mirrored copies by the rules of ARCHITECTURE 8.4 step 7, but does not snap them to the
surface again. On `sculpt_*`, whose detail is not symmetric, they float by up to the depth of the detail.

## Columns

All mesh figures are measured on the output file by the runner, not taken from the report.

| Column | Meaning |
|---|---|
| Coverage, Lost patches | the definitions of contract 7.3, with our own sample points |
| Non-manifold, Non-quads | edges with more than two faces; faces without four corners |
| Openings | input openings that the result still has: large, and those shorter than 8 quad edges |
| New holes | boundary loops where the input has none; `?` when the input itself is damaged |
| Strokes | followed / partly / not followed / ignored, from the report |
| Repeat | same bytes on a second run, and with `--threads 1` |
| Failures | what the contract forbids, whatever the settings. Also every claim of the report that is not true of the file: counts, coverage, warnings without a reason, stroke statuses and values (recomputed with `tests/engine/guide_metrics.py`), and the number of parts it says are missing |
| Sharp (`REPORT.md`) | `HARD_SURFACE` meshes only: share of the length of input edges of 60 degrees or more with an output edge on it, by the rule of a guide loop (0.15 edges, 20 degrees) |
| Loose crumbs | separate pieces of the result smaller than one of its own edges. They do not count as parts of the source |
| Remarks | poor results that were reported or are allowed. "Off the input" is surface where the input has none, such as a lid over an opening |

On `stairs`, `monkey_voxel` and `broken` coverage ignores normals, because the input's own are partly wrong.

## Crash reports

A process that dies from SIGSEGV or SIGABRT makes macOS write a crash report into the user's Library. Both programs
(`run_corpus.py`, and `hard_surface.py` through its class `Engine`) guard against it and stop a run at 300 s or 16 GB
(`--timeout`, `--memory-limit`); `tests/unit/test_stress.py` checks the guard of `hard_surface.py`. The runner compiles
a small library with `/usr/bin/clang`, loads it into the engine (`DYLD_INSERT_LIBRARIES`), and there turns such signals into
a backtrace in `log.txt` and exit code 128 + signal. The library is built for both architectures, because macOS kills an
Intel engine that gets an arm64 library, with a crash report. The table shows the signals as `SIGSEGV` and so on. Before
the first run it proves with the harmless SIGUSR1 that the library is active, and refuses to start otherwise
(`--allow-crash-reports` overrides). A hardened, signed release binary ignores the variable, so test the build before signing.
