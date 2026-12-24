# Stress run of both engines

2026-12-23, agent X2, macOS arm64, 12 cores. Both installed engines (organic of 21:25, hard of 21:39) on all 20 corpus meshes: 551 runs,
unguided and guided (every mesh has FLOW, LOOP and DENSITY strokes), with and without symmetry. No run crashed, none was stopped by
the limit of 120 s or 24 GB, no output has a non-manifold edge or clashing winding, and all 80 repeat checks (same settings, one
thread) gave the same bytes.

**How the matrix was cut**: 5000 quads for all 20 meshes; 1000 and 20000 for 19 (not `sculpt_3m`); repeats only at 5000; openings closed on
purpose only on `shirt` and `scan`. "HARD_SURFACE / ORGANIC settings for every mesh" is extra: what happens when the artist leaves the
switch on the wrong side, with the settings of the preset that comes with it. It covers
7 meshes on the organic and 15 on the hard engine.

**Times**: the 5000 runs with each mesh's own settings ran one at a time (load 2 to 7). The other runs shared the machine with up to three
more of these runs, so their seconds are too high.

**The judge's run** had 56 of these runs (5000 quads; unguided, guided, guided with symmetry; not `sculpt_3m`). "Against the judge" compares
with it. Two checks are new since then, so the judge's totals do not contain them: the report against the output file, and the number of
missing parts.

**What the checks compare**: counts, area, median edge, coverage, warnings without a reason, stroke statuses and stroke values. Stroke values
agree within 3 degrees, 0.05 loop coverage and 0.08 size ratio. The engine filters DENSITY strokes before it measures them, the contract
does not say so and `tests/engine/guide_metrics.py` does not do it; without that filter the size ratios differ by up to 0.1 at 1000 quads.
Runs where symmetry was applied have their stroke values checked only against their own status.

## After this run: what agent E5 changed (2026-12-23, engines installed at 22:53)

The tables below are those of the run above and were not made again. The three contract failures were fixed in the wrapper
(`engine/cli`, so in both engines), and `parts` and `bracket` were run again at 5000 and 20000 quads with the installed engines
(`engine/build/E5/stress_organic`, `stress_hard`): 16 runs each, **0 contract failures** (before: 10 each).

- **Missing parts (1)**: a part's own coverage now counts only the faces of its own loose pieces, no crumbs, and not farther than 0.15 of
  the part's diagonal (`findLostIslands` in `measure.cpp`). Parts named against parts gone, unguided: hard at 20000 0 → 19 (12 gone),
  hard at 5000 5 → 20 (20), organic at 5000 9 → 21 (21), organic at 20000 4 → 21 (19), hard at 1000 21 → 23 (22). Where more are named
  than this runner counts as gone, the rest are collapsed pieces that are larger than a crumb (a tooth left as 6 faces with a tenth of
  its area). The parts still collapse: that is failure 1 of the list further down, and it is open.
- **Holes without `new_openings` (2, 3)**: the cleaning left two slits of 4 and 15 sides in `bracket` (flat triangles on one long side
  between two rows of sides with other vertices), so the input counted as open. `closeCapSlits` in `clean.cpp` now makes the rows
  equal: `input.boundary_loops` 2 → 0. Boundary edges of the result at 20000: hard 12 → 0, organic 18 → 0; guided: hard 19 → 0,
  organic 20 → 0. Organic with the ORGANIC settings, guided with symmetry at 5000: still 2 holes of 8 edges, now with `new_openings`.

## Contract failures

1. **Missing parts are under-reported, both engines.** `parts` has 24 parts (head, 2 eyes, 16 teeth, 4 buttons, a ring). At every count most
   teeth and buttons come out as crumbs smaller than one quad edge, or not at all, and the message names fewer than are gone ("9 parts of the
   source are missing", 21 are). **The hard engine at 20000 quads does not mention missing parts at all** in three of four runs while 10 to 12 are gone. The
   probable cause is the measurement: a tooth is about as large as the coverage distance (1% of the diagonal), so a crumb inside it covers it.
2. **Holes in a closed mesh without `new_openings`, both engines.** `bracket` is closed as a file. Cleaning it (208 vertices welded, 451 flat
   triangles removed) leaves two slits, so the engine takes it for an open mesh and stays silent when the result has holes: one or two
   holes at 20000 quads in both engines without symmetry, and two in the organic one at 5000 with the ORGANIC settings.

## Poor results that were reported or are allowed, worst first

On the engine that the Surface Type switch picks:

1. Small separate parts are lost at every count (above). With symmetry on at 5000 quads the organic engine also lost most of an eyeball.
2. Thin shells at 1000 quads, organic: `cape` and `fins` end with exit 5 in 7 of 8 runs (coverage 0.70 to 0.84). The hard engine keeps
   0.98 and more there in all 8, though one of them has 0.60 of the quads.
3. Struts at 1000 quads: `lattice` ends with exit 5 in all runs (0.58 to 0.79), and `chain` gets 1.6 to 2.8 times the quads in 3 of 4.
4. Symmetry is dropped on symmetric, clean meshes: `shirt` in 4 of 6 runs, also `lattice`, `parts`, `cape`, `fins`, and `head` guided at 20000.
5. Hard engine, symmetry on `bracket` and `bracket_raw`: 1.32 to 1.76 times the quads in 4 of 12 runs. On `bracket` at 5000 the solves with 5110, 5418 and 4884
   faces were refused because a boundary edge remained at the plane, so the first one with 6610 was kept.
6. Hard engine, `bracket` guided at 20000 quads: a Loop stroke with coverage 0.00 and another with 0.74, where 5000 quads has 1.00 and 0.93.
7. Small holes with a warning in closed organic meshes: `cape`, `fins`, `lattice`, `figure`, `head_far`, `sculpt_1m`.
8. Loose crumbs of a few faces: `sculpt_3m` with symmetry, `parts`, `broken`.

On the other engine: `bracket_raw` on the organic core got worse than in the judge's run at 5000 quads (guided 1.23 to 1.40 times the quads and coverage 0.991 to
0.956; guided with symmetry 1.05 to 2.32), 9.4 times the quads at 1000, and it is slow (6 to 66 s). `bracket` guided at 20000 took 83 s there.
`lattice` guided at 1000 on the hard core covers only 0.25 (exit 5).

## Totals

| Runs of | Runs | Crashes | Stopped by limit | No result | Exit 5 | Contract failures | Non-manifold | With new holes | Count off by 15% | Symmetry applied | Strokes followed/partly/not/ignored | Sum s | Longest s | Peak MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| organic, judge (before) | 56 | 0 | 0 | 0 | 0 | 6 | 0 | 11 of 48 | 1 | 13 of 18 | 294/27/14/50 | 174 | 29.18 | 474 |
| organic, now, the judge's 56 runs | 56 | 0 | 0 | 0 | 0 | 3 | 0 | 8 of 48 | 2 | 13 of 18 | 294/24/15/52 | 188 | 39.04 | 503 |
| organic, 5000 quads, each mesh's own settings | 80 | 0 | 0 | 0 | 0 | 4 | 0 | 10 of 70 | 4 | 30 of 38 | 315/24/15/55 | 249 | 39.04 | 1387 |
| organic, 1000 quads, each mesh's own settings | 76 | 0 | 0 | 0 | 12 | 0 | 0 | 10 of 66 | 11 | 23 of 36 | 248/39/53/38 | 142 | 35.71 | 462 |
| organic, 20000 quads, each mesh's own settings | 76 | 0 | 0 | 0 | 0 | 6 | 0 | 8 of 66 | 1 | 25 of 36 | 313/23/8/49 | 823 | 82.86 | 1154 |
| organic, 5000 quads, ORGANIC settings for every mesh | 27 | 0 | 0 | 0 | 0 | 1 | 0 | 7 of 25 | 0 | 9 of 12 | 75/12/8/13 | 103 | 12.29 | 429 |
| hard, judge (before) | 56 | 0 | 0 | 0 | 0 | 6 | 0 | 13 of 48 | 0 | 8 of 18 | 299/32/18/36 | 141 | 11.85 | 568 |
| hard, now, the judge's 56 runs | 56 | 0 | 0 | 0 | 0 | 3 | 0 | 4 of 48 | 0 | 12 of 18 | 289/33/15/48 | 145 | 17.32 | 521 |
| hard, 5000 quads, each mesh's own settings | 80 | 0 | 0 | 0 | 0 | 4 | 0 | 7 of 70 | 1 | 27 of 38 | 312/34/15/48 | 202 | 17.32 | 1526 |
| hard, 1000 quads, each mesh's own settings | 76 | 0 | 0 | 0 | 6 | 1 | 0 | 7 of 66 | 8 | 22 of 36 | 244/56/47/31 | 82 | 3.89 | 539 |
| hard, 20000 quads, each mesh's own settings | 76 | 0 | 0 | 0 | 0 | 6 | 0 | 3 of 66 | 1 | 24 of 36 | 311/19/14/49 | 580 | 26.63 | 1127 |
| hard, 5000 quads, HARD_SURFACE settings for every mesh | 60 | 0 | 0 | 0 | 0 | 4 | 0 | 2 of 50 | 4 | 20 of 28 | 236/20/8/39 | 210 | 49.88 | 525 |

## Quality on the engine that the Surface Type switch picks

| Mesh | Engine | Runs | Lowest coverage | Exit 5 | Count off by 15% | Runs with new holes | Symmetry applied | Strokes followed/partly/not/ignored | Longest s |
|---|---|---|---|---|---|---|---|---|---|
| head | organic | 12 | 0.973 (1000) | 0 | - | 0 | 5 of 6 | 62/5/0/6 | 18.41 |
| sculpt_3m | organic | 4 | 0.997 (5000 guided) | 0 | - | 0 | 2 of 2 | 21/0/0/3 | 5.54 |
| sculpt_1m | organic | 12 | 0.973 (1000 guided sym) | 0 | - | 1 | 6 of 6 | 60/3/0/10 | 11.3 |
| head_far | organic | 12 | 0.971 (1000 guided sym) | 0 | - | 2 | 5 of 6 | 58/5/0/10 | 8.0 |
| head_huge | organic | 12 | 0.982 (1000 guided sym) | 0 | - | 0 | 6 of 6 | 60/3/0/10 | 7.31 |
| head_tiny | organic | 12 | 0.975 (1000 guided) | 0 | - | 0 | 6 of 6 | 61/2/0/10 | 7.27 |
| figure | organic | 12 | 0.943 (1000 sym) | 0 | 1000 guided sym: 1.23 | 2 | 6 of 6 | 73/7/13/33 | 8.65 |
| cape | organic | 12 | 0.822 (1000 guided) | 4 | 1000 guided sym: 1.26 | 3 | 4 of 6 | 28/9/5/6 | 19.8 |
| fins | organic | 12 | 0.701 (1000 guided sym) | 3 | 1000 sym: 2.05 | 2 | 5 of 6 | 20/12/14/8 | 13.99 |
| shirt | organic | 15 | 1.000 (1000 close) | 0 | - | 0 | 2 of 6 | 46/4/4/5 | 9.16 |
| parts | organic | 12 | 0.953 (1000 guided sym) | 0 | 5000 sym: 1.30 | 0 | 3 of 6 | 71/4/3/3 | 13.42 |
| chain | organic | 12 | 0.904 (1000 guided) | 0 | 1000 guided: 2.46, 1000 guided sym: 2.76, 1000 sym: 1.64 | 1 | 6 of 6 | 25/3/2/12 | 0.57 |
| lattice | organic | 12 | 0.583 (1000 guided sym) | 4 | 1000 sym: 1.34 | 2 | 3 of 6 | 17/6/17/8 | 9.95 |
| mug | organic | 12 | 0.966 (1000) | 0 | - | 0 | 6 of 6 | 22/7/7/5 | 5.46 |
| stairs | organic | 6 | 0.983 (1000) | 0 | - | ? | - | 18/0/0/0 | 13.89 |
| monkey_voxel | organic | 12 | 0.983 (1000 guided) | 0 | - | ? | 5 of 6 | 22/5/1/2 | 4.94 |
| scan | organic | 15 | 0.972 (1000 close) | 0 | - | 2 | 2 of 6 | 71/2/0/0 | 9.59 |
| broken | organic | 12 | 0.938 (1000 guided sym) | 0 | - | ? | 0 of 6 | 70/1/2/0 | 20.95 |
| bracket | hard | 12 | 0.994 (1000) | 0 | 5000 sym: 1.32, 1000 sym: 1.67, 20000 guided sym: 1.55 | 2 | 6 of 6 | 33/4/1/11 | 26.63 |
| bracket_raw | hard | 12 | 0.906 (1000 guided) | 0 | 1000 sym: 1.76 | 0 | 6 of 6 | 32/4/2/11 | 15.52 |

## Engine: organic

### organic: 5000 quads, each mesh's own settings

`engine/build/X2/retopro-engine`, sha256 `be180025509b7ab7`, 2026-12-23 21:51, load 2 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| head | 5000 | 0 | 5217 (1.04) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | - | 1.6 | 214 |  |  | same |
| head | 5000 guided | 0 | 5087 (1.02) | 1.000 | 0 | 0 | 28 | - | 0 / 0 | - | 11/0/0/0 |  | - | 1.99 | 238 |  |  | same |
| head | 5000 guided sym | 0 | 5054 (1.01) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | 9/1/0/3 | 5 loop partly 0.84 (unknown) | yes | 1.26 | 147 |  |  | same |
| head | 5000 sym | 0 | 5164 (1.03) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 1.12 | 141 |  |  |  |
| sculpt_3m | 5000 | 0 | 5271 (1.05) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | - | 4.5 | 1387 |  |  |  |
| sculpt_3m | 5000 guided | 0 | 4646 (0.93) | 0.997 | 1 (0.3%) | 0 | 34 | - | 0 / 0 | - | 11/0/0/0 |  | - | 5.54 | 1387 |  |  |  |
| sculpt_3m | 5000 guided sym | 0 | 4750 (0.95) | 0.999 | 0 | 0 | 24 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 4.97 | 909 |  | 3 parts instead of 1; 2 loose crumbs |  |
| sculpt_3m | 5000 sym | 0 | 5400 (1.08) | 0.999 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 5.34 | 906 |  | 2 doubled faces; 7 parts instead of 1; 5 loose crumbs |  |
| sculpt_1m | 5000 | 0 | 5074 (1.01) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | - | 2.47 | 458 |  |  | same |
| sculpt_1m | 5000 guided | 0 | 5225 (1.04) | 1.000 | 0 | 0 | 34 | - | 0 / 0 | - | 11/0/0/0 |  | - | 2.56 | 503 |  |  | same |
| sculpt_1m | 5000 guided sym | 0 | 4868 (0.97) | 0.995 | 1 (0.3%) | 0 | 18 | - | 0 / 0 | - | 9/1/0/3 | 5 loop partly 0.82 (unknown) | yes | 1.89 | 420 |  |  | same |
| sculpt_1m | 5000 sym | 0 | 5036 (1.01) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 1.7 | 412 |  |  |  |
| head_far | 5000 | 0 | 4934 (0.99) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | - |  | - | 1.32 | 175 |  |  | same |
| head_far | 5000 guided | 0 | 4932 (0.99) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | 11/0/0/0 |  | - | 1.6 | 170 |  |  | same |
| head_far | 5000 guided sym | 0 | 5580 (1.12) | 1.000 | 0 | 0 | 38 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 1.67 | 115 |  |  | same |
| head_far | 5000 sym | 0 | 5302 (1.06) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | - |  | yes | 0.82 | 115 |  |  |  |
| head_huge | 5000 | 0 | 5013 (1.00) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 1.43 | 171 |  |  | same |
| head_huge | 5000 guided | 0 | 4965 (0.99) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | 11/0/0/0 |  | - | 1.73 | 168 |  |  | same |
| head_huge | 5000 guided sym | 0 | 5364 (1.07) | 0.999 | 0 | 0 | 30 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 1.05 | 115 |  |  | same |
| head_huge | 5000 sym | 0 | 5080 (1.02) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | yes | 0.72 | 102 |  |  |  |
| head_tiny | 5000 | 0 | 4970 (0.99) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | - |  | - | 1.32 | 165 |  |  | same |
| head_tiny | 5000 guided | 0 | 4954 (0.99) | 1.000 | 0 | 0 | 22 | - | 0 / 0 | - | 10/1/0/0 | 5 loop partly 0.79 (unknown) | - | 1.57 | 173 |  |  | same |
| head_tiny | 5000 guided sym | 0 | 4796 (0.96) | 1.000 | 0 | 0 | 40 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 1.32 | 111 |  |  | same |
| head_tiny | 5000 sym | 0 | 5746 (1.15) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | yes | 1.22 | 113 |  |  |  |
| figure | 5000 | 0 | 5165 (1.03) | 1.000 | 0 | 0 | 6 | - | 0 / 0 | - | - |  | - | 1.6 | 230 |  |  | same |
| figure | 5000 guided | 0 | 4705 (0.94) | 0.999 | 0 | 0 | 24 | - | 0 / 0 | - | 13/1/1/0 | 7 loop NOT 0.16 (too_few_quads); 14 density partly 0.65 (unknown) | - | 2.0 | 269 | strokes_not_followed |  | same |
| figure | 5000 guided sym | 0 | 4824 (0.96) | 1.000 | 0 | 0 | 42 | - | 0 / 0 | - | 13/2/1/11 | 4 loop partly 0.77 (unknown); 7 loop NOT 0.16 (too_few_quads); 12 flow partly 19 (conflict) | yes | 1.8 | 199 | strokes_not_followed |  | same |
| figure | 5000 sym | 0 | 4992 (1.00) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | - |  | yes | 0.93 | 171 |  |  |  |
| cape | 5000 | 0 | 5199 (1.04) | 0.972 | 6 (0.7%) | 0 | 41 | - | 1 / 7 | - | - |  | - | 3.63 | 238 | new_openings |  | same |
| cape | 5000 guided | 0 | 5044 (1.01) | 0.987 | 1 (0.3%) | 0 | 59 | - | 1 / 5 | - | 5/1/0/0 | 3 flow partly 17 (conflict) | - | 3.95 | 254 | new_openings |  | same |
| cape | 5000 guided sym | 0 | 5086 (1.02) | 0.989 | 1 (0.2%) | 0 | 50 | - | 0 / 0 | - | 5/0/2/3 | 3 flow NOT 23 (unknown); 3m flow NOT 22 (conflict) | yes | 1.5 | 161 | strokes_not_followed |  | same |
| cape | 5000 sym | 0 | 5214 (1.04) | 0.989 | 0 | 0 | 28 | - | 0 / 0 | - | - |  | yes | 1.31 | 159 |  |  |  |
| fins | 5000 | 0 | 4997 (1.00) | 0.972 | 4 (1.2%) | 0 | 56 | - | 0 / 0 | - | - |  | - | 7.04 | 392 | low_coverage |  | same |
| fins | 5000 guided | 0 | 5343 (1.07) | 0.971 | 5 (0.7%) | 0 | 78 | - | 1 / 4 | - | 2/3/2/0 | 1 loop NOT 0.60 (unknown); 2 loop partly 0.82 (unknown); 4 flow partly 18 (conflict); 5 loop NOT 0.44 (conflict); 7 density partly 0.69 (unknown) | - | 5.7 | 422 | low_coverage, new_openings, strokes_not_followed |  | same |
| fins | 5000 guided sym | 0 | 4856 (0.97) | 0.991 | 2 (0.2%) | 0 | 74 | - | 0 / 0 | - | 4/2/1/4 | 1 loop NOT 0.14 (unknown); 4 flow partly 16 (conflict); 7 density partly 0.78 (unknown) | yes | 4.13 | 351 | strokes_not_followed |  | same |
| fins | 5000 sym | 0 | 4652 (0.93) | 0.975 | 4 (0.7%) | 0 | 44 | - | 0 / 0 | - | - |  | yes | 2.59 | 330 |  |  |  |
| shirt | 5000 | 0 | 4957 (0.99) | 1.000 | 0 | 0 | 3 | 4/4 + 0/7 | 0 / 239 | - | - |  | - | 1.29 | 202 |  |  | same |
| shirt | 5000 guided | 0 | 5339 (1.07) | 1.000 | 0 | 0 | 7 | 4/4 + 2/7 | 0 / 255 | - | 6/1/0/0 | 7 density partly 0.68 (unknown) | - | 1.04 | 201 |  |  | same |
| shirt | 5000 guided sym | 0 | 4694 (0.94) | 1.000 | 0 | 0 | 8 | 4/4 + 0/7 | 0 / 222 | - | 6/1/1/5 | 6 flow partly 18 (unknown); 7 density NOT 0.69 (unknown) | yes | 0.58 | 142 | strokes_not_followed |  | open edges 257 -> 222; symmetry NO -> yes |
| shirt | 5000 sym | 0 | 4957 (0.99) | 1.000 | 0 | 0 | 3 | 4/4 + 0/7 | 0 / 239 | - | - |  | NO | 1.94 | 215 | symmetry_failed |  |  |
| shirt | 5000 close | 0 | 5020 (1.00) | 1.000 | 0 | 0 | 2 | 1/4 + 0/7 | 0 / 84 | - | - |  | - | 1.28 | 196 |  | 4.9% of the result is off the input |  |
| parts | 5000 | 0 | 5089 (1.02) | 0.992 | 2 (0.4%) | 0 | 6 | - | 0 / 0 | - | - |  | - | 1.55 | 232 | islands_lost | **report says 9 parts are missing or left out, but 21 are**; 18 of 24 parts missing; 3 loose crumbs | same |
| parts | 5000 guided | 0 | 5069 (1.01) | 0.991 | 2 (0.4%) | 0 | 26 | - | 0 / 0 | - | 11/1/0/0 | 12 loop partly 0.76 (too_few_quads) | - | 1.97 | 249 | islands_lost | **report says 10 parts are missing or left out, but 21 are**; 18 of 24 parts missing; 3 loose crumbs | same |
| parts | 5000 guided sym | 0 | 5157 (1.03) | 0.977 | 3 (1.4%) | 0 | 22 | - | 0 / 0 | - | 13/1/1/0 | 12 loop partly 0.64 (too_few_quads); 12m loop NOT 0.56 (too_few_quads) | NO | 2.88 | 246 | symmetry_failed, low_coverage, islands_lost, strokes_not_followed | **report says 11 parts are missing or left out, but 21 are**; 1 doubled faces; 18 of 24 parts missing; 3 loose crumbs | same |
| parts | 5000 sym | 0 | 6502 (1.30) | 0.990 | 2 (0.4%) | 0 | 8 | - | 0 / 0 | - | - |  | yes | 1.68 | 196 | count_off_target, islands_lost | **report says 12 parts are missing or left out, but 21 are**; count 1.30; 21 of 24 parts missing |  |
| chain | 5000 | 0 | 4976 (1.00) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 0.21 | 139 |  |  | same |
| chain | 5000 guided | 0 | 5107 (1.02) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | 5/0/0/0 |  | - | 0.25 | 138 |  |  | same |
| chain | 5000 guided sym | 0 | 4800 (0.96) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | 4/1/0/4 | 5m density partly 0.75 (unknown) | yes | 0.25 | 96 |  |  | same |
| chain | 5000 sym | 0 | 5032 (1.01) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.23 | 99 |  |  |  |
| lattice | 5000 | 0 | 4775 (0.95) | 1.000 | 0 | 0 | 30 | - | 0 / 0 | - | - |  | - | 1.8 | 199 |  |  | same |
| lattice | 5000 guided | 0 | 4832 (0.97) | 1.000 | 0 | 0 | 47 | - | 1 / 7 | - | 4/1/1/0 | 3 loop NOT 0.31 (too_few_quads); 6 density partly 0.76 (unknown) | - | 2.2 | 181 | new_openings, strokes_not_followed |  | same |
| lattice | 5000 guided sym | 0 | 5372 (1.07) | 1.000 | 0 | 0 | 50 | - | 2 / 22 | - | 3/0/3/4 | 1 loop NOT 0.49 (too_few_quads); 2 loop NOT 0.34 (too_few_quads); 3 loop NOT 0.11 (too_few_quads) | yes | 0.76 | 124 | new_openings, strokes_not_followed |  | same |
| lattice | 5000 sym | 0 | 5224 (1.04) | 1.000 | 0 | 0 | 28 | - | 0 / 0 | - | - |  | yes | 0.91 | 132 |  |  |  |
| mug | 5000 | 0 | 5095 (1.02) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | - |  | - | 1.38 | 231 |  |  | same |
| mug | 5000 guided | 0 | 5007 (1.00) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | 4/1/1/0 | 5 flow partly 18 (unknown); 6 density NOT 0.92 (unknown) | - | 1.49 | 220 | strokes_not_followed |  | same |
| mug | 5000 guided sym | 0 | 4684 (0.94) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | 4/2/0/2 | 5 flow partly 18 (unknown); 6 density partly 0.82 (unknown) | yes | 0.85 | 138 |  |  | same |
| mug | 5000 sym | 0 | 4914 (0.98) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.78 | 144 |  |  |  |
| bracket | 5000 | 0 | 5022 (1.00) | 1.000 | 0 | 0 | 28 | - | 0 / 0 | 2% | - |  | - | 3.01 | 254 |  |  | holes 1 -> 0; open edges 22 -> 0; gone: no new_openings warning |
| bracket | 5000 guided | 0 | 5175 (1.03) | 1.000 | 0 | 0 | 60 | - | 0 / 0 | 3% | 6/0/0/0 |  | - | 3.76 | 262 |  |  | holes 1 -> 0; open edges 12 -> 0; non-quads 38 -> 60; gone: no new_openings warning |
| bracket | 5000 guided sym | 0 | 4990 (1.00) | 1.000 | 0 | 0 | 52 | - | 0 / 0 | 4% | 7/0/0/4 |  | yes | 1.83 | 176 |  |  | holes 2 -> 0; open edges 14 -> 0; gone: no new_openings warning |
| bracket | 5000 sym | 0 | 4918 (0.98) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | 3% | - |  | yes | 1.46 | 160 |  |  |  |
| bracket_raw | 5000 | 0 | 5301 (1.06) | 0.999 | 0 | 0 | 169 | - | 7 / 743 | 1% | - |  | - | 17.82 | 318 | new_openings | 6 parts instead of 1 | holes 9 -> 7; open edges 751 -> 743; gone: no new_openings warning |
| bracket_raw | 5000 guided | 0 | 6985 (1.40) | 0.956 | 4 (1.0%) | 0 | 225 | - | 10 / 1007 | 0% | 4/1/1/0 | 2 loop NOT 0.54 (unknown); 6 density partly 0.75 (unknown) | - | 39.04 | 301 | count_off_target, low_coverage, new_openings, strokes_not_followed | count 1.40; 6 parts instead of 1 | open edges 734 -> 1007; parts 7 -> 6; coverage 0.991 -> 0.956; partly/not followed 1/0 -> 1/1; gone: no new_openings warning |
| bracket_raw | 5000 guided sym | 0 | 11577 (2.32) | 0.999 | 0 | 0 | 266 | - | 8 / 364 | 1% | 11/0/0/0 |  | NO | 25.45 | 314 | symmetry_failed, count_off_target, new_openings | count 2.32; 3 parts instead of 1 | holes 9 -> 8; open edges 711 -> 364; parts 2 -> 3; non-quads 171 -> 266; count 1.05 -> 2.32; partly/not followed 1/0 -> 0/0; gone: no new_openings warning |
| bracket_raw | 5000 sym | 0 | 5884 (1.18) | 1.000 | 0 | 0 | 190 | - | 11 / 694 | 1% | - |  | NO | 17.14 | 311 | symmetry_failed, count_off_target, new_openings | count 1.18; 3 parts instead of 1 |  |
| stairs | 5000 | 0 | 5158 (1.03) | 0.999 | 0 | 0 | 27 | - | ? / 13 | - | - |  | - | 3.32 | 297 | new_openings |  | same |
| stairs | 5000 guided | 0 | 5257 (1.05) | 1.000 | 0 | 0 | 47 | - | ? / 19 | - | 6/0/0/0 |  | - | 3.13 | 289 | new_openings |  | same |
| monkey_voxel | 5000 | 0 | 5084 (1.02) | 1.000 | 0 | 0 | 0 | - | ? / 0 | - | - |  | - | 1.15 | 198 |  |  | same |
| monkey_voxel | 5000 guided | 0 | 5028 (1.01) | 1.000 | 0 | 0 | 6 | - | ? / 0 | - | 4/1/0/0 | 5 density partly 0.75 (unknown) | - | 1.43 | 191 |  |  | same |
| monkey_voxel | 5000 guided sym | 0 | 5028 (1.01) | 1.000 | 0 | 0 | 6 | - | ? / 0 | - | 4/1/0/0 | 5 density partly 0.75 (unknown) | NO | 2.16 | 206 | symmetry_failed |  | same |
| monkey_voxel | 5000 sym | 0 | 5060 (1.01) | 1.000 | 0 | 0 | 2 | - | ? / 0 | - | - |  | yes | 0.75 | 119 |  |  |  |
| scan | 5000 | 0 | 5197 (1.04) | 0.999 | 0 | 0 | 12 | 1/1 + 4/4 | 0 / 80 | - | - |  | - | 1.43 | 193 | islands_skipped | 6 of 7 parts missing | same |
| scan | 5000 guided | 0 | 5224 (1.04) | 0.999 | 0 | 0 | 27 | 1/1 + 4/4 | 0 / 97 | - | 11/0/0/0 |  | - | 1.25 | 162 | islands_skipped | 6 of 7 parts missing | same |
| scan | 5000 guided sym | 0 | 5276 (1.06) | 0.997 | 0 | 0 | 25 | 1/1 + 4/4 | 0 / 95 | - | 13/0/0/0 |  | NO | 1.88 | 178 | islands_skipped, symmetry_failed | 6 of 7 parts missing | same |
| scan | 5000 sym | 0 | 4614 (0.92) | 0.998 | 0 | 0 | 6 | 1/1 + 2/4 | 2 / 86 | - | - |  | yes | 0.73 | 108 | islands_skipped | 6 of 7 parts missing |  |
| scan | 5000 close | 0 | 4929 (0.99) | 0.997 | 0 | 0 | 10 | 0/1 + 0/4 | 0 / 0 | - | - |  | - | 1.43 | 181 | islands_skipped | 6 of 7 parts missing; 2.4% of the result is off the input |  |
| broken | 5000 | 0 | 5187 (1.04) | 1.000 | 0 | 0 | 16 | - | ? / 190 | - | - |  | - | 1.4 | 173 | nonmanifold_input, islands_skipped |  | same |
| broken | 5000 guided | 0 | 5205 (1.04) | 1.000 | 0 | 0 | 36 | - | ? / 200 | - | 11/0/0/0 |  | - | 1.92 | 171 | nonmanifold_input, islands_skipped |  | same |
| broken | 5000 guided sym | 0 | 5045 (1.01) | 1.000 | 0 | 0 | 31 | - | ? / 159 | - | 13/0/0/0 |  | NO | 3.19 | 186 | nonmanifold_input, islands_skipped, symmetry_failed |  | open edges 308 -> 159; parts 6 -> 4; non-quads 52 -> 31; symmetry yes -> NO; partly/not followed 2/0 -> 0/0; 0.99 s -> 3.19 s |
| broken | 5000 sym | 0 | 5187 (1.04) | 1.000 | 0 | 0 | 16 | - | ? / 190 | - | - |  | NO | 2.4 | 183 | nonmanifold_input, islands_skipped, symmetry_failed |  |  |

### organic: 1000 quads, each mesh's own settings

`engine/build/X2/retopro-engine`, sha256 `be180025509b7ab7`, 2026-12-23 22:09, load 7 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| head | 1000 | 0 | 993 (0.99) | 0.973 | 3 (1.2%) | 0 | 8 | - | 0 / 0 | - | - |  | - | 0.71 | 171 | low_coverage |  |  |
| head | 1000 guided | 0 | 1042 (1.04) | 0.985 | 2 (1.2%) | 0 | 8 | - | 0 / 0 | - | 10/1/0/0 | 9 flow partly 16 (unknown) | - | 0.89 | 162 | low_coverage |  |  |
| head | 1000 guided sym | 0 | 954 (0.95) | 0.982 | 2 (0.9%) | 0 | 10 | - | 0 / 0 | - | 8/2/0/3 | 7 flow partly 16 (unknown); 9 flow partly 17 (unknown) | yes | 0.95 | 121 |  |  |  |
| head | 1000 sym | 0 | 940 (0.94) | 0.995 | 1 (0.2%) | 0 | 16 | - | 0 / 0 | - | - |  | yes | 0.7 | 121 |  |  |  |
| sculpt_1m | 1000 | 0 | 971 (0.97) | 0.976 | 4 (0.8%) | 0 | 8 | - | 0 / 0 | - | - |  | - | 1.95 | 462 |  |  |  |
| sculpt_1m | 1000 guided | 0 | 1072 (1.07) | 0.981 | 2 (1.0%) | 0 | 14 | - | 0 / 0 | - | 11/0/0/0 |  | - | 2.58 | 455 | low_coverage |  |  |
| sculpt_1m | 1000 guided sym | 0 | 1068 (1.07) | 0.973 | 2 (1.5%) | 0 | 14 | - | 0 / 0 | - | 8/2/0/3 | 3 loop partly 0.70 (too_few_quads); 9 flow partly 17 (unknown) | yes | 1.99 | 389 | low_coverage |  |  |
| sculpt_1m | 1000 sym | 0 | 926 (0.93) | 0.985 | 2 (0.8%) | 0 | 10 | - | 0 / 0 | - | - |  | yes | 2.08 | 388 |  |  |  |
| head_far | 1000 | 0 | 1058 (1.06) | 0.996 | 1 (0.3%) | 0 | 1 | - | 1 / 7 | - | - |  | - | 0.5 | 76 | new_openings |  |  |
| head_far | 1000 guided | 0 | 1027 (1.03) | 0.983 | 2 (1.3%) | 0 | 14 | - | 0 / 0 | - | 10/1/0/0 | 11 density partly 0.89 (unknown) | - | 0.6 | 75 | low_coverage |  |  |
| head_far | 1000 guided sym | 0 | 1114 (1.11) | 0.971 | 2 (1.6%) | 0 | 10 | - | 0 / 0 | - | 7/3/0/3 | 4 loop partly 0.62 (too_few_quads); 6 flow partly 19 (conflict); 9 flow partly 15 (unknown) | yes | 0.65 | 66 | low_coverage |  |  |
| head_far | 1000 sym | 0 | 1058 (1.06) | 0.996 | 1 (0.3%) | 0 | 1 | - | 1 / 7 | - | - |  | NO | 0.79 | 78 | symmetry_failed, new_openings |  |  |
| head_huge | 1000 | 0 | 1069 (1.07) | 0.994 | 1 (0.3%) | 0 | 12 | - | 0 / 0 | - | - |  | - | 0.5 | 78 |  |  |  |
| head_huge | 1000 guided | 0 | 1068 (1.07) | 0.990 | 1 (0.8%) | 0 | 16 | - | 0 / 0 | - | 10/1/0/0 | 9 flow partly 16 (unknown) | - | 0.73 | 77 |  |  |  |
| head_huge | 1000 guided sym | 0 | 970 (0.97) | 0.982 | 2 (0.9%) | 0 | 22 | - | 0 / 0 | - | 9/1/0/3 | 7 flow partly 17 (unknown) | yes | 0.38 | 66 |  |  |  |
| head_huge | 1000 sym | 0 | 1030 (1.03) | 0.991 | 3 (0.4%) | 0 | 8 | - | 0 / 0 | - | - |  | yes | 0.44 | 62 |  |  |  |
| head_tiny | 1000 | 0 | 1005 (1.00) | 0.978 | 3 (1.0%) | 0 | 8 | - | 0 / 0 | - | - |  | - | 0.56 | 76 |  |  |  |
| head_tiny | 1000 guided | 0 | 928 (0.93) | 0.975 | 2 (1.7%) | 0 | 14 | - | 0 / 0 | - | 11/0/0/0 |  | - | 0.61 | 79 | low_coverage |  |  |
| head_tiny | 1000 guided sym | 0 | 1102 (1.10) | 0.979 | 2 (1.1%) | 0 | 18 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 0.55 | 66 | low_coverage |  |  |
| head_tiny | 1000 sym | 0 | 992 (0.99) | 0.981 | 2 (1.0%) | 0 | 12 | - | 0 / 0 | - | - |  | yes | 0.32 | 60 |  |  |  |
| figure | 1000 | 0 | 967 (0.97) | 0.994 | 1 (0.2%) | 0 | 12 | - | 0 / 0 | - | - |  | - | 0.9 | 219 |  |  |  |
| figure | 1000 guided | 0 | 1092 (1.09) | 0.982 | 2 (0.9%) | 0 | 18 | - | 1 / 6 | - | 9/1/5/0 | 1 loop partly 0.76 (too_few_quads); 2 loop NOT 0.24 (too_few_quads); 3 loop NOT 0.00 (too_few_quads); 6 loop NOT 0.05 (too_few_quads); 7 loop NOT 0.33 (too_few_quads); 14 density NOT 0.84 (unknown) | - | 1.46 | 222 | new_openings, strokes_not_followed |  |  |
| figure | 1000 guided sym | 0 | 1234 (1.23) | 0.958 | 6 (1.5%) | 0 | 26 | - | 0 / 0 | - | 9/1/6/11 | 3 loop NOT 0.00 (too_few_quads); 6 loop NOT 0.20 (too_few_quads); 7 loop NOT 0.17 (too_few_quads); 9 loop NOT 0.50 (too_few_quads); 12 flow partly 18 (conflict); 14 density NOT 0.91 (unknown); 12m flow NOT 21 (conflict) | yes | 1.99 | 174 | count_off_target, low_coverage, strokes_not_followed | count 1.23 |  |
| figure | 1000 sym | 0 | 1000 (1.00) | 0.943 | 2 (5.1%) | 0 | 12 | - | 2 / 16 | - | - |  | yes | 0.74 | 173 | low_coverage, new_openings |  |  |
| cape | 1000 | 5 | 1046 (1.05) | 0.833 | 1 (16.5%) | 0 | 38 | - | 0 / 0 | - | - |  | - | 2.3 | 157 | low_coverage |  |  |
| cape | 1000 guided | 5 | 944 (0.94) | 0.822 | 3 (14.7%) | 0 | 53 | - | 1 / 61 | - | 4/1/1/0 | 3 flow partly 20 (conflict); 5 loop NOT 0.42 (unknown) | - | 2.48 | 160 | low_coverage, new_openings, strokes_not_followed | 2 parts instead of 1 |  |
| cape | 1000 guided sym | 5 | 1262 (1.26) | 0.839 | 2 (11.6%) | 0 | 56 | - | 0 / 0 | - | 6/2/2/0 | 3 flow NOT 26 (conflict); 5 loop NOT 0.40 (unknown); 3m flow partly 18 (conflict); 3m flow partly 16 (conflict) | NO | 1.67 | 150 | symmetry_failed, count_off_target, low_coverage, strokes_not_followed | count 1.26 |  |
| cape | 1000 sym | 5 | 1046 (1.05) | 0.833 | 1 (16.5%) | 0 | 38 | - | 0 / 0 | - | - |  | NO | 1.99 | 172 | symmetry_failed, low_coverage |  |  |
| fins | 1000 | 5 | 1005 (1.00) | 0.739 | 5 (16.4%) | 0 | 32 | - | 0 / 0 | - | - |  | - | 4.19 | 404 | low_coverage |  |  |
| fins | 1000 guided | 5 | 993 (0.99) | 0.707 | 5 (18.1%) | 0 | 44 | - | 0 / 0 | - | 2/2/3/0 | 1 loop NOT 0.00 (unknown); 2 loop NOT 0.11 (too_few_quads); 3 flow partly 16 (unknown); 4 flow NOT 22 (conflict); 5 loop partly 0.83 (conflict) | - | 5.39 | 435 | low_coverage, strokes_not_followed |  |  |
| fins | 1000 guided sym | 5 | 1034 (1.03) | 0.701 | 6 (17.7%) | 0 | 50 | - | 0 / 0 | - | 4/2/5/0 | 1 loop NOT 0.00 (unknown); 2 loop NOT 0.19 (too_few_quads); 3 flow partly 16 (unknown); 4 flow NOT 21 (conflict); 3m flow partly 15 (unknown); 4m flow NOT 23 (conflict); 5m loop NOT 0.50 (conflict) | NO | 3.81 | 373 | symmetry_failed, low_coverage, strokes_not_followed |  |  |
| fins | 1000 sym | 0 | 2048 (2.05) | 0.921 | 8 (1.6%) | 0 | 24 | - | 0 / 0 | - | - |  | yes | 2.55 | 322 | count_off_target, low_coverage | count 2.05 |  |
| shirt | 1000 | 0 | 1039 (1.04) | 1.000 | 0 | 0 | 5 | 4/4 + 4/7 | 0 / 131 | - | - |  | - | 0.75 | 142 |  |  |  |
| shirt | 1000 guided | 0 | 928 (0.93) | 1.000 | 0 | 0 | 7 | 4/4 + 1/7 | 0 / 111 | - | 6/0/1/0 | 7 density NOT 0.93 (unknown) | - | 0.5 | 147 | strokes_not_followed |  |  |
| shirt | 1000 guided sym | 0 | 948 (0.95) | 1.000 | 0 | 0 | 9 | 4/4 + 1/7 | 0 / 113 | - | 11/0/1/0 | 7 density NOT 0.75 (unknown) | NO | 0.94 | 145 | symmetry_failed, strokes_not_followed |  |  |
| shirt | 1000 sym | 0 | 1002 (1.00) | 1.000 | 0 | 0 | 2 | 4/4 + 2/7 | 0 / 110 | - | - |  | yes | 0.47 | 116 |  |  |  |
| shirt | 1000 close | 0 | 943 (0.94) | 1.000 | 0 | 0 | 4 | 0/4 + 0/7 | 0 / 0 | - | - |  | - | 0.61 | 145 |  | 8.6% of the result is off the input |  |
| parts | 1000 | 0 | 1032 (1.03) | 0.958 | 6 (1.0%) | 0 | 12 | - | 0 / 0 | - | - |  | - | 0.82 | 166 | islands_skipped, low_coverage, islands_lost | 21 of 24 parts missing; 2 loose crumbs |  |
| parts | 1000 guided | 0 | 1077 (1.08) | 0.956 | 5 (1.2%) | 0 | 18 | - | 0 / 0 | - | 10/1/1/0 | 3 loop partly 0.61 (too_few_quads); 12 loop NOT 0.00 (too_few_quads) | - | 1.32 | 163 | islands_skipped, low_coverage, islands_lost, strokes_not_followed | 22 of 24 parts missing; 1 loose crumbs |  |
| parts | 1000 guided sym | 0 | 1038 (1.04) | 0.953 | 5 (1.1%) | 0 | 28 | - | 0 / 0 | - | 9/1/1/3 | 4 loop partly 0.66 (too_few_quads); 12 loop NOT 0.12 (too_few_quads) | yes | 0.73 | 128 | islands_skipped, low_coverage, islands_lost, strokes_not_followed | 21 of 24 parts missing; 2 loose crumbs |  |
| parts | 1000 sym | 0 | 1138 (1.14) | 0.959 | 5 (1.1%) | 0 | 12 | - | 0 / 0 | - | - |  | yes | 0.76 | 130 | islands_skipped, low_coverage, islands_lost | 21 of 24 parts missing; 2 loose crumbs |  |
| chain | 1000 | 0 | 1000 (1.00) | 0.992 | 2 (0.4%) | 0 | 0 | - | 0 / 0 | - | - |  | - | 0.34 | 113 |  |  |  |
| chain | 1000 guided | 0 | 2460 (2.46) | 0.904 | 1 (9.6%) | 0 | 6 | - | 1 / 6 | - | 3/0/2/0 | 1 loop NOT 0.19 (too_few_quads); 2 loop NOT 0.06 (too_few_quads) | - | 0.52 | 134 | count_off_target, low_coverage, islands_lost, new_openings, strokes_not_followed | count 2.46 |  |
| chain | 1000 guided sym | 0 | 2762 (2.76) | 0.915 | 4 (2.5%) | 0 | 16 | - | 0 / 0 | - | 3/2/0/4 | 2 loop partly 0.81 (too_few_quads); 5m density partly 0.83 (unknown) | yes | 0.39 | 89 | count_off_target, low_coverage | count 2.76 |  |
| chain | 1000 sym | 0 | 1636 (1.64) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.36 | 86 | count_off_target | count 1.64 |  |
| lattice | 1000 | 5 | 932 (0.93) | 0.594 | 19 (12.2%) | 0 | 50 | - | 0 / 0 | - | - |  | - | 1.59 | 146 | low_coverage |  |  |
| lattice | 1000 guided | 5 | 1016 (1.02) | 0.746 | 16 (7.6%) | 0 | 56 | - | 0 / 0 | - | 0/2/4/0 | 1 loop NOT 0.00 (too_few_quads); 2 loop NOT 0.00 (too_few_quads); 3 loop NOT 0.00 (too_few_quads); 4 flow partly 16 (unknown); 5 flow partly 16 (unknown); 6 density NOT - (unknown) | - | 1.59 | 143 | low_coverage, strokes_not_followed |  |  |
| lattice | 1000 guided sym | 5 | 981 (0.98) | 0.583 | 16 (11.8%) | 0 | 54 | - | 0 / 0 | - | 0/1/9/0 | 1 loop NOT 0.00 (too_few_quads); 2 loop NOT 0.00 (too_few_quads); 3 loop NOT 0.00 (too_few_quads); 4 flow partly 19 (unknown); 5 flow NOT 20 (unknown); 6 density NOT - (unknown); 1m loop NOT 0.00 (too_few_quads); 2m loop NOT 0.00 (too_few_quads); 5m flow NOT 21 (unknown); 6m density NOT 0.87 (unknown) | NO | 1.25 | 139 | symmetry_failed, low_coverage, strokes_not_followed |  |  |
| lattice | 1000 sym | 5 | 1336 (1.34) | 0.787 | 13 (6.8%) | 0 | 56 | - | 0 / 0 | - | - |  | NO | 1.22 | 141 | symmetry_failed, count_off_target, low_coverage | count 1.34 |  |
| mug | 1000 | 0 | 982 (0.98) | 0.966 | 1 (3.4%) | 0 | 10 | - | 0 / 0 | - | - |  | - | 0.71 | 120 | low_coverage |  |  |
| mug | 1000 guided | 0 | 1019 (1.02) | 0.993 | 1 (0.7%) | 0 | 12 | - | 0 / 0 | - | 4/0/2/0 | 3 loop NOT 0.00 (too_few_quads); 5 flow NOT 25 (unknown) | - | 0.87 | 122 | strokes_not_followed |  |  |
| mug | 1000 guided sym | 0 | 998 (1.00) | 0.997 | 0 | 0 | 12 | - | 0 / 0 | - | 3/1/2/1 | 3 loop NOT 0.00 (too_few_quads); 5 flow NOT 22 (conflict); 6 density partly 0.81 (unknown) | yes | 0.6 | 103 | strokes_not_followed |  |  |
| mug | 1000 sym | 0 | 1082 (1.08) | 0.996 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.62 | 103 |  |  |  |
| bracket | 1000 | 0 | 987 (0.99) | 0.997 | 0 | 0 | 22 | - | 0 / 0 | 4% | - |  | - | 1.36 | 161 |  |  |  |
| bracket | 1000 guided | 0 | 920 (0.92) | 0.998 | 0 | 0 | 40 | - | 0 / 0 | 2% | 4/1/1/0 | 2 loop NOT 0.57 (too_few_quads); 3 flow partly 19 (unknown) | - | 1.59 | 195 | strokes_not_followed |  |  |
| bracket | 1000 guided sym | 0 | 1052 (1.05) | 0.998 | 0 | 0 | 46 | - | 0 / 0 | 4% | 2/3/1/3 | 2 loop partly 0.63 (too_few_quads); 3 flow NOT 22 (unknown); 4 flow partly 17 (unknown); 5 loop partly 0.67 (unknown) | yes | 1.08 | 151 | strokes_not_followed |  |  |
| bracket | 1000 sym | 0 | 1042 (1.04) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | 3% | - |  | yes | 1.11 | 130 |  |  |  |
| bracket_raw | 1000 | 0 | 4676 (4.68) | 0.980 | 2 (0.3%) | 0 | 205 | - | 15 / 1261 | 1% | - |  | - | 9.29 | 115 | count_off_target, new_openings | count 4.68; 8 parts instead of 1 |  |
| bracket_raw | 1000 guided | 0 | 3739 (3.74) | 0.992 | 0 | 0 | 84 | - | 3 / 30 | 0% | 5/0/1/0 | 2 loop NOT 0.59 (unknown) | - | 6.25 | 155 | count_off_target, new_openings, strokes_not_followed | count 3.74 |  |
| bracket_raw | 1000 guided sym | 5 | 9397 (9.40) | 0.872 | 16 (2.8%) | 0 | 286 | - | 16 / 1262 | 0% | 3/2/4/0 | 1 loop NOT 0.05 (unknown); 2 loop NOT 0.25 (unknown); 6 density partly 0.74 (unknown); 1m loop NOT 0.50 (unknown); 4m flow NOT 21 (unknown); 6m density partly 0.74 (unknown) | NO | 35.71 | 210 | symmetry_failed, count_off_target, low_coverage, new_openings, strokes_not_followed | count 9.40; 9 parts instead of 1; 6.6% of the result is off the input |  |
| bracket_raw | 1000 sym | 0 | 4676 (4.68) | 0.980 | 2 (0.3%) | 0 | 205 | - | 15 / 1261 | 1% | - |  | NO | 12.0 | 115 | symmetry_failed, count_off_target, new_openings | count 4.68; 8 parts instead of 1 |  |
| stairs | 1000 | 0 | 921 (0.92) | 0.983 | 2 (1.1%) | 0 | 12 | - | ? / 28 | - | - |  | - | 0.67 | 139 | low_coverage, new_openings |  |  |
| stairs | 1000 guided | 0 | 1038 (1.04) | 0.984 | 2 (0.9%) | 0 | 18 | - | ? / 48 | - | 6/0/0/0 |  | - | 0.73 | 139 | low_coverage, new_openings |  |  |
| monkey_voxel | 1000 | 0 | 958 (0.96) | 1.000 | 0 | 0 | 0 | - | ? / 0 | - | - |  | - | 0.34 | 64 |  |  |  |
| monkey_voxel | 1000 guided | 0 | 976 (0.98) | 0.983 | 3 (0.8%) | 0 | 6 | - | ? / 0 | - | 4/1/0/0 | 2 loop partly 0.83 (too_few_quads) | - | 0.34 | 59 |  |  |  |
| monkey_voxel | 1000 guided sym | 0 | 1126 (1.13) | 1.000 | 0 | 0 | 4 | - | ? / 0 | - | 3/1/0/1 | 1 loop partly 0.80 (too_few_quads) | yes | 0.36 | 44 |  |  |  |
| monkey_voxel | 1000 sym | 0 | 984 (0.98) | 1.000 | 0 | 0 | 0 | - | ? / 0 | - | - |  | yes | 0.24 | 45 |  |  |  |
| scan | 1000 | 0 | 1056 (1.06) | 0.983 | 2 (1.0%) | 0 | 4 | 1/1 + 0/4 | 0 / 22 | - | - |  | - | 0.49 | 63 | islands_skipped | 6 of 7 parts missing |  |
| scan | 1000 guided | 0 | 998 (1.00) | 0.980 | 2 (1.1%) | 0 | 22 | 1/1 + 0/4 | 0 / 24 | - | 11/0/0/0 |  | - | 0.61 | 66 | islands_skipped, low_coverage | 6 of 7 parts missing |  |
| scan | 1000 guided sym | 0 | 997 (1.00) | 0.975 | 2 (1.4%) | 0 | 20 | 1/1 + 0/4 | 0 / 22 | - | 11/2/0/0 | 4 loop partly 0.70 (too_few_quads); 5 loop partly 0.69 (unknown) | NO | 0.84 | 71 | islands_skipped, symmetry_failed, low_coverage | 6 of 7 parts missing |  |
| scan | 1000 sym | 0 | 1056 (1.06) | 0.983 | 2 (1.0%) | 0 | 4 | 1/1 + 0/4 | 0 / 22 | - | - |  | NO | 0.7 | 66 | islands_skipped, symmetry_failed | 6 of 7 parts missing |  |
| scan | 1000 close | 0 | 992 (0.99) | 0.972 | 4 (1.0%) | 0 | 10 | 0/1 + 0/4 | 0 / 0 | - | - |  | - | 0.6 | 65 | islands_skipped | 6 of 7 parts missing |  |
| broken | 1000 | 0 | 1049 (1.05) | 0.987 | 2 (0.6%) | 0 | 8 | - | ? / 74 | - | - |  | - | 0.47 | 71 | nonmanifold_input, islands_skipped |  |  |
| broken | 1000 guided | 0 | 967 (0.97) | 0.972 | 3 (1.0%) | 0 | 18 | - | ? / 70 | - | 11/0/0/0 |  | - | 0.57 | 74 | nonmanifold_input, islands_skipped, low_coverage |  |  |
| broken | 1000 guided sym | 0 | 953 (0.95) | 0.938 | 4 (2.8%) | 0 | 29 | - | ? / 85 | - | 11/1/1/0 | 5 loop NOT 0.23 (too_few_quads); 9 flow partly 17 (unknown) | NO | 0.91 | 76 | nonmanifold_input, islands_skipped, symmetry_failed, low_coverage, strokes_not_followed | 4.0% of the result is off the input |  |
| broken | 1000 sym | 0 | 1049 (1.05) | 0.987 | 2 (0.6%) | 0 | 8 | - | ? / 74 | - | - |  | NO | 0.68 | 73 | nonmanifold_input, islands_skipped, symmetry_failed |  |  |

### organic: 20000 quads, each mesh's own settings

`engine/build/X2/retopro-engine`, sha256 `be180025509b7ab7`, 2026-12-23 22:09, load 7 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| head | 20000 | 0 | 20358 (1.02) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 8.7 | 728 |  |  |  |
| head | 20000 guided | 0 | 20209 (1.01) | 1.000 | 0 | 0 | 24 | - | 0 / 0 | - | 11/0/0/0 |  | - | 10.48 | 700 |  |  |  |
| head | 20000 guided sym | 0 | 20947 (1.05) | 1.000 | 0 | 0 | 28 | - | 0 / 0 | - | 13/1/0/0 | 5 loop partly 0.72 (unknown) | NO | 18.41 | 730 | symmetry_failed |  |  |
| head | 20000 sym | 0 | 17018 (0.85) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | - |  | yes | 8.3 | 496 |  |  |  |
| sculpt_1m | 20000 | 0 | 19776 (0.99) | 1.000 | 0 | 0 | 18 | - | 1 / 4 | - | - |  | - | 11.14 | 868 | new_openings |  |  |
| sculpt_1m | 20000 guided | 0 | 20308 (1.02) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | 11/0/0/0 |  | - | 11.3 | 854 |  |  |  |
| sculpt_1m | 20000 guided sym | 0 | 20198 (1.01) | 1.000 | 0 | 0 | 38 | - | 0 / 0 | - | 10/0/0/4 |  | yes | 5.71 | 553 |  |  |  |
| sculpt_1m | 20000 sym | 0 | 19036 (0.95) | 1.000 | 0 | 0 | 20 | - | 0 / 0 | - | - |  | yes | 4.81 | 564 |  |  |  |
| head_far | 20000 | 0 | 20155 (1.01) | 1.000 | 0 | 0 | 6 | - | 0 / 0 | - | - |  | - | 5.45 | 503 |  |  |  |
| head_far | 20000 guided | 0 | 20293 (1.01) | 1.000 | 0 | 0 | 24 | - | 0 / 0 | - | 11/0/0/0 |  | - | 8.0 | 486 |  |  |  |
| head_far | 20000 guided sym | 0 | 18880 (0.94) | 1.000 | 0 | 0 | 40 | - | 0 / 0 | - | 9/1/0/4 | 5 loop partly 0.77 (unknown) | yes | 3.93 | 306 |  |  |  |
| head_far | 20000 sym | 0 | 20486 (1.02) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 3.44 | 290 |  |  |  |
| head_huge | 20000 | 0 | 20046 (1.00) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | - |  | - | 5.5 | 508 |  |  |  |
| head_huge | 20000 guided | 0 | 20534 (1.03) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | 11/0/0/0 |  | - | 7.31 | 462 |  |  |  |
| head_huge | 20000 guided sym | 0 | 20768 (1.04) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | 9/1/0/4 | 5 loop partly 0.84 (unknown) | yes | 3.3 | 285 |  |  |  |
| head_huge | 20000 sym | 0 | 19532 (0.98) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | - |  | yes | 2.85 | 292 |  |  |  |
| head_tiny | 20000 | 0 | 20102 (1.01) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 6.06 | 501 |  |  |  |
| head_tiny | 20000 guided | 0 | 20168 (1.01) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | 11/0/0/0 |  | - | 7.27 | 500 |  |  |  |
| head_tiny | 20000 guided sym | 0 | 20768 (1.04) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | 9/1/0/4 | 5 loop partly 0.84 (unknown) | yes | 3.35 | 300 |  |  |  |
| head_tiny | 20000 sym | 0 | 19458 (0.97) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 2.88 | 287 |  |  |  |
| figure | 20000 | 0 | 19871 (0.99) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | - |  | - | 5.4 | 543 |  |  |  |
| figure | 20000 guided | 0 | 20479 (1.02) | 1.000 | 0 | 0 | 34 | - | 0 / 0 | - | 15/0/0/0 |  | - | 8.65 | 606 |  |  |  |
| figure | 20000 guided sym | 0 | 21092 (1.05) | 1.000 | 0 | 0 | 44 | - | 0 / 0 | - | 14/2/0/11 | 8 loop partly 0.80 (conflict); 12 flow partly 18 (conflict) | yes | 4.61 | 368 |  |  |  |
| figure | 20000 sym | 0 | 20528 (1.03) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 2.63 | 328 |  |  |  |
| cape | 20000 | 0 | 20044 (1.00) | 0.998 | 0 | 0 | 30 | - | 0 / 0 | - | - |  | - | 14.22 | 881 |  |  |  |
| cape | 20000 guided | 0 | 20850 (1.04) | 0.997 | 0 | 0 | 72 | - | 0 / 0 | - | 4/2/0/0 | 5 loop partly 0.84 (unknown); 6 density partly 0.76 (unknown) | - | 19.8 | 891 |  |  |  |
| cape | 20000 guided sym | 0 | 20702 (1.04) | 0.998 | 0 | 0 | 60 | - | 0 / 0 | - | 4/3/0/3 | 3 flow partly 18 (unknown); 6 density partly 0.68 (unknown); 3m flow partly 17 (conflict) | yes | 7.03 | 461 |  |  |  |
| cape | 20000 sym | 0 | 19766 (0.99) | 0.997 | 0 | 0 | 36 | - | 0 / 0 | - | - |  | yes | 5.93 | 476 |  |  |  |
| fins | 20000 | 0 | 20122 (1.01) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | - | 9.41 | 913 |  |  |  |
| fins | 20000 guided | 0 | 20573 (1.03) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | 4/1/2/0 | 1 loop partly 0.78 (unknown); 5 loop NOT 0.17 (conflict); 7 density NOT 0.89 (unknown) | - | 13.99 | 879 | strokes_not_followed |  |  |
| fins | 20000 guided sym | 0 | 20466 (1.02) | 1.000 | 0 | 0 | 52 | - | 2 / 22 | - | 4/2/1/4 | 1 loop partly 0.60 (unknown); 5 loop NOT 0.20 (conflict); 7 density partly 0.85 (unknown) | yes | 6.3 | 521 | new_openings, strokes_not_followed |  |  |
| fins | 20000 sym | 0 | 19696 (0.98) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | - |  | yes | 4.91 | 547 |  |  |  |
| shirt | 20000 | 0 | 20047 (1.00) | 1.000 | 0 | 0 | 7 | 4/4 + 6/7 | 0 / 587 | - | - |  | - | 6.35 | 661 |  | 2 parts instead of 1 |  |
| shirt | 20000 guided | 0 | 20185 (1.01) | 1.000 | 0 | 0 | 21 | 4/4 + 7/7 | 0 / 627 | - | 6/1/0/0 | 7 density partly 0.66 (unknown) | - | 6.7 | 651 |  |  |  |
| shirt | 20000 guided sym | 0 | 21392 (1.07) | 1.000 | 0 | 0 | 16 | 4/4 + 7/7 | 0 / 664 | - | 11/1/1/0 | 7 density NOT 0.72 (unknown); 7m density partly 0.68 (unknown) | NO | 7.58 | 645 | symmetry_failed, strokes_not_followed | 3 parts instead of 1 |  |
| shirt | 20000 sym | 0 | 20047 (1.00) | 1.000 | 0 | 0 | 7 | 4/4 + 6/7 | 0 / 587 | - | - |  | NO | 9.16 | 695 | symmetry_failed | 2 parts instead of 1 |  |
| shirt | 20000 close | 0 | 20020 (1.00) | 1.000 | 0 | 0 | 12 | 4/4 + 0/7 | 0 / 490 | - | - |  | - | 7.92 | 658 |  |  |  |
| parts | 20000 | 0 | 20044 (1.00) | 0.994 | 0 | 0 | 20 | - | 0 / 0 | - | - |  | - | 5.97 | 674 | islands_lost | **report says 4 parts are missing or left out, but 19 are**; 5 doubled faces; 1 of 24 parts missing; 18 loose crumbs |  |
| parts | 20000 guided | 0 | 20489 (1.02) | 0.991 | 2 (0.5%) | 0 | 26 | - | 0 / 0 | - | 12/0/0/0 |  | - | 8.0 | 652 | islands_lost | **report says 12 parts are missing or left out, but 19 are**; 1 doubled faces; 13 of 24 parts missing; 6 loose crumbs |  |
| parts | 20000 guided sym | 0 | 20548 (1.03) | 0.993 | 1 (0.3%) | 0 | 32 | - | 0 / 0 | - | 16/0/0/0 |  | NO | 13.42 | 700 | symmetry_failed, islands_lost | **report says 6 parts are missing or left out, but 21 are**; 5 doubled faces; 6 of 24 parts missing; 15 loose crumbs |  |
| parts | 20000 sym | 0 | 20044 (1.00) | 0.994 | 0 | 0 | 20 | - | 0 / 0 | - | - |  | NO | 9.09 | 722 | symmetry_failed, islands_lost | **report says 4 parts are missing or left out, but 19 are**; 5 doubled faces; 1 of 24 parts missing; 18 loose crumbs |  |
| chain | 20000 | 0 | 20988 (1.05) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 0.55 | 401 |  |  |  |
| chain | 20000 guided | 0 | 19176 (0.96) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | 5/0/0/0 |  | - | 0.57 | 372 |  |  |  |
| chain | 20000 guided sym | 0 | 20366 (1.02) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | 5/0/0/4 |  | yes | 0.5 | 235 |  |  |  |
| chain | 20000 sym | 0 | 21392 (1.07) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.55 | 217 |  |  |  |
| lattice | 20000 | 0 | 19843 (0.99) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 7.55 | 628 |  |  |  |
| lattice | 20000 guided | 0 | 19963 (1.00) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | 5/1/0/0 | 6 density partly 0.85 (unknown) | - | 6.84 | 627 |  |  |  |
| lattice | 20000 guided sym | 0 | 20390 (1.02) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | 5/1/0/4 | 6 density partly 0.85 (unknown) | yes | 3.56 | 377 |  |  |  |
| lattice | 20000 sym | 0 | 19843 (0.99) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | NO | 9.95 | 676 | symmetry_failed |  |  |
| mug | 20000 | 0 | 20390 (1.02) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 4.96 | 674 |  |  |  |
| mug | 20000 guided | 0 | 19995 (1.00) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | 4/1/1/0 | 5 flow partly 17 (unknown); 6 density NOT 0.96 (unknown) | - | 5.46 | 649 | strokes_not_followed |  |  |
| mug | 20000 guided sym | 0 | 21112 (1.06) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | 3/2/1/2 | 1 loop partly 0.77 (unknown); 5 flow partly 16 (unknown); 6 density NOT 0.93 (unknown) | yes | 2.82 | 353 | strokes_not_followed |  |  |
| mug | 20000 sym | 0 | 20048 (1.00) | 1.000 | 0 | 0 | 6 | - | 0 / 0 | - | - |  | yes | 2.5 | 372 |  |  |  |
| bracket | 20000 | 0 | 21004 (1.05) | 1.000 | 0 | 0 | 92 | - | 1 / 18 | 4% | - |  | - | 43.87 | 1143 |  | **no new_openings warning** |  |
| bracket | 20000 guided | 0 | 20305 (1.02) | 1.000 | 0 | 0 | 166 | - | 2 / 20 | 6% | 5/1/0/0 | 5 loop partly 0.75 (unknown) | - | 82.86 | 1154 |  | **no new_openings warning** |  |
| bracket | 20000 guided sym | 0 | 20602 (1.03) | 1.000 | 0 | 0 | 206 | - | 0 / 0 | 7% | 7/0/0/4 |  | yes | 11.67 | 405 |  |  |  |
| bracket | 20000 sym | 0 | 32672 (1.63) | 1.000 | 0 | 0 | 90 | - | 0 / 0 | 3% | - |  | yes | 15.32 | 702 | count_off_target | count 1.63; 2 parts instead of 1; 1 loose crumbs |  |
| bracket_raw | 20000 | 0 | 20030 (1.00) | 1.000 | 0 | 0 | 206 | - | 3 / 86 | 1% | - |  | - | 40.38 | 956 | new_openings |  |  |
| bracket_raw | 20000 guided | 0 | 20577 (1.03) | 1.000 | 0 | 0 | 268 | - | 3 / 90 | 3% | 6/0/0/0 |  | - | 47.93 | 944 | new_openings |  |  |
| bracket_raw | 20000 guided sym | 0 | 20487 (1.02) | 1.000 | 0 | 0 | 312 | - | 0 / 0 | 3% | 11/0/0/0 |  | NO | 66.0 | 985 | symmetry_failed |  |  |
| bracket_raw | 20000 sym | 0 | 20030 (1.00) | 1.000 | 0 | 0 | 206 | - | 3 / 86 | 1% | - |  | NO | 49.43 | 1006 | symmetry_failed, new_openings |  |  |
| stairs | 20000 | 0 | 19980 (1.00) | 1.000 | 0 | 0 | 30 | - | ? / 0 | - | - |  | - | 11.02 | 785 |  |  |  |
| stairs | 20000 guided | 0 | 20258 (1.01) | 1.000 | 0 | 0 | 52 | - | ? / 0 | - | 6/0/0/0 |  | - | 13.89 | 785 |  |  |  |
| monkey_voxel | 20000 | 0 | 19808 (0.99) | 1.000 | 0 | 0 | 0 | - | ? / 0 | - | - |  | - | 3.53 | 501 |  |  |  |
| monkey_voxel | 20000 guided | 0 | 20061 (1.00) | 1.000 | 0 | 0 | 6 | - | ? / 0 | - | 4/0/1/0 | 5 density NOT 0.88 (unknown) | - | 4.94 | 474 | strokes_not_followed |  |  |
| monkey_voxel | 20000 guided sym | 0 | 19910 (1.00) | 1.000 | 0 | 0 | 10 | - | ? / 0 | - | 3/1/0/1 | 5 density partly 0.81 (unknown) | yes | 2.37 | 247 |  |  |  |
| monkey_voxel | 20000 sym | 0 | 20158 (1.01) | 1.000 | 0 | 0 | 0 | - | ? / 0 | - | - |  | yes | 1.86 | 258 |  |  |  |
| scan | 20000 | 0 | 20096 (1.00) | 0.999 | 0 | 0 | 12 | 4/4 + 1/1 | 0 / 132 | - | - |  | - | 2.68 | 417 | islands_skipped, islands_lost | 6 of 7 parts missing |  |
| scan | 20000 guided | 0 | 19610 (0.98) | 0.999 | 0 | 0 | 27 | 4/4 + 1/1 | 0 / 153 | - | 11/0/0/0 |  | - | 6.43 | 482 | islands_skipped, islands_lost | 6 of 7 parts missing |  |
| scan | 20000 guided sym | 0 | 20327 (1.02) | 0.999 | 0 | 0 | 21 | 4/5 + 0/0 | 0 / 125 | - | 14/0/0/0 |  | NO | 9.59 | 508 | islands_skipped, symmetry_failed, islands_lost | 6 of 7 parts missing; 1 of 5 large openings closed |  |
| scan | 20000 sym | 0 | 18850 (0.94) | 0.999 | 0 | 0 | 2 | 3/4 + 0/1 | 2 / 144 | - | - |  | yes | 2.18 | 242 | islands_skipped, islands_lost | 6 of 7 parts missing; 1 of 4 large openings closed |  |
| scan | 20000 close | 0 | 20106 (1.01) | 0.999 | 0 | 0 | 10 | 1/4 + 0/1 | 0 / 88 | - | - |  | - | 2.98 | 425 | islands_skipped, islands_lost | 6 of 7 parts missing |  |
| broken | 20000 | 0 | 20032 (1.00) | 0.999 | 0 | 0 | 21 | - | ? / 275 | - | - |  | - | 4.67 | 492 | nonmanifold_input, islands_skipped, islands_lost |  |  |
| broken | 20000 guided | 0 | 20809 (1.04) | 0.999 | 0 | 0 | 118 | - | ? / 1728 | - | 10/0/1/0 | 4 loop NOT 0.15 (conflict) | - | 20.95 | 494 | nonmanifold_input, islands_skipped, islands_lost, strokes_not_followed | 1 doubled faces; 2 loose crumbs |  |
| broken | 20000 guided sym | 0 | 20462 (1.02) | 1.000 | 0 | 0 | 68 | - | ? / 302 | - | 14/0/0/0 |  | NO | 10.93 | 532 | nonmanifold_input, islands_skipped, symmetry_failed, islands_lost | 17 loose crumbs |  |
| broken | 20000 sym | 0 | 20032 (1.00) | 0.999 | 0 | 0 | 21 | - | ? / 275 | - | - |  | NO | 6.67 | 476 | nonmanifold_input, islands_skipped, symmetry_failed, islands_lost |  |  |

### organic: 5000 quads, ORGANIC settings for every mesh

`engine/build/X2/retopro-engine`, sha256 `be180025509b7ab7`, 2026-12-23 22:12, load 16 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bracket | 5000 | 0 | 5059 (1.01) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | 4% | - |  | - | 3.2 | 278 |  |  |  |
| bracket | 5000 guided | 0 | 5305 (1.06) | 1.000 | 0 | 0 | 44 | - | 0 / 0 | 10% | 6/0/0/0 |  | - | 4.47 | 279 |  |  |  |
| bracket | 5000 guided sym | 0 | 5176 (1.04) | 1.000 | 0 | 0 | 58 | - | 2 / 16 | 17% | 7/0/0/4 |  | yes | 2.17 | 194 |  | **no new_openings warning** |  |
| bracket | 5000 sym | 0 | 5234 (1.05) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | 9% | - |  | yes | 1.63 | 188 |  |  |  |
| bracket_raw | 5000 | 0 | 5054 (1.01) | 0.999 | 0 | 0 | 139 | - | 10 / 807 | 1% | - |  | - | 7.83 | 291 | new_openings | 4 parts instead of 1 |  |
| bracket_raw | 5000 guided | 0 | 5130 (1.03) | 1.000 | 0 | 0 | 147 | - | 5 / 431 | 4% | 6/0/0/0 |  | - | 9.42 | 274 | new_openings | 4 parts instead of 1 |  |
| bracket_raw | 5000 guided sym | 0 | 5054 (1.01) | 0.999 | 0 | 0 | 166 | - | 8 / 618 | 4% | 10/1/0/0 | 2 loop partly 0.84 (unknown) | NO | 12.29 | 268 | symmetry_failed, new_openings | 6 parts instead of 1 |  |
| bracket_raw | 5000 sym | 0 | 5054 (1.01) | 0.999 | 0 | 0 | 139 | - | 10 / 807 | 1% | - |  | NO | 10.93 | 276 | symmetry_failed, new_openings | 4 parts instead of 1 |  |
| stairs | 5000 | 0 | 5195 (1.04) | 1.000 | 0 | 0 | 30 | - | ? / 40 | - | - |  | - | 2.83 | 294 | new_openings |  |  |
| stairs | 5000 guided | 0 | 5228 (1.05) | 0.999 | 0 | 0 | 55 | - | ? / 51 | - | 6/0/0/0 |  | - | 3.28 | 271 | new_openings |  |  |
| fins | 5000 | 0 | 5232 (1.05) | 0.964 | 4 (2.0%) | 0 | 92 | - | 1 / 8 | - | - |  | - | 6.35 | 395 | low_coverage, new_openings |  |  |
| fins | 5000 guided | 0 | 5016 (1.00) | 0.968 | 6 (0.6%) | 0 | 100 | - | 0 / 0 | - | 3/2/2/0 | 1 loop NOT 0.30 (unknown); 2 loop NOT 0.31 (unknown); 4 flow partly 18 (conflict); 7 density partly 0.68 (unknown) | - | 7.39 | 429 | low_coverage, strokes_not_followed |  |  |
| fins | 5000 guided sym | 0 | 4928 (0.99) | 0.971 | 4 (0.6%) | 0 | 118 | - | 2 / 32 | - | 3/2/2/4 | 1 loop NOT 0.29 (unknown); 2 loop partly 0.60 (unknown); 4 flow partly 16 (conflict); 5 loop NOT 0.44 (conflict) | yes | 3.9 | 317 | new_openings, strokes_not_followed |  |  |
| fins | 5000 sym | 0 | 5192 (1.04) | 0.989 | 2 (0.3%) | 0 | 54 | - | 0 / 0 | - | - |  | yes | 2.42 | 369 |  |  |  |
| cape | 5000 | 0 | 5220 (1.04) | 0.985 | 2 (0.3%) | 0 | 50 | - | 0 / 0 | - | - |  | - | 3.99 | 256 |  |  |  |
| cape | 5000 guided | 0 | 4896 (0.98) | 0.985 | 2 (0.3%) | 0 | 66 | - | 0 / 0 | - | 5/1/0/0 | 3 flow partly 19 (conflict) | - | 4.13 | 266 |  |  |  |
| cape | 5000 guided sym | 0 | 5084 (1.02) | 0.993 | 0 | 0 | 56 | - | 0 / 0 | - | 4/1/2/3 | 3 flow NOT 22 (unknown); 6 density partly 0.68 (unknown); 3m flow NOT 23 (conflict) | yes | 1.6 | 164 | strokes_not_followed |  |  |
| cape | 5000 sym | 0 | 5040 (1.01) | 0.992 | 0 | 0 | 38 | - | 0 / 0 | - | - |  | yes | 1.5 | 148 |  |  |  |
| mug | 5000 | 0 | 5054 (1.01) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | - |  | - | 1.46 | 208 |  |  |  |
| mug | 5000 guided | 0 | 4946 (0.99) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | 4/1/1/0 | 5 flow partly 19 (unknown); 6 density NOT 0.97 (unknown) | - | 1.72 | 217 | strokes_not_followed |  |  |
| mug | 5000 guided sym | 0 | 5210 (1.04) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | 4/2/0/2 | 5 flow partly 16 (unknown); 6 density partly 0.76 (unknown) | yes | 0.87 | 142 |  |  |  |
| mug | 5000 sym | 0 | 4836 (0.97) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.92 | 151 |  |  |  |
| shirt | 5000 | 0 | 5076 (1.02) | 1.000 | 0 | 0 | 10 | 4/4 + 3/7 | 0 / 274 | - | - |  | - | 1.73 | 211 |  |  |  |
| shirt | 5000 guided | 0 | 5118 (1.02) | 1.000 | 0 | 0 | 4 | 4/4 + 3/7 | 0 / 284 | - | 6/1/0/0 | 7 density partly 0.67 (unknown) | - | 1.18 | 200 |  |  |  |
| shirt | 5000 guided sym | 0 | 4981 (1.00) | 1.000 | 0 | 0 | 16 | 4/4 + 3/7 | 0 / 286 | - | 11/1/1/0 | 7 density NOT 0.69 (unknown); 7m density partly 0.68 (unknown) | NO | 3.38 | 228 | symmetry_failed, strokes_not_followed |  |  |
| shirt | 5000 sym | 0 | 5094 (1.02) | 1.000 | 0 | 0 | 4 | 4/4 + 0/7 | 0 / 242 | - | - |  | yes | 0.9 | 149 |  |  |  |
| shirt | 5000 close | 0 | 5083 (1.02) | 1.000 | 0 | 0 | 4 | 1/4 + 0/7 | 0 / 86 | - | - |  | - | 1.6 | 214 |  | 5.6% of the result is off the input |  |

## Engine: hard

### hard: 5000 quads, each mesh's own settings

`engine/build/X2/retopro-engine-hard`, sha256 `489670387e79d032`, 2026-12-23 22:01, load 7 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| head | 5000 | 0 | 4946 (0.99) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 1.61 | 241 |  |  | same |
| head | 5000 guided | 0 | 5151 (1.03) | 0.999 | 0 | 0 | 12 | - | 0 / 0 | - | 11/0/0/0 |  | - | 1.91 | 264 |  |  | same |
| head | 5000 guided sym | 0 | 5102 (1.02) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 1.22 | 158 |  |  | non-quads 32 -> 18; symmetry NO -> yes; 2.65 s -> 1.22 s |
| head | 5000 sym | 0 | 5148 (1.03) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | - |  | yes | 0.99 | 175 |  |  |  |
| sculpt_3m | 5000 | 0 | 4680 (0.94) | 1.000 | 0 | 0 | 26 | - | 0 / 0 | - | - |  | - | 4.8 | 1330 |  |  |  |
| sculpt_3m | 5000 guided | 0 | 4968 (0.99) | 0.998 | 0 | 0 | 44 | - | 0 / 0 | - | 11/0/0/0 |  | - | 7.21 | 1467 |  |  |  |
| sculpt_3m | 5000 guided sym | 0 | 5252 (1.05) | 1.000 | 0 | 0 | 58 | - | 0 / 0 | - | 12/1/0/0 | 5 loop partly 0.83 (unknown) | NO | 10.88 | 1526 | symmetry_failed |  |  |
| sculpt_3m | 5000 sym | 0 | 4762 (0.95) | 1.000 | 0 | 0 | 24 | - | 0 / 0 | - | - |  | yes | 4.94 | 998 |  | 3 parts instead of 1; 2 loose crumbs |  |
| sculpt_1m | 5000 | 0 | 5154 (1.03) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | - |  | - | 1.98 | 519 |  |  | same |
| sculpt_1m | 5000 guided | 0 | 4888 (0.98) | 0.999 | 0 | 0 | 28 | - | 0 / 0 | - | 11/0/0/0 |  | - | 3.34 | 521 |  |  | same |
| sculpt_1m | 5000 guided sym | 0 | 5192 (1.04) | 1.000 | 0 | 0 | 26 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 2.47 | 402 |  |  | symmetry NO -> yes |
| sculpt_1m | 5000 sym | 0 | 5068 (1.01) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | - |  | yes | 1.69 | 399 |  |  |  |
| head_far | 5000 | 0 | 5050 (1.01) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | - |  | - | 1.39 | 179 |  |  | same |
| head_far | 5000 guided | 0 | 5192 (1.04) | 0.999 | 0 | 0 | 17 | - | 1 / 27 | - | 11/0/0/0 |  | - | 1.74 | 184 | new_openings |  | same |
| head_far | 5000 guided sym | 0 | 4680 (0.94) | 1.000 | 0 | 0 | 54 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 0.9 | 120 |  |  | non-quads 26 -> 54; symmetry NO -> yes; 2.42 s -> 0.9 s |
| head_far | 5000 sym | 0 | 5032 (1.01) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | yes | 1.25 | 116 |  |  |  |
| head_huge | 5000 | 0 | 5294 (1.06) | 0.999 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | - | 0.85 | 159 |  |  | same |
| head_huge | 5000 guided | 0 | 4832 (0.97) | 0.999 | 0 | 0 | 20 | - | 0 / 0 | - | 11/0/0/0 |  | - | 1.74 | 196 |  |  | same |
| head_huge | 5000 guided sym | 0 | 4374 (0.87) | 1.000 | 0 | 0 | 28 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 2.09 | 201 |  |  | holes 1 -> 0; open edges 8 -> 0 |
| head_huge | 5000 sym | 0 | 4678 (0.94) | 0.994 | 2 (0.3%) | 0 | 22 | - | 0 / 0 | - | - |  | yes | 0.8 | 111 |  |  |  |
| head_tiny | 5000 | 0 | 4911 (0.98) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | - |  | - | 1.38 | 181 |  |  | same |
| head_tiny | 5000 guided | 0 | 5113 (1.02) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | - | 11/0/0/0 |  | - | 1.74 | 196 |  |  | same |
| head_tiny | 5000 guided sym | 0 | 5126 (1.03) | 0.984 | 2 (0.8%) | 0 | 20 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 1.32 | 119 |  |  | same |
| head_tiny | 5000 sym | 0 | 5206 (1.04) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | yes | 0.73 | 103 |  |  |  |
| figure | 5000 | 0 | 5298 (1.06) | 0.999 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | - | 1.91 | 248 |  |  | same |
| figure | 5000 guided | 0 | 5083 (1.02) | 0.999 | 0 | 0 | 30 | - | 0 / 0 | - | 11/2/2/0 | 4 loop NOT 0.59 (unknown); 5 loop partly 0.78 (unknown); 7 loop NOT 0.32 (too_few_quads); 14 density partly 0.66 (unknown) | - | 3.09 | 321 | strokes_not_followed |  | same |
| figure | 5000 guided sym | 0 | 4898 (0.98) | 0.995 | 2 (0.2%) | 0 | 54 | - | 0 / 0 | - | 12/3/1/11 | 7 loop NOT 0.21 (too_few_quads); 12 flow partly 19 (conflict); 14 density partly 0.62 (unknown); 12m flow partly 16 (conflict) | yes | 3.73 | 312 | strokes_not_followed |  | holes 2 -> 0; open edges 8 -> 0; partly/not followed 2/2 -> 3/1 |
| figure | 5000 sym | 0 | 4884 (0.98) | 0.999 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | yes | 1.08 | 186 |  |  |  |
| cape | 5000 | 0 | 5277 (1.06) | 0.999 | 0 | 0 | 62 | - | 0 / 0 | - | - |  | - | 3.37 | 256 |  |  | same |
| cape | 5000 guided | 0 | 4776 (0.96) | 0.999 | 0 | 0 | 78 | - | 0 / 0 | - | 3/3/0/0 | 3 flow partly 18 (conflict); 5 loop partly 0.74 (unknown); 6 density partly 0.71 (unknown) | - | 3.05 | 249 |  |  | same |
| cape | 5000 guided sym | 0 | 5256 (1.05) | 1.000 | 0 | 0 | 50 | - | 0 / 0 | - | 3/2/2/3 | 3 flow NOT 21 (unknown); 5 loop partly 0.83 (unknown); 6 density partly 0.71 (unknown); 3m flow NOT 22 (conflict) | yes | 0.87 | 139 | strokes_not_followed |  | same |
| cape | 5000 sym | 0 | 4984 (1.00) | 1.000 | 0 | 0 | 56 | - | 2 / 18 | - | - |  | yes | 1.25 | 159 | new_openings |  |  |
| fins | 5000 | 0 | 4888 (0.98) | 0.994 | 1 (0.2%) | 0 | 60 | - | 0 / 0 | - | - |  | - | 6.02 | 385 |  |  | same |
| fins | 5000 guided | 0 | 5018 (1.00) | 0.987 | 1 (0.3%) | 0 | 107 | - | 2 / 25 | - | 2/4/1/0 | 1 loop NOT 0.54 (unknown); 2 loop partly 0.76 (unknown); 3 flow partly 15 (unknown); 4 flow partly 16 (conflict); 7 density partly 0.74 (unknown) | - | 6.83 | 444 | new_openings, strokes_not_followed |  | same |
| fins | 5000 guided sym | 0 | 4955 (0.99) | 0.988 | 0 | 0 | 122 | - | 4 / 42 | - | 5/4/2/0 | 1 loop NOT 0.35 (unknown); 2 loop NOT 0.47 (unknown); 4 flow partly 16 (conflict); 7 density partly 0.77 (unknown); 4m flow partly 16 (conflict); 7m density partly 0.73 (unknown) | NO | 8.8 | 432 | symmetry_failed, new_openings, strokes_not_followed |  | holes 3 -> 4; open edges 32 -> 42 |
| fins | 5000 sym | 0 | 4758 (0.95) | 0.997 | 0 | 0 | 56 | - | 0 / 0 | - | - |  | yes | 2.12 | 351 |  |  |  |
| shirt | 5000 | 0 | 5126 (1.03) | 1.000 | 0 | 0 | 6 | 4/4 + 0/7 | 0 / 240 | - | - |  | - | 1.25 | 213 |  |  | open edges 241 -> 240 |
| shirt | 5000 guided | 0 | 4957 (0.99) | 1.000 | 0 | 0 | 10 | 4/4 + 2/7 | 0 / 244 | - | 6/1/0/0 | 7 density partly 0.57 (unknown) | - | 1.46 | 206 |  |  | open edges 245 -> 244 |
| shirt | 5000 guided sym | 0 | 5242 (1.05) | 1.000 | 0 | 0 | 10 | 4/4 + 2/7 | 0 / 234 | - | 6/2/0/5 | 6 flow partly 19 (unknown); 7 density partly 0.62 (unknown) | yes | 0.82 | 144 |  |  | holes 1 -> 0; open edges 250 -> 234 |
| shirt | 5000 sym | 0 | 5126 (1.03) | 1.000 | 0 | 0 | 6 | 4/4 + 0/7 | 0 / 240 | - | - |  | NO | 1.97 | 242 | symmetry_failed |  |  |
| shirt | 5000 close | 0 | 5151 (1.03) | 1.000 | 0 | 0 | 12 | 1/4 + 0/7 | 0 / 86 | - | - |  | - | 1.29 | 215 |  | 5.8% of the result is off the input |  |
| parts | 5000 | 0 | 4926 (0.99) | 0.995 | 1 (0.2%) | 0 | 10 | - | 1 / 8 | - | - |  | - | 1.63 | 231 | islands_lost, new_openings | **report says 5 parts are missing or left out, but 20 are**; 5 doubled faces; 12 of 24 parts missing; 8 loose crumbs | same |
| parts | 5000 guided | 0 | 5059 (1.01) | 0.993 | 2 (0.4%) | 0 | 24 | - | 0 / 0 | - | 12/0/0/0 |  | - | 2.05 | 255 | islands_lost | **report says 6 parts are missing or left out, but 20 are**; 6 doubled faces; 11 of 24 parts missing; 9 loose crumbs | same |
| parts | 5000 guided sym | 0 | 5106 (1.02) | 0.991 | 2 (0.4%) | 0 | 28 | - | 0 / 0 | - | 13/2/0/0 | 12 loop partly 0.60 (too_few_quads); 12m loop partly 0.64 (too_few_quads) | NO | 3.08 | 291 | symmetry_failed, islands_lost | **report says 11 parts are missing or left out, but 20 are**; 1 doubled faces; 16 of 24 parts missing; 4 loose crumbs | same |
| parts | 5000 sym | 0 | 4926 (0.99) | 0.995 | 1 (0.2%) | 0 | 10 | - | 1 / 8 | - | - |  | NO | 2.37 | 240 | symmetry_failed, islands_lost, new_openings | **report says 5 parts are missing or left out, but 20 are**; 5 doubled faces; 12 of 24 parts missing; 8 loose crumbs |  |
| chain | 5000 | 0 | 4968 (0.99) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 0.21 | 149 |  |  | same |
| chain | 5000 guided | 0 | 5217 (1.04) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | 5/0/0/0 |  | - | 0.32 | 149 |  |  | same |
| chain | 5000 guided sym | 0 | 5078 (1.02) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | 4/1/0/4 | 5m density partly 0.78 (unknown) | yes | 0.29 | 101 |  |  | same |
| chain | 5000 sym | 0 | 5040 (1.01) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.25 | 106 |  |  |  |
| lattice | 5000 | 0 | 5344 (1.07) | 1.000 | 0 | 0 | 22 | - | 0 / 0 | - | - |  | - | 1.18 | 175 |  |  | same |
| lattice | 5000 guided | 0 | 5118 (1.02) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | 5/1/0/0 | 6 density partly 0.75 (unknown) | - | 2.16 | 210 |  |  | same |
| lattice | 5000 guided sym | 0 | 5337 (1.07) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | 8/1/1/0 | 6 density partly 0.71 (unknown); 6m density NOT 0.87 (unknown) | NO | 2.39 | 240 | symmetry_failed, strokes_not_followed |  | same |
| lattice | 5000 sym | 0 | 5344 (1.07) | 1.000 | 0 | 0 | 22 | - | 0 / 0 | - | - |  | NO | 2.08 | 201 | symmetry_failed |  |  |
| mug | 5000 | 0 | 5056 (1.01) | 1.000 | 0 | 0 | 6 | - | 0 / 0 | - | - |  | - | 1.56 | 229 |  |  | same |
| mug | 5000 guided | 0 | 5140 (1.03) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | 3/1/2/0 | 1 loop NOT 0.31 (unknown); 5 flow partly 19 (unknown); 6 density NOT 0.90 (unknown) | - | 1.83 | 267 | strokes_not_followed |  | same |
| mug | 5000 guided sym | 0 | 4826 (0.97) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | 4/2/0/2 | 5 flow partly 19 (unknown); 6 density partly 0.79 (unknown) | yes | 1.43 | 156 |  |  | symmetry NO -> yes; partly/not followed 2/2 -> 2/0 |
| mug | 5000 sym | 0 | 5226 (1.05) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.83 | 137 |  |  |  |
| bracket | 5000 | 0 | 5321 (1.06) | 1.000 | 0 | 0 | 56 | - | 0 / 0 | 93% | - |  | - | 3.05 | 276 |  |  | holes 1 -> 0; open edges 10 -> 0; gone: no new_openings warning |
| bracket | 5000 guided | 0 | 4974 (0.99) | 1.000 | 0 | 0 | 72 | - | 0 / 0 | 92% | 6/0/0/0 |  | - | 3.5 | 275 |  |  | holes 1 -> 0; open edges 12 -> 0; gone: no new_openings warning |
| bracket | 5000 guided sym | 0 | 4932 (0.99) | 0.999 | 0 | 0 | 92 | - | 0 / 0 | 88% | 7/0/0/4 |  | yes | 1.77 | 200 |  |  | holes 2 -> 0; open edges 16 -> 0; partly/not followed 0/1 -> 0/0; gone: no new_openings warning |
| bracket | 5000 sym | 0 | 6610 (1.32) | 1.000 | 0 | 0 | 56 | - | 0 / 0 | 95% | - |  | yes | 2.85 | 223 | count_off_target | count 1.32 |  |
| bracket_raw | 5000 | 0 | 5095 (1.02) | 1.000 | 0 | 0 | 20 | - | 0 / 0 | 96% | - |  | - | 2.65 | 278 |  |  | holes 5 -> 0; open edges 31 -> 0; non-quads 37 -> 20; gone: no new_openings warning |
| bracket_raw | 5000 guided | 0 | 5132 (1.03) | 1.000 | 0 | 0 | 46 | - | 0 / 0 | 97% | 5/1/0/0 | 2 loop partly 0.82 (unknown) | - | 3.04 | 289 |  |  | holes 3 -> 0; open edges 23 -> 0; partly/not followed 0/0 -> 1/0; gone: no new_openings warning |
| bracket_raw | 5000 guided sym | 0 | 5086 (1.02) | 1.000 | 0 | 0 | 42 | - | 0 / 0 | 98% | 6/0/1/4 | 1 loop NOT 0.53 (unknown) | yes | 1.33 | 156 | strokes_not_followed |  | holes 2 -> 0; open edges 31 -> 0; symmetry NO -> yes; partly/not followed 2/0 -> 0/1; 3.92 s -> 1.33 s; gone: no new_openings warning |
| bracket_raw | 5000 sym | 0 | 4796 (0.96) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | 97% | - |  | yes | 1.42 | 142 |  |  |  |
| stairs | 5000 | 0 | 4953 (0.99) | 0.998 | 0 | 0 | 271 | - | ? / 47 | - | - |  | - | 11.03 | 292 | new_openings |  | open edges 96 -> 47 |
| stairs | 5000 guided | 0 | 5085 (1.02) | 0.998 | 0 | 0 | 298 | - | ? / 20 | - | 3/1/2/0 | 2 loop partly 0.76 (unknown); 3 loop NOT 0.11 (unknown); 5 flow NOT 21 (unknown) | - | 17.32 | 320 | new_openings, strokes_not_followed |  | open edges 59 -> 20; partly/not followed 0/2 -> 1/2 |
| monkey_voxel | 5000 | 0 | 5098 (1.02) | 1.000 | 0 | 0 | 2 | - | ? / 0 | - | - |  | - | 1.25 | 185 |  |  | same |
| monkey_voxel | 5000 guided | 0 | 5086 (1.02) | 0.999 | 0 | 0 | 8 | - | ? / 0 | - | 4/1/0/0 | 5 density partly 0.72 (unknown) | - | 1.64 | 213 |  |  | same |
| monkey_voxel | 5000 guided sym | 0 | 5086 (1.02) | 0.999 | 0 | 0 | 8 | - | ? / 0 | - | 4/1/0/0 | 5 density partly 0.72 (unknown) | NO | 2.31 | 208 | symmetry_failed |  | same |
| monkey_voxel | 5000 sym | 0 | 5078 (1.02) | 1.000 | 0 | 0 | 6 | - | ? / 0 | - | - |  | yes | 0.74 | 121 |  |  |  |
| scan | 5000 | 0 | 5314 (1.06) | 0.999 | 0 | 0 | 4 | 1/1 + 4/4 | 0 / 92 | - | - |  | - | 0.9 | 166 | islands_skipped | 6 of 7 parts missing | open edges 99 -> 92 |
| scan | 5000 guided | 0 | 4952 (0.99) | 0.999 | 0 | 0 | 21 | 1/1 + 4/4 | 0 / 73 | - | 11/0/0/0 |  | - | 1.83 | 200 | islands_skipped | 6 of 7 parts missing | open edges 74 -> 73 |
| scan | 5000 guided sym | 0 | 5115 (1.02) | 0.999 | 0 | 0 | 32 | 1/1 + 3/4 | 0 / 76 | - | 12/0/1/0 | 5 loop NOT 0.31 (unknown) | NO | 2.85 | 221 | islands_skipped, symmetry_failed, strokes_not_followed | 5 of 7 parts missing | open edges 78 -> 76 |
| scan | 5000 sym | 0 | 4746 (0.95) | 0.999 | 0 | 0 | 10 | 1/1 + 2/4 | 2 / 90 | - | - |  | yes | 1.69 | 168 | islands_skipped | 6 of 7 parts missing |  |
| scan | 5000 close | 0 | 5341 (1.07) | 0.998 | 0 | 0 | 8 | 0/1 + 0/4 | 0 / 0 | - | - |  | - | 0.96 | 163 | islands_skipped | 6 of 7 parts missing; 2.3% of the result is off the input |  |
| broken | 5000 | 0 | 5023 (1.00) | 1.000 | 0 | 0 | 24 | - | ? / 172 | - | - |  | - | 1.7 | 186 | nonmanifold_input, islands_skipped |  | open edges 177 -> 172 |
| broken | 5000 guided | 0 | 5004 (1.00) | 0.998 | 0 | 0 | 33 | - | ? / 191 | - | 11/0/0/0 |  | - | 1.99 | 180 | nonmanifold_input, islands_skipped |  | open edges 193 -> 191 |
| broken | 5000 guided sym | 0 | 5003 (1.00) | 0.999 | 0 | 0 | 32 | - | ? / 220 | - | 13/0/0/0 |  | NO | 1.97 | 186 | nonmanifold_input, islands_skipped, symmetry_failed |  | open edges 290 -> 220; parts 6 -> 5; non-quads 56 -> 32; symmetry yes -> NO; 0.55 s -> 1.97 s |
| broken | 5000 sym | 0 | 5023 (1.00) | 1.000 | 0 | 0 | 24 | - | ? / 172 | - | - |  | NO | 2.41 | 187 | nonmanifold_input, islands_skipped, symmetry_failed |  |  |

### hard: 1000 quads, each mesh's own settings

`engine/build/X2/retopro-engine-hard`, sha256 `489670387e79d032`, 2026-12-23 22:09, load 7 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| head | 1000 | 0 | 977 (0.98) | 0.998 | 0 | 0 | 7 | - | 1 / 11 | - | - |  | - | 0.76 | 164 | new_openings |  |  |
| head | 1000 guided | 0 | 1063 (1.06) | 0.988 | 1 (0.9%) | 0 | 22 | - | 0 / 0 | - | 9/2/0/0 | 6 flow partly 15 (conflict); 11 density partly 0.89 (unknown) | - | 1.13 | 183 |  |  |  |
| head | 1000 guided sym | 0 | 984 (0.98) | 1.000 | 0 | 0 | 20 | - | 0 / 0 | - | 9/1/0/3 | 9 flow partly 20 (unknown) | yes | 0.9 | 130 |  |  |  |
| head | 1000 sym | 0 | 920 (0.92) | 0.997 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | yes | 0.75 | 134 |  |  |  |
| sculpt_1m | 1000 | 0 | 1007 (1.01) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 1.84 | 459 |  |  |  |
| sculpt_1m | 1000 guided | 0 | 933 (0.93) | 0.998 | 0 | 0 | 22 | - | 0 / 0 | - | 7/4/0/0 | 5 loop partly 0.74 (unknown); 7 flow partly 15 (unknown); 9 flow partly 16 (unknown); 10 density partly 0.68 (unknown) | - | 2.7 | 506 |  |  |  |
| sculpt_1m | 1000 guided sym | 0 | 918 (0.92) | 0.984 | 2 (0.8%) | 0 | 20 | - | 0 / 0 | - | 12/1/0/0 | 7m flow partly 18 (unknown) | NO | 3.89 | 539 | symmetry_failed |  |  |
| sculpt_1m | 1000 sym | 0 | 966 (0.97) | 0.984 | 2 (0.9%) | 0 | 8 | - | 0 / 0 | - | - |  | yes | 1.91 | 403 |  |  |  |
| head_far | 1000 | 0 | 1029 (1.03) | 0.996 | 1 (0.3%) | 0 | 10 | - | 0 / 0 | - | - |  | - | 0.56 | 73 |  |  |  |
| head_far | 1000 guided | 0 | 1051 (1.05) | 0.976 | 3 (1.9%) | 0 | 20 | - | 0 / 0 | - | 10/1/0/0 | 5 loop partly 0.70 (unknown) | - | 0.76 | 96 | low_coverage |  |  |
| head_far | 1000 guided sym | 0 | 928 (0.93) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | - | 7/3/0/3 | 4 loop partly 0.83 (too_few_quads); 7 flow partly 17 (unknown); 9 flow partly 16 (unknown) | yes | 0.39 | 70 |  |  |  |
| head_far | 1000 sym | 0 | 1028 (1.03) | 0.979 | 4 (0.6%) | 0 | 16 | - | 0 / 0 | - | - |  | yes | 0.24 | 60 |  |  |  |
| head_huge | 1000 | 0 | 935 (0.94) | 0.998 | 1 (0.2%) | 0 | 12 | - | 0 / 0 | - | - |  | - | 0.44 | 70 |  |  |  |
| head_huge | 1000 guided | 0 | 1051 (1.05) | 0.982 | 3 (0.9%) | 0 | 26 | - | 0 / 0 | - | 11/0/0/0 |  | - | 1.05 | 100 |  |  |  |
| head_huge | 1000 guided sym | 0 | 956 (0.96) | 0.987 | 2 (0.7%) | 0 | 12 | - | 0 / 0 | - | 7/2/1/3 | 4 loop partly 0.83 (too_few_quads); 5 loop NOT 0.00 (too_few_quads); 6 flow partly 16 (conflict) | yes | 0.51 | 74 | strokes_not_followed |  |  |
| head_huge | 1000 sym | 0 | 980 (0.98) | 0.954 | 3 (1.9%) | 0 | 10 | - | 0 / 0 | - | - |  | yes | 0.25 | 64 | low_coverage |  |  |
| head_tiny | 1000 | 0 | 938 (0.94) | 0.991 | 2 (0.6%) | 0 | 12 | - | 0 / 0 | - | - |  | - | 0.49 | 75 |  |  |  |
| head_tiny | 1000 guided | 0 | 1060 (1.06) | 0.988 | 3 (0.4%) | 0 | 14 | - | 0 / 0 | - | 11/0/0/0 |  | - | 0.71 | 92 |  |  |  |
| head_tiny | 1000 guided sym | 0 | 972 (0.97) | 0.989 | 4 (0.3%) | 0 | 18 | - | 0 / 0 | - | 12/1/0/0 | 9 flow partly 20 (unknown) | NO | 1.12 | 102 | symmetry_failed |  |  |
| head_tiny | 1000 sym | 0 | 1240 (1.24) | 0.995 | 2 (0.2%) | 0 | 6 | - | 0 / 0 | - | - |  | yes | 0.51 | 69 | count_off_target | count 1.24 |  |
| figure | 1000 | 0 | 957 (0.96) | 0.995 | 1 (0.3%) | 0 | 6 | - | 0 / 0 | - | - |  | - | 1.4 | 231 |  |  |  |
| figure | 1000 guided | 0 | 943 (0.94) | 0.980 | 2 (0.9%) | 0 | 24 | - | 0 / 0 | - | 9/2/4/0 | 3 loop NOT 0.00 (too_few_quads); 4 loop partly 0.69 (too_few_quads); 7 loop NOT 0.50 (too_few_quads); 8 loop NOT 0.59 (too_few_quads); 12 flow partly 18 (conflict); 14 density NOT 1.20 (unknown) | - | 1.45 | 238 | strokes_not_followed |  |  |
| figure | 1000 guided sym | 0 | 966 (0.97) | 0.952 | 4 (1.7%) | 0 | 28 | - | 0 / 0 | - | 4/4/8/11 | 1 loop partly 0.84 (too_few_quads); 3 loop NOT 0.00 (too_few_quads); 4 loop NOT 0.05 (too_few_quads); 5 loop NOT 0.06 (too_few_quads); 6 loop partly 0.65 (too_few_quads); 7 loop NOT 0.33 (too_few_quads); 8 loop NOT 0.18 (conflict); 9 loop NOT 0.50 (too_few_quads); 12 flow partly 17 (conflict); 13 flow partly 18 (unknown); 14 density NOT - (unknown); 12m flow NOT 22 (conflict) | yes | 1.26 | 187 | low_coverage, strokes_not_followed |  |  |
| figure | 1000 sym | 0 | 1132 (1.13) | 0.995 | 2 (0.3%) | 0 | 6 | - | 0 / 0 | - | - |  | NO | 1.47 | 240 | symmetry_failed |  |  |
| cape | 1000 | 0 | 996 (1.00) | 0.994 | 1 (0.4%) | 0 | 22 | - | 0 / 0 | - | - |  | - | 0.85 | 140 |  |  |  |
| cape | 1000 guided | 0 | 1044 (1.04) | 1.000 | 0 | 0 | 38 | - | 0 / 0 | - | 4/1/1/0 | 3 flow partly 20 (conflict); 5 loop NOT 0.29 (unknown) | - | 0.71 | 139 | strokes_not_followed |  |  |
| cape | 1000 guided sym | 0 | 1026 (1.03) | 1.000 | 0 | 0 | 21 | - | 1 / 17 | - | 6/1/3/0 | 3 flow NOT 25 (conflict); 5 loop NOT 0.49 (unknown); 3m flow NOT 20 (conflict); 3m flow partly 19 (too_few_quads) | NO | 0.93 | 155 | symmetry_failed, new_openings, strokes_not_followed |  |  |
| cape | 1000 sym | 0 | 978 (0.98) | 0.998 | 0 | 0 | 6 | - | 0 / 0 | - | - |  | yes | 0.56 | 115 |  |  |  |
| fins | 1000 | 0 | 977 (0.98) | 0.984 | 2 (1.2%) | 0 | 44 | - | 0 / 0 | - | - |  | - | 2.13 | 364 | low_coverage |  |  |
| fins | 1000 guided | 0 | 1039 (1.04) | 0.996 | 0 | 0 | 56 | - | 0 / 0 | - | 1/4/2/0 | 1 loop NOT 0.00 (too_few_quads); 2 loop NOT 0.49 (too_few_quads); 3 flow partly 16 (unknown); 4 flow partly 16 (conflict); 5 loop partly 0.61 (conflict); 7 density partly 0.80 (unknown) | - | 2.46 | 390 | strokes_not_followed |  |  |
| fins | 1000 guided sym | 0 | 597 (0.60) | 0.985 | 1 (0.9%) | 0 | 47 | - | 1 / 85 | - | 2/4/5/0 | 1 loop NOT 0.03 (too_few_quads); 2 loop NOT 0.09 (too_few_quads); 3 flow partly 17 (unknown); 4 flow partly 18 (conflict); 5 loop NOT 0.33 (conflict); 3m flow partly 17 (unknown); 4m flow NOT 22 (conflict); 5m loop NOT 0.56 (conflict); 7m density partly 0.83 (unknown) | NO | 3.45 | 369 | symmetry_failed, count_off_target, new_openings, strokes_not_followed | count 0.60 |  |
| fins | 1000 sym | 0 | 1141 (1.14) | 0.986 | 1 (1.3%) | 0 | 44 | - | 0 / 0 | - | - |  | NO | 2.92 | 392 | symmetry_failed, low_coverage |  |  |
| shirt | 1000 | 0 | 1078 (1.08) | 1.000 | 0 | 0 | 4 | 4/4 + 1/7 | 0 / 114 | - | - |  | - | 0.59 | 146 |  |  |  |
| shirt | 1000 guided | 0 | 1071 (1.07) | 1.000 | 0 | 0 | 5 | 4/4 + 3/7 | 0 / 137 | - | 6/0/1/0 | 7 density NOT 0.85 (unknown) | - | 0.64 | 151 | strokes_not_followed |  |  |
| shirt | 1000 guided sym | 0 | 1048 (1.05) | 1.000 | 0 | 0 | 5 | 4/4 + 0/7 | 0 / 111 | - | 11/0/1/0 | 7 density NOT 0.87 (unknown) | NO | 0.96 | 157 | symmetry_failed, strokes_not_followed |  |  |
| shirt | 1000 sym | 0 | 1002 (1.00) | 1.000 | 0 | 0 | 2 | 4/4 + 2/7 | 0 / 110 | - | - |  | yes | 0.45 | 114 |  |  |  |
| shirt | 1000 close | 0 | 955 (0.95) | 1.000 | 0 | 0 | 4 | 0/4 + 0/7 | 0 / 0 | - | - |  | - | 0.79 | 146 |  | 9.8% of the result is off the input |  |
| parts | 1000 | 0 | 967 (0.97) | 0.973 | 5 (0.8%) | 0 | 10 | - | 0 / 0 | - | - |  | - | 0.76 | 172 | islands_skipped | **report says 21 parts are missing or left out, but 22 are**; 21 of 24 parts missing; 1 loose crumbs |  |
| parts | 1000 guided | 0 | 986 (0.99) | 0.981 | 3 (1.2%) | 0 | 24 | - | 0 / 0 | - | 11/1/0/0 | 12 loop partly 0.62 (too_few_quads) | - | 1.43 | 207 | islands_skipped, low_coverage, islands_lost | 21 of 24 parts missing; 1 loose crumbs |  |
| parts | 1000 guided sym | 0 | 932 (0.93) | 0.974 | 4 (1.0%) | 0 | 32 | - | 0 / 0 | - | 6/4/1/3 | 6 flow partly 17 (conflict); 8 flow partly 16 (unknown); 9 flow partly 16 (unknown); 10 density partly 0.75 (unknown); 12 loop NOT 0.25 (too_few_quads) | yes | 0.97 | 159 | islands_skipped, strokes_not_followed | 21 of 24 parts missing |  |
| parts | 1000 sym | 0 | 1020 (1.02) | 0.976 | 3 (0.9%) | 0 | 4 | - | 0 / 0 | - | - |  | yes | 0.75 | 136 | islands_skipped | 21 of 24 parts missing |  |
| chain | 1000 | 0 | 2491 (2.49) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 0.46 | 133 | count_off_target | count 2.49 |  |
| chain | 1000 guided | 5 | 962 (0.96) | 0.622 | 5 (18.5%) | 0 | 24 | - | 1 / 10 | - | 1/3/1/0 | 1 loop NOT 0.00 (too_few_quads); 2 loop partly 0.75 (too_few_quads); 3 flow partly 18 (unknown); 4 flow partly 15 (unknown) | - | 0.46 | 122 | low_coverage, islands_lost, new_openings, strokes_not_followed |  |  |
| chain | 1000 guided sym | 5 | 1853 (1.85) | 0.838 | 2 (8.4%) | 0 | 2 | - | 0 / 0 | - | 6/3/0/0 | 4 flow partly 19 (unknown); 5 density partly 0.74 (unknown); 5m density partly 0.72 (unknown) | NO | 0.65 | 152 | symmetry_failed, count_off_target, low_coverage, islands_lost | count 1.85 |  |
| chain | 1000 sym | 0 | 1000 (1.00) | 0.984 | 4 (0.5%) | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.38 | 90 |  |  |  |
| lattice | 1000 | 5 | 955 (0.95) | 0.696 | 12 (8.6%) | 0 | 69 | - | 1 / 7 | - | - |  | - | 1.46 | 128 | low_coverage, new_openings |  |  |
| lattice | 1000 guided | 5 | 1240 (1.24) | 0.246 | 3 (74.4%) | 0 | 70 | - | 0 / 0 | - | 0/1/5/0 | 1 loop NOT 0.00 (too_few_quads); 2 loop NOT 0.00 (too_few_quads); 3 loop NOT 0.00 (too_few_quads); 4 flow partly 20 (unknown); 5 flow NOT 21 (unknown); 6 density NOT - (unknown) | - | 1.8 | 135 | count_off_target, low_coverage, islands_lost, strokes_not_followed | count 1.24; 25.1% of the result is off the input |  |
| lattice | 1000 guided sym | 5 | 1082 (1.08) | 0.758 | 10 (7.2%) | 0 | 64 | - | 2 / 12 | - | 2/2/6/0 | 1 loop NOT 0.00 (too_few_quads); 2 loop NOT 0.00 (too_few_quads); 3 loop NOT 0.00 (too_few_quads); 5 flow partly 17 (unknown); 6 density NOT 0.95 (unknown); 1m loop NOT 0.00 (too_few_quads); 2m loop NOT 0.00 (too_few_quads); 6m density partly 0.82 (unknown) | NO | 1.6 | 159 | symmetry_failed, low_coverage, new_openings, strokes_not_followed |  |  |
| lattice | 1000 sym | 5 | 870 (0.87) | 0.648 | 17 (5.9%) | 0 | 72 | - | 5 / 30 | - | - |  | NO | 1.31 | 148 | symmetry_failed, low_coverage, new_openings |  |  |
| mug | 1000 | 0 | 965 (0.96) | 0.996 | 1 (0.4%) | 0 | 12 | - | 0 / 0 | - | - |  | - | 0.83 | 122 |  |  |  |
| mug | 1000 guided | 0 | 1006 (1.01) | 0.999 | 0 | 0 | 16 | - | 0 / 0 | - | 1/1/4/0 | 1 loop NOT 0.47 (unknown); 2 loop NOT 0.07 (unknown); 3 loop NOT 0.00 (too_few_quads); 5 flow NOT 23 (unknown); 6 density partly 0.73 (unknown) | - | 0.94 | 145 | strokes_not_followed |  |  |
| mug | 1000 guided sym | 0 | 1082 (1.08) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | 3/1/2/1 | 3 loop NOT 0.00 (too_few_quads); 5 flow NOT 24 (conflict); 6 density partly 0.81 (unknown) | yes | 0.63 | 104 | strokes_not_followed |  |  |
| mug | 1000 sym | 0 | 776 (0.78) | 0.991 | 2 (0.5%) | 0 | 8 | - | 0 / 0 | - | - |  | yes | 0.62 | 104 | count_off_target | count 0.78 |  |
| bracket | 1000 | 0 | 914 (0.91) | 0.994 | 1 (0.6%) | 0 | 48 | - | 0 / 0 | 85% | - |  | - | 1.79 | 177 |  |  |  |
| bracket | 1000 guided | 0 | 946 (0.95) | 0.996 | 1 (0.2%) | 0 | 48 | - | 0 / 0 | 88% | 6/0/0/0 |  | - | 1.97 | 182 |  |  |  |
| bracket | 1000 guided sym | 0 | 1112 (1.11) | 0.999 | 0 | 0 | 44 | - | 0 / 0 | 82% | 4/2/0/3 | 2 loop partly 0.81 (too_few_quads); 5 loop partly 0.80 (unknown) | yes | 1.48 | 146 |  |  |  |
| bracket | 1000 sym | 0 | 1670 (1.67) | 0.999 | 0 | 0 | 26 | - | 0 / 0 | 83% | - |  | yes | 1.35 | 174 | count_off_target | count 1.67 |  |
| bracket_raw | 1000 | 0 | 1125 (1.12) | 0.991 | 1 (0.4%) | 0 | 30 | - | 0 / 0 | 71% | - |  | - | 2.39 | 104 |  |  |  |
| bracket_raw | 1000 guided | 0 | 963 (0.96) | 0.906 | 6 (4.2%) | 0 | 50 | - | 0 / 0 | 81% | 3/2/1/0 | 1 loop partly 0.73 (too_few_quads); 2 loop NOT 0.25 (too_few_quads); 3 flow partly 19 (unknown) | - | 2.95 | 152 | low_coverage, strokes_not_followed |  |  |
| bracket_raw | 1000 guided sym | 0 | 898 (0.90) | 0.976 | 5 (0.8%) | 0 | 56 | - | 0 / 0 | 79% | 6/0/0/3 |  | yes | 1.67 | 95 |  |  |  |
| bracket_raw | 1000 sym | 0 | 1756 (1.76) | 0.968 | 6 (0.6%) | 0 | 46 | - | 0 / 0 | 36% | - |  | yes | 0.87 | 54 | count_off_target, low_coverage | count 1.76 |  |
| stairs | 1000 | 0 | 1077 (1.08) | 1.000 | 0 | 0 | 21 | - | ? / 5 | - | - |  | - | 0.97 | 131 | new_openings |  |  |
| stairs | 1000 guided | 0 | 1017 (1.02) | 1.000 | 0 | 0 | 29 | - | ? / 25 | - | 6/0/0/0 |  | - | 1.12 | 137 | new_openings | 2 parts instead of 1 |  |
| monkey_voxel | 1000 | 0 | 942 (0.94) | 0.990 | 1 (1.0%) | 0 | 2 | - | ? / 0 | - | - |  | - | 0.33 | 58 | low_coverage |  |  |
| monkey_voxel | 1000 guided | 0 | 1072 (1.07) | 0.999 | 0 | 0 | 4 | - | ? / 0 | - | 5/0/0/0 |  | - | 0.31 | 67 |  |  |  |
| monkey_voxel | 1000 guided sym | 0 | 1026 (1.03) | 0.996 | 2 (0.2%) | 0 | 4 | - | ? / 0 | - | 3/1/0/1 | 1 loop partly 0.72 (too_few_quads) | yes | 0.19 | 45 |  |  |  |
| monkey_voxel | 1000 sym | 0 | 970 (0.97) | 0.984 | 2 (0.9%) | 0 | 4 | - | ? / 0 | - | - |  | yes | 0.23 | 47 |  |  |  |
| scan | 1000 | 0 | 1071 (1.07) | 0.991 | 1 (0.4%) | 0 | 15 | 1/1 + 1/4 | 0 / 37 | - | - |  | - | 0.31 | 61 | islands_skipped | 6 of 7 parts missing |  |
| scan | 1000 guided | 0 | 977 (0.98) | 0.995 | 1 (0.3%) | 0 | 20 | 1/1 + 0/4 | 0 / 20 | - | 10/1/0/0 | 9 flow partly 16 (unknown) | - | 1.12 | 85 | islands_skipped | 6 of 7 parts missing |  |
| scan | 1000 guided sym | 0 | 969 (0.97) | 0.994 | 1 (0.3%) | 0 | 21 | 1/1 + 0/4 | 0 / 19 | - | 11/2/0/0 | 7 flow partly 16 (unknown); 9 flow partly 17 (unknown) | NO | 0.94 | 80 | islands_skipped, symmetry_failed | 6 of 7 parts missing |  |
| scan | 1000 sym | 0 | 1071 (1.07) | 0.991 | 1 (0.4%) | 0 | 15 | 1/1 + 1/4 | 0 / 37 | - | - |  | NO | 0.51 | 66 | islands_skipped, symmetry_failed | 6 of 7 parts missing |  |
| scan | 1000 close | 0 | 987 (0.99) | 0.992 | 2 (0.5%) | 0 | 16 | 0/1 + 0/4 | 0 / 0 | - | - |  | - | 0.46 | 66 | islands_skipped | 6 of 7 parts missing |  |
| broken | 1000 | 0 | 989 (0.99) | 0.995 | 1 (0.5%) | 0 | 14 | - | ? / 70 | - | - |  | - | 0.51 | 71 | nonmanifold_input, islands_skipped |  |  |
| broken | 1000 guided | 0 | 1014 (1.01) | 0.993 | 2 (0.5%) | 0 | 27 | - | ? / 75 | - | 11/0/0/0 |  | - | 0.5 | 87 | nonmanifold_input, islands_skipped |  |  |
| broken | 1000 guided sym | 0 | 950 (0.95) | 0.992 | 1 (0.7%) | 0 | 24 | - | ? / 78 | - | 11/1/1/0 | 5 loop NOT 0.55 (too_few_quads); 7m flow partly 15 (unknown) | NO | 0.78 | 94 | nonmanifold_input, islands_skipped, symmetry_failed, strokes_not_followed |  |  |
| broken | 1000 sym | 0 | 989 (0.99) | 0.995 | 1 (0.5%) | 0 | 14 | - | ? / 70 | - | - |  | NO | 0.73 | 78 | nonmanifold_input, islands_skipped, symmetry_failed |  |  |

### hard: 20000 quads, each mesh's own settings

`engine/build/X2/retopro-engine-hard`, sha256 `489670387e79d032`, 2026-12-23 22:09, load 7 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| head | 20000 | 0 | 20179 (1.01) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | - |  | - | 8.99 | 748 |  |  |  |
| head | 20000 guided | 0 | 19337 (0.97) | 1.000 | 0 | 0 | 24 | - | 0 / 0 | - | 11/0/0/0 |  | - | 6.24 | 757 |  |  |  |
| head | 20000 guided sym | 0 | 19704 (0.99) | 1.000 | 0 | 0 | 38 | - | 0 / 0 | - | 14/0/0/0 |  | NO | 14.66 | 830 | symmetry_failed |  |  |
| head | 20000 sym | 0 | 20232 (1.01) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | - | - |  | yes | 4.25 | 421 |  | 2 parts instead of 1 |  |
| sculpt_1m | 20000 | 0 | 19869 (0.99) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | - |  | - | 14.59 | 857 |  |  |  |
| sculpt_1m | 20000 guided | 0 | 18949 (0.95) | 1.000 | 0 | 0 | 74 | - | 0 / 0 | - | 11/0/0/0 |  | - | 9.7 | 822 |  |  |  |
| sculpt_1m | 20000 guided sym | 0 | 19655 (0.98) | 1.000 | 0 | 0 | 98 | - | 0 / 0 | - | 13/1/0/0 | 3m loop partly 0.75 (unknown) | NO | 22.4 | 879 | symmetry_failed |  |  |
| sculpt_1m | 20000 sym | 0 | 19869 (0.99) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | - |  | NO | 16.86 | 843 | symmetry_failed |  |  |
| head_far | 20000 | 0 | 19962 (1.00) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | - | - |  | - | 5.99 | 522 |  |  |  |
| head_far | 20000 guided | 0 | 19528 (0.98) | 1.000 | 0 | 0 | 20 | - | 0 / 0 | - | 11/0/0/0 |  | - | 6.83 | 566 |  |  |  |
| head_far | 20000 guided sym | 0 | 20452 (1.02) | 1.000 | 0 | 0 | 20 | - | 0 / 0 | - | 10/0/0/4 |  | yes | 8.8 | 613 |  |  |  |
| head_far | 20000 sym | 0 | 21218 (1.06) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | yes | 2.64 | 292 |  |  |  |
| head_huge | 20000 | 0 | 19946 (1.00) | 1.000 | 0 | 0 | 6 | - | 0 / 0 | - | - |  | - | 5.71 | 499 |  |  |  |
| head_huge | 20000 guided | 0 | 19682 (0.98) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | 11/0/0/0 |  | - | 7.4 | 553 |  |  |  |
| head_huge | 20000 guided sym | 0 | 18838 (0.94) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | 10/0/0/4 |  | yes | 3.74 | 334 |  |  |  |
| head_huge | 20000 sym | 0 | 20326 (1.02) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | yes | 2.81 | 288 |  |  |  |
| head_tiny | 20000 | 0 | 19813 (0.99) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 5.82 | 508 |  |  |  |
| head_tiny | 20000 guided | 0 | 19947 (1.00) | 1.000 | 0 | 0 | 28 | - | 0 / 0 | - | 11/0/0/0 |  | - | 7.11 | 549 |  |  |  |
| head_tiny | 20000 guided sym | 0 | 18892 (0.94) | 1.000 | 0 | 0 | 34 | - | 0 / 0 | - | 10/0/0/4 |  | yes | 3.38 | 327 |  |  |  |
| head_tiny | 20000 sym | 0 | 20190 (1.01) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 2.68 | 295 |  |  |  |
| figure | 20000 | 0 | 20069 (1.00) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 5.99 | 586 |  |  |  |
| figure | 20000 guided | 0 | 18866 (0.94) | 1.000 | 0 | 0 | 30 | - | 0 / 0 | - | 13/2/0/0 | 7 loop partly 0.70 (too_few_quads); 14 density partly 0.64 (unknown) | - | 5.32 | 647 |  |  |  |
| figure | 20000 guided sym | 0 | 19934 (1.00) | 1.000 | 0 | 0 | 34 | - | 0 / 0 | - | 14/1/1/11 | 7 loop NOT 0.59 (too_few_quads); 12 flow partly 19 (conflict) | yes | 4.85 | 447 | strokes_not_followed |  |  |
| figure | 20000 sym | 0 | 19654 (0.98) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | - |  | yes | 2.71 | 359 |  |  |  |
| cape | 20000 | 0 | 20204 (1.01) | 1.000 | 0 | 0 | 46 | - | 0 / 0 | - | - |  | - | 10.12 | 917 |  |  |  |
| cape | 20000 guided | 0 | 20627 (1.03) | 1.000 | 0 | 0 | 60 | - | 0 / 0 | - | 5/0/1/0 | 6 density NOT 0.86 (unknown) | - | 13.7 | 847 | strokes_not_followed |  |  |
| cape | 20000 guided sym | 0 | 19720 (0.99) | 1.000 | 0 | 0 | 62 | - | 0 / 0 | - | 4/3/0/3 | 3 flow partly 17 (unknown); 6 density partly 0.82 (unknown); 3m flow partly 18 (conflict) | yes | 5.94 | 454 |  |  |  |
| cape | 20000 sym | 0 | 20018 (1.00) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | - |  | yes | 4.55 | 467 |  |  |  |
| fins | 20000 | 0 | 20147 (1.01) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | - | - |  | - | 11.04 | 926 |  |  |  |
| fins | 20000 guided | 0 | 20179 (1.01) | 1.000 | 0 | 0 | 38 | - | 0 / 0 | - | 6/1/0/0 | 7 density partly 0.77 (unknown) | - | 15.93 | 912 |  |  |  |
| fins | 20000 guided sym | 0 | 20508 (1.03) | 1.000 | 0 | 0 | 60 | - | 0 / 0 | - | 6/1/0/4 | 7 density partly 0.78 (unknown) | yes | 6.55 | 551 |  |  |  |
| fins | 20000 sym | 0 | 20147 (1.01) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | - | - |  | NO | 15.85 | 927 | symmetry_failed |  |  |
| shirt | 20000 | 0 | 20331 (1.02) | 1.000 | 0 | 0 | 10 | 4/4 + 7/7 | 0 / 560 | - | - |  | - | 5.93 | 698 |  |  |  |
| shirt | 20000 guided | 0 | 20290 (1.01) | 1.000 | 0 | 0 | 16 | 4/4 + 7/7 | 0 / 598 | - | 6/0/1/0 | 7 density NOT 0.74 (unknown) | - | 7.31 | 711 | strokes_not_followed |  |  |
| shirt | 20000 guided sym | 0 | 20230 (1.01) | 1.000 | 0 | 0 | 18 | 4/4 + 7/7 | 0 / 608 | - | 11/0/2/0 | 7 density NOT 0.69 (unknown); 7m density NOT 0.72 (unknown) | NO | 9.89 | 685 | symmetry_failed, strokes_not_followed | 2 parts instead of 1 |  |
| shirt | 20000 sym | 0 | 20331 (1.02) | 1.000 | 0 | 0 | 10 | 4/4 + 7/7 | 0 / 560 | - | - |  | NO | 8.44 | 733 | symmetry_failed |  |  |
| shirt | 20000 close | 0 | 20216 (1.01) | 1.000 | 0 | 0 | 16 | 4/4 + 0/7 | 0 / 492 | - | - |  | - | 6.07 | 704 |  |  |  |
| parts | 20000 | 0 | 20060 (1.00) | 0.995 | 1 (0.2%) | 0 | 20 | - | 0 / 0 | - | - |  | - | 5.73 | 698 |  | **report says 0 parts are missing or left out, but 12 are**; 1 doubled faces; 12 loose crumbs |  |
| parts | 20000 guided | 0 | 18460 (0.92) | 0.994 | 1 (0.2%) | 0 | 36 | - | 0 / 0 | - | 12/0/0/0 |  | - | 4.77 | 613 | islands_lost | **report says 5 parts are missing or left out, but 19 are**; 5 of 24 parts missing; 14 loose crumbs |  |
| parts | 20000 guided sym | 0 | 19569 (0.98) | 0.997 | 0 | 0 | 48 | - | 0 / 0 | - | 15/1/0/0 | 12m loop partly 0.72 (too_few_quads) | NO | 12.47 | 820 | symmetry_failed | **report says 0 parts are missing or left out, but 10 are**; 3 doubled faces; 10 loose crumbs |  |
| parts | 20000 sym | 0 | 20060 (1.00) | 0.995 | 1 (0.2%) | 0 | 20 | - | 0 / 0 | - | - |  | NO | 8.89 | 793 | symmetry_failed | **report says 0 parts are missing or left out, but 12 are**; 1 doubled faces; 12 loose crumbs |  |
| chain | 20000 | 0 | 20988 (1.05) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 0.45 | 439 |  |  |  |
| chain | 20000 guided | 0 | 19103 (0.96) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | 5/0/0/0 |  | - | 0.64 | 396 |  |  |  |
| chain | 20000 guided sym | 0 | 20346 (1.02) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | 4/1/0/4 | 5m density partly 0.70 (unknown) | yes | 0.53 | 237 |  |  |  |
| chain | 20000 sym | 0 | 21392 (1.07) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | yes | 0.42 | 260 |  |  |  |
| lattice | 20000 | 0 | 19991 (1.00) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | - | 6.97 | 657 |  |  |  |
| lattice | 20000 guided | 0 | 20229 (1.01) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | 5/0/1/0 | 6 density NOT 0.85 (unknown) | - | 7.43 | 680 | strokes_not_followed |  |  |
| lattice | 20000 guided sym | 0 | 21130 (1.06) | 1.000 | 0 | 0 | 16 | - | 0 / 0 | - | 5/0/1/4 | 6 density NOT 0.90 (unknown) | yes | 7.42 | 515 | strokes_not_followed |  |  |
| lattice | 20000 sym | 0 | 19991 (1.00) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | - | - |  | NO | 9.84 | 715 | symmetry_failed |  |  |
| mug | 20000 | 0 | 20285 (1.01) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | - |  | - | 4.73 | 703 |  |  |  |
| mug | 20000 guided | 0 | 19855 (0.99) | 1.000 | 0 | 0 | 2 | - | 0 / 0 | - | 4/1/1/0 | 5 flow partly 18 (unknown); 6 density NOT 1.04 (unknown) | - | 5.59 | 716 | strokes_not_followed |  |  |
| mug | 20000 guided sym | 0 | 20970 (1.05) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | 4/1/1/2 | 5 flow partly 18 (unknown); 6 density NOT 0.92 (unknown) | yes | 3.17 | 370 | strokes_not_followed |  |  |
| mug | 20000 sym | 0 | 20190 (1.01) | 1.000 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | yes | 2.74 | 376 |  |  |  |
| bracket | 20000 | 0 | 20508 (1.03) | 1.000 | 0 | 0 | 28 | - | 1 / 12 | 98% | - |  | - | 13.39 | 1127 |  | **no new_openings warning** |  |
| bracket | 20000 guided | 0 | 21348 (1.07) | 1.000 | 0 | 0 | 55 | - | 2 / 19 | 97% | 3/2/1/0 | 1 loop NOT 0.00 (unknown); 2 loop partly 0.74 (unknown); 6 density partly 0.72 (unknown) | - | 26.63 | 1120 | strokes_not_followed | **no new_openings warning** |  |
| bracket | 20000 guided sym | 0 | 30978 (1.55) | 1.000 | 0 | 0 | 150 | - | 0 / 0 | 98% | 7/0/0/4 |  | yes | 18.9 | 781 | count_off_target | count 1.55 |  |
| bracket | 20000 sym | 0 | 20290 (1.01) | 1.000 | 0 | 0 | 46 | - | 0 / 0 | 98% | - |  | yes | 5.05 | 409 |  |  |  |
| bracket_raw | 20000 | 0 | 19593 (0.98) | 1.000 | 0 | 0 | 12 | - | 0 / 0 | 97% | - |  | - | 10.26 | 960 |  |  |  |
| bracket_raw | 20000 guided | 0 | 20133 (1.01) | 1.000 | 0 | 0 | 42 | - | 0 / 0 | 97% | 6/0/0/0 |  | - | 15.52 | 979 |  |  |  |
| bracket_raw | 20000 guided sym | 0 | 20260 (1.01) | 1.000 | 0 | 0 | 60 | - | 0 / 0 | 95% | 6/1/0/4 | 6 density partly 0.69 (unknown) | yes | 6.3 | 469 |  |  |  |
| bracket_raw | 20000 sym | 0 | 20590 (1.03) | 1.000 | 0 | 0 | 8 | - | 0 / 0 | 96% | - |  | yes | 4.13 | 449 |  |  |  |
| stairs | 20000 | 0 | 19970 (1.00) | 1.000 | 0 | 0 | 86 | - | ? / 0 | - | - |  | - | 18.44 | 815 |  |  |  |
| stairs | 20000 guided | 0 | 20293 (1.01) | 1.000 | 0 | 0 | 112 | - | ? / 0 | - | 6/0/0/0 |  | - | 18.69 | 803 |  |  |  |
| monkey_voxel | 20000 | 0 | 20178 (1.01) | 1.000 | 0 | 0 | 0 | - | ? / 0 | - | - |  | - | 3.87 | 493 |  |  |  |
| monkey_voxel | 20000 guided | 0 | 20197 (1.01) | 1.000 | 0 | 0 | 10 | - | ? / 0 | - | 4/0/1/0 | 5 density NOT 0.91 (unknown) | - | 4.95 | 453 | strokes_not_followed |  |  |
| monkey_voxel | 20000 guided sym | 0 | 20142 (1.01) | 1.000 | 0 | 0 | 6 | - | ? / 0 | - | 3/1/0/1 | 5 density partly 0.82 (unknown) | yes | 2.39 | 256 |  |  |  |
| monkey_voxel | 20000 sym | 0 | 19342 (0.97) | 1.000 | 0 | 0 | 4 | - | ? / 0 | - | - |  | yes | 1.99 | 267 |  |  |  |
| scan | 20000 | 0 | 20749 (1.04) | 0.999 | 0 | 0 | 10 | 4/4 + 1/1 | 0 / 134 | - | - |  | - | 2.92 | 441 | islands_skipped, islands_lost | 6 of 7 parts missing |  |
| scan | 20000 guided | 0 | 19973 (1.00) | 0.999 | 0 | 0 | 43 | 5/5 + 0/0 | 0 / 129 | - | 10/0/1/0 | 5 loop NOT 0.10 (unknown) | - | 6.62 | 542 | islands_skipped, islands_lost, strokes_not_followed | 6 of 7 parts missing |  |
| scan | 20000 guided sym | 0 | 19451 (0.97) | 0.999 | 0 | 0 | 24 | 4/5 + 0/0 | 0 / 118 | - | 13/1/0/0 | 3m loop partly 0.84 (unknown) | NO | 9.58 | 569 | islands_skipped, symmetry_failed, islands_lost | 6 of 7 parts missing; 1 of 5 large openings closed |  |
| scan | 20000 sym | 0 | 19526 (0.98) | 0.999 | 0 | 0 | 16 | 3/4 + 0/1 | 2 / 132 | - | - |  | yes | 1.18 | 216 | islands_skipped, islands_lost | 6 of 7 parts missing; 1 of 4 large openings closed |  |
| scan | 20000 close | 0 | 20759 (1.04) | 0.999 | 0 | 0 | 10 | 1/4 + 0/1 | 0 / 90 | - | - |  | - | 2.72 | 436 | islands_skipped, islands_lost | 6 of 7 parts missing |  |
| broken | 20000 | 0 | 20073 (1.00) | 0.999 | 0 | 0 | 13 | - | ? / 317 | - | - |  | - | 5.27 | 470 | nonmanifold_input, islands_skipped, islands_lost |  |  |
| broken | 20000 guided | 0 | 20380 (1.02) | 0.999 | 0 | 0 | 60 | - | ? / 288 | - | 10/0/1/0 | 4 loop NOT 0.33 (conflict) | - | 3.89 | 444 | nonmanifold_input, islands_skipped, islands_lost, strokes_not_followed | 10 loose crumbs |  |
| broken | 20000 guided sym | 0 | 19697 (0.98) | 0.999 | 0 | 0 | 61 | - | ? / 241 | - | 12/1/1/0 | 1 loop partly 0.81 (unknown); 4 loop NOT 0.33 (conflict) | NO | 6.78 | 537 | nonmanifold_input, islands_skipped, symmetry_failed, islands_lost, strokes_not_followed | 9 loose crumbs |  |
| broken | 20000 sym | 0 | 20073 (1.00) | 0.999 | 0 | 0 | 13 | - | ? / 317 | - | - |  | NO | 7.62 | 494 | nonmanifold_input, islands_skipped, symmetry_failed, islands_lost |  |  |

### hard: 5000 quads, HARD_SURFACE settings for every mesh

`engine/build/X2/retopro-engine-hard`, sha256 `489670387e79d032`, 2026-12-23 22:11, load 15 at the start, crash guard on

| Mesh | Run | Exit | Faces (ratio) | Coverage | Lost patches (largest) | Non-manifold | Non-quads | Openings kept | Holes / open edges | Sharp | Strokes | Strokes not followed or partly | Symmetry | s | MB | Warnings | Failures and remarks | Against the judge |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| head | 5000 | 0 | 4857 (0.97) | 0.999 | 0 | 0 | 6 | - | 0 / 0 | - | - |  | - | 1.85 | 233 |  |  |  |
| head | 5000 guided | 0 | 4942 (0.99) | 0.998 | 0 | 0 | 20 | - | 0 / 0 | - | 11/0/0/0 |  | - | 2.22 | 236 |  |  |  |
| head | 5000 guided sym | 0 | 5058 (1.01) | 0.995 | 0 | 0 | 12 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 1.22 | 177 |  |  |  |
| head | 5000 sym | 0 | 4894 (0.98) | 0.997 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | yes | 1.17 | 156 |  |  |  |
| sculpt_1m | 5000 | 0 | 5190 (1.04) | 1.000 | 0 | 0 | 25 | - | 1 / 3 | - | - |  | - | 3.7 | 480 | new_openings |  |  |
| sculpt_1m | 5000 guided | 0 | 4999 (1.00) | 0.998 | 1 (0.2%) | 0 | 50 | - | 0 / 0 | - | 11/0/0/0 |  | - | 4.66 | 525 |  |  |  |
| sculpt_1m | 5000 guided sym | 0 | 5210 (1.04) | 0.998 | 0 | 0 | 56 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 3.94 | 409 |  |  |  |
| sculpt_1m | 5000 sym | 0 | 5000 (1.00) | 0.998 | 0 | 0 | 18 | - | 0 / 0 | - | - |  | yes | 2.55 | 407 |  |  |  |
| head_tiny | 5000 | 0 | 5207 (1.04) | 0.999 | 0 | 0 | 4 | - | 0 / 0 | - | - |  | - | 1.63 | 177 |  |  |  |
| head_tiny | 5000 guided | 0 | 4970 (0.99) | 0.998 | 0 | 0 | 20 | - | 1 / 6 | - | 11/0/0/0 |  | - | 2.22 | 193 | new_openings |  |  |
| head_tiny | 5000 guided sym | 0 | 5234 (1.05) | 0.999 | 0 | 0 | 8 | - | 0 / 0 | - | 10/0/0/3 |  | yes | 0.98 | 127 |  |  |  |
| head_tiny | 5000 sym | 0 | 5292 (1.06) | 0.997 | 0 | 0 | 16 | - | 0 / 0 | - | - |  | yes | 0.81 | 107 |  |  |  |
| figure | 5000 | 0 | 5281 (1.06) | 0.992 | 1 (0.5%) | 0 | 10 | - | 0 / 0 | - | - |  | - | 1.96 | 251 |  |  |  |
| figure | 5000 guided | 0 | 4859 (0.97) | 0.995 | 1 (0.4%) | 0 | 28 | - | 0 / 0 | - | 14/0/1/0 | 7 loop NOT 0.37 (too_few_quads) | - | 3.61 | 343 | strokes_not_followed |  |  |
| figure | 5000 guided sym | 0 | 4984 (1.00) | 0.999 | 0 | 0 | 40 | - | 0 / 0 | - | 13/1/2/11 | 7 loop NOT 0.47 (too_few_quads); 12 flow NOT 21 (conflict); 12m flow partly 15 (conflict) | yes | 1.6 | 279 | strokes_not_followed |  |  |
| figure | 5000 sym | 0 | 5314 (1.06) | 0.995 | 0 | 0 | 16 | - | 0 / 0 | - | - |  | yes | 1.42 | 199 |  |  |  |
| cape | 5000 | 0 | 5244 (1.05) | 0.999 | 0 | 0 | 30 | - | 0 / 0 | - | - |  | - | 2.77 | 239 |  |  |  |
| cape | 5000 guided | 0 | 5058 (1.01) | 0.999 | 0 | 0 | 80 | - | 0 / 0 | - | 4/2/0/0 | 3 flow partly 18 (conflict); 5 loop partly 0.79 (unknown) | - | 3.79 | 240 |  |  |  |
| cape | 5000 guided sym | 0 | 3680 (0.74) | 0.998 | 0 | 0 | 4 | - | 0 / 0 | - | 4/2/1/3 | 3 flow NOT 24 (unknown); 5 loop partly 0.66 (unknown); 3m flow partly 19 (conflict) | yes | 3.52 | 235 | count_off_target, strokes_not_followed | count 0.74 |  |
| cape | 5000 sym | 0 | 4888 (0.98) | 1.000 | 0 | 0 | 124 | - | 0 / 0 | - | - |  | yes | 2.44 | 154 |  |  |  |
| fins | 5000 | 0 | 5279 (1.06) | 1.000 | 0 | 0 | 110 | - | 0 / 0 | - | - |  | - | 5.41 | 427 |  |  |  |
| fins | 5000 guided | 0 | 5232 (1.05) | 0.998 | 0 | 0 | 104 | - | 0 / 0 | - | 5/2/0/0 | 4 flow partly 15 (conflict); 7 density partly 0.81 (unknown) | - | 5.75 | 426 |  |  |  |
| fins | 5000 guided sym | 0 | 4850 (0.97) | 1.000 | 0 | 0 | 88 | - | 0 / 0 | - | 5/2/0/4 | 4 flow partly 16 (conflict); 7 density partly 0.79 (unknown) | yes | 2.42 | 346 |  |  |  |
| fins | 5000 sym | 0 | 5086 (1.02) | 1.000 | 0 | 0 | 96 | - | 0 / 0 | - | - |  | yes | 2.37 | 329 |  |  |  |
| shirt | 5000 | 0 | 5124 (1.02) | 1.000 | 0 | 0 | 1 | 4/4 + 2/7 | 0 / 243 | - | - |  | - | 1.4 | 203 |  |  |  |
| shirt | 5000 guided | 0 | 4942 (0.99) | 1.000 | 0 | 0 | 14 | 4/4 + 4/7 | 0 / 252 | - | 7/0/0/0 |  | - | 1.56 | 208 |  |  |  |
| shirt | 5000 guided sym | 0 | 5464 (1.09) | 1.000 | 0 | 0 | 16 | 4/4 + 2/7 | 0 / 234 | - | 7/1/0/5 | 6 flow partly 18 (unknown) | yes | 1.95 | 214 |  |  |  |
| shirt | 5000 sym | 0 | 5124 (1.02) | 1.000 | 0 | 0 | 1 | 4/4 + 2/7 | 0 / 243 | - | - |  | NO | 2.37 | 216 | symmetry_failed |  |  |
| shirt | 5000 close | 0 | 5155 (1.03) | 1.000 | 0 | 0 | 4 | 1/4 + 0/7 | 0 / 86 | - | - |  | - | 1.46 | 205 |  | 5.1% of the result is off the input |  |
| parts | 5000 | 0 | 5027 (1.01) | 0.995 | 0 | 0 | 14 | - | 0 / 0 | - | - |  | - | 1.92 | 235 | islands_lost | **report says 1 parts are missing or left out, but 18 are**; 1 doubled faces; 8 of 24 parts missing; 10 loose crumbs |  |
| parts | 5000 guided | 0 | 5004 (1.00) | 0.975 | 2 (1.7%) | 0 | 30 | - | 0 / 0 | - | 11/1/0/0 | 12 loop partly 0.68 (too_few_quads) | - | 2.4 | 261 | low_coverage, islands_lost | **report says 3 parts are missing or left out, but 17 are**; 1 doubled faces; 3 of 24 parts missing; 14 loose crumbs |  |
| parts | 5000 guided sym | 0 | 4832 (0.97) | 0.953 | 5 (1.7%) | 0 | 18 | - | 0 / 0 | - | 13/0/2/0 | 12 loop NOT 0.28 (too_few_quads); 12m loop NOT 0.08 (too_few_quads) | NO | 3.5 | 281 | symmetry_failed, low_coverage, islands_lost, strokes_not_followed | **report says 3 parts are missing or left out, but 18 are**; 1 doubled faces; 3 of 24 parts missing; 15 loose crumbs |  |
| parts | 5000 sym | 0 | 5027 (1.01) | 0.995 | 0 | 0 | 14 | - | 0 / 0 | - | - |  | NO | 2.76 | 256 | symmetry_failed, islands_lost | **report says 1 parts are missing or left out, but 18 are**; 1 doubled faces; 8 of 24 parts missing; 10 loose crumbs |  |
| chain | 5000 | 0 | 5335 (1.07) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | - | 0.28 | 133 |  |  |  |
| chain | 5000 guided | 0 | 5167 (1.03) | 1.000 | 0 | 0 | 18 | - | 0 / 0 | - | 5/0/0/0 |  | - | 0.37 | 144 |  |  |  |
| chain | 5000 guided sym | 0 | 5140 (1.03) | 1.000 | 0 | 0 | 32 | - | 0 / 0 | - | 4/1/0/4 | 5m density partly 0.75 (unknown) | yes | 0.32 | 102 |  |  |  |
| chain | 5000 sym | 0 | 5364 (1.07) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | yes | 0.27 | 100 |  |  |  |
| lattice | 5000 | 0 | 5395 (1.08) | 1.000 | 0 | 0 | 26 | - | 0 / 0 | - | - |  | - | 1.19 | 183 |  |  |  |
| lattice | 5000 guided | 0 | 5391 (1.08) | 1.000 | 0 | 0 | 22 | - | 0 / 0 | - | 5/1/0/0 | 6 density partly 0.77 (unknown) | - | 1.39 | 215 |  |  |  |
| lattice | 5000 guided sym | 0 | 5126 (1.03) | 1.000 | 0 | 0 | 34 | - | 0 / 0 | - | 8/2/0/0 | 6 density partly 0.85 (unknown); 6m density partly 0.73 (unknown) | NO | 2.51 | 243 | symmetry_failed |  |  |
| lattice | 5000 sym | 0 | 4938 (0.99) | 1.000 | 0 | 0 | 44 | - | 0 / 0 | - | - |  | yes | 0.97 | 134 |  |  |  |
| mug | 5000 | 0 | 5069 (1.01) | 1.000 | 0 | 0 | 0 | - | 0 / 0 | - | - |  | - | 1.52 | 219 |  |  |  |
| mug | 5000 guided | 0 | 5159 (1.03) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | 4/1/1/0 | 5 flow partly 17 (unknown); 6 density NOT 0.91 (unknown) | - | 2.0 | 265 | strokes_not_followed |  |  |
| mug | 5000 guided sym | 0 | 4944 (0.99) | 1.000 | 0 | 0 | 14 | - | 0 / 0 | - | 4/2/0/2 | 5 flow partly 18 (unknown); 6 density partly 0.69 (unknown) | yes | 1.25 | 143 |  |  |  |
| mug | 5000 sym | 0 | 5080 (1.02) | 1.000 | 0 | 0 | 10 | - | 0 / 0 | - | - |  | yes | 0.92 | 144 |  |  |  |
| stairs | 5000 | 0 | 6628 (1.33) | 1.000 | 0 | 0 | 164 | - | ? / 50 | - | - |  | - | 37.46 | 333 | count_off_target, new_openings | count 1.33 |  |
| stairs | 5000 guided | 0 | 6250 (1.25) | 1.000 | 0 | 0 | 181 | - | ? / 53 | - | 5/1/0/0 | 2 loop partly 0.66 (unknown) | - | 49.88 | 367 | count_off_target, new_openings | count 1.25 |  |
| monkey_voxel | 5000 | 0 | 5012 (1.00) | 1.000 | 0 | 0 | 0 | - | ? / 0 | - | - |  | - | 2.07 | 203 |  |  |  |
| monkey_voxel | 5000 guided | 0 | 5062 (1.01) | 1.000 | 0 | 0 | 8 | - | ? / 0 | - | 5/0/0/0 |  | - | 1.77 | 206 |  |  |  |
| monkey_voxel | 5000 guided sym | 0 | 8446 (1.69) | 1.000 | 0 | 0 | 12 | - | ? / 0 | - | 2/1/1/1 | 1 loop NOT 0.51 (unknown); 5 density partly 0.68 (unknown) | yes | 1.69 | 138 | count_off_target, strokes_not_followed | count 1.69 |  |
| monkey_voxel | 5000 sym | 0 | 5050 (1.01) | 1.000 | 0 | 0 | 6 | - | ? / 0 | - | - |  | yes | 0.73 | 116 |  |  |  |
| scan | 5000 | 0 | 5011 (1.00) | 0.996 | 0 | 0 | 9 | 1/1 + 4/4 | 0 / 91 | - | - |  | - | 1.55 | 195 | islands_skipped | 6 of 7 parts missing |  |
| scan | 5000 guided | 0 | 5079 (1.02) | 0.998 | 0 | 0 | 24 | 1/1 + 3/4 | 0 / 84 | - | 11/0/0/0 |  | - | 2.28 | 201 | islands_skipped | 6 of 7 parts missing |  |
| scan | 5000 guided sym | 0 | 5085 (1.02) | 0.992 | 1 (0.3%) | 0 | 27 | 1/1 + 3/4 | 0 / 93 | - | 13/0/0/0 |  | NO | 3.18 | 218 | islands_skipped, symmetry_failed | 6 of 7 parts missing |  |
| scan | 5000 sym | 0 | 5011 (1.00) | 0.996 | 0 | 0 | 9 | 1/1 + 4/4 | 0 / 91 | - | - |  | NO | 2.4 | 193 | islands_skipped, symmetry_failed | 6 of 7 parts missing |  |
| scan | 5000 close | 0 | 5091 (1.02) | 0.996 | 0 | 0 | 14 | 0/1 + 0/4 | 0 / 0 | - | - |  | - | 1.64 | 187 | islands_skipped | 6 of 7 parts missing; 2.3% of the result is off the input |  |
| broken | 5000 | 0 | 5397 (1.08) | 0.998 | 0 | 0 | 21 | - | ? / 161 | - | - |  | - | 1.74 | 187 | nonmanifold_input, islands_skipped |  |  |
| broken | 5000 guided | 0 | 5191 (1.04) | 0.999 | 0 | 0 | 35 | - | ? / 197 | - | 11/0/0/0 |  | - | 2.19 | 181 | nonmanifold_input, islands_skipped |  |  |
| broken | 5000 guided sym | 0 | 4987 (1.00) | 1.000 | 0 | 0 | 51 | - | ? / 181 | - | 13/0/0/0 |  | NO | 3.07 | 206 | nonmanifold_input, islands_skipped, symmetry_failed |  |  |
| broken | 5000 sym | 0 | 5397 (1.08) | 0.998 | 0 | 0 | 21 | - | ? / 161 | - | - |  | NO | 2.36 | 179 | nonmanifold_input, islands_skipped, symmetry_failed |  |  |
