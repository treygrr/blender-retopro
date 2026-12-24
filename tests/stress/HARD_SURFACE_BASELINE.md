# Hard-surface baseline and proposed acceptance

Measured on 2026-12-23 with `tests/stress/hard_surface.py`, in Blender 5.3.1 on macOS arm64.
Engine: the scaffold build (S1), version 0.1.0, no capabilities, sha256 `bd99121e71b62945...`. It is the core before E1's changes.
Options: the HARD_SURFACE preset, `--adaptivity 0.2 --anisotropy 0 --sharp-angle 60`.

```
tools/blender-isolated.sh --python tests/stress/hard_surface.py -- --selftest
tools/blender-isolated.sh --python tests/stress/hard_surface.py -- --engine PATH --check --json out.json
```

Every metric is defined in the docstrings of `hard_surface.py`. Distances are in `e`, the median output edge.

## Result

**The scaffold engine does not keep sharp edges on any scene.** Every run on the six scenes with 90-degree-class edges misses the
proposal (36 of 36). The 12 bevel runs pass, but only because the thresholds there are guards against getting worse (see below).

Medians over the six sharp scenes:

| Input | Target | dist_median | dist_p95 | coverage | angle_mean | area_ratio | offset_p95 | poles, all six |
|---|---|---|---|---|---|---|---|---|
| fine | 500 | 0.44 | 0.85 | 0.3% | 9.9 | 0.924 | 0.103 | 100 |
| fine | 2000 | 0.40 | 0.81 | 2% | 10.3 | 0.959 | 0.033 | 181 |
| fine | 8000 | 0.32 | 0.58 | 10% | 7.6 | 0.978 | 0.000 | 175 |
| sliver | 500 | 0.83 | 1.54 | 0% | 16.5 | 0.887 | 0.396 | 521 |
| sliver | 2000 | 0.44 | 0.88 | 0.2% | 14.5 | 0.949 | 0.051 | 357 |
| sliver | 8000 | 0.31 | 0.58 | 4% | 9.5 | 0.976 | 0.001 | 319 |

- **Edges are cut off, not only misplaced.** The output has 1 to 11% less area than the part at 2000 and 8000 quads.
- **Best case:** the cube at 8000, with 34% coverage.
- **Holes** stay open in every run, but 0 of 60 rims have a clean ring, and at most 3% of the rim length lies on an edge.
- **Sliver input is worse** than even input: more poles, and all 12 runs with open or non-manifold edges.
- **The sharp angle hardly helps this engine.** On the fine scenes at 2000 and 8000 (12 runs, medians and total poles):

| Options | dist_median | dist_p95 | coverage | angle_mean | poles |
|---|---|---|---|---|---|
| HARD_SURFACE: adaptivity 0.2, 60 degrees | 0.36 | 0.69 | 5% | 8.9 | 356 |
| neutral: adaptivity 0.5, 80 degrees | 0.33 | 0.53 | 7% | 6.3 | 253 |
| adaptivity 0.2, sharp off (180) | 0.40 | 0.55 | 0.2% | 4.0 | 204 |

So **the HARD_SURFACE preset is currently slightly worse on hard surfaces than the neutral defaults.** E3 should repeat this
comparison after E1's work before confirming the preset values.

**Agreement with the study.** With the study's settings (adaptivity 0, 60 degrees, targets 1500 and 6000) the cube gives a median
of 0.42 and 0.40 to any edge; the study reported 0.41 to 0.43.

## What is achievable

Two references, measured with the same code.

1. **Clean meshes built by formula** for cube, cylinder and plate, 224 to 8214 quads: coverage 100%, dist_p95 at most 0.05,
   offset 0, angle_mean 0 to 6.9. The angle is not 0 around holes, because the grid has to turn there.
2. **Blender's QuadriFlow** with `use_preserve_sharp` and `use_preserve_boundary`, seed 0, input scaled by 10. This is the
   fallback engine that the addon already has. Range over the sharp scenes at 2000 and 8000 (22 runs):

| Metric | QuadriFlow | Scaffold engine (24 runs) | Proposed |
|---|---|---|---|
| dist_median | 0.00 to 0.07 | 0.18 to 0.57 | at most 0.08 |
| dist_p95 | 0.01 to 0.17 | 0.38 to 1.42 | at most 0.20 |
| coverage | 92 to 100% | 0 to 34% | at least 90% |
| coverage, cube and bracket | 100% | 0 to 34% | at least 95% |
| rim_coverage | 83 to 99% | 0 to 3% | at least 80% |
| angle_mean | 0.1 to 6.3 | 4.3 to 17.5 | at most 8 |
| area_ratio | 0.998 to 1.003 | 0.893 to 0.988 | 0.99 to 1.01 |
| offset_p95 | 0.000 | 0.000 to 0.163 | at most 0.02 |

**QuadriFlow holds sharp edges far better than the scaffold engine.** On these parts the fallback is
currently the better choice for edges. It has faults of its own: it damaged small holes at 500 quads, left 6 to 12 open edges in 5 of
the 45 runs listed below, and gave no result on `gear sliver` at 500 for several minutes, so it was stopped there. `gear sliver`
has no reference values.

## Proposed acceptance for the HARD_SURFACE preset

`THRESHOLDS` in `hard_surface.py` holds these, and `--check` applies them. "Sharp scenes" are all except the two bevel scenes. Both
input variants count.

| Check | Scenes | From target | Pass |
|---|---|---|---|
| dist_median | sharp | 2000 | at most 0.08 e |
| dist_p95 | sharp | 2000 | at most 0.20 e |
| coverage | sharp | 2000 | at least 0.90 |
| coverage | cube, bracket | 2000 | at least 0.95 |
| coverage | sharp | 500 | at least 0.80 |
| angle_mean | sharp | 2000 | at most 8 degrees |
| area_ratio | sharp | 2000 | 0.99 to 1.01 |
| offset_p95 on panels | all | 2000 | at most 0.02 e |
| poles on panels | all | 2000 | at most the minimum plus 2 per 100 panel faces |
| holes open | plate, gear | 2000 | all |
| rim_coverage | plate, gear | 2000 | at least 0.80 |
| closed, manifold | all | 500 | no open or non-manifold edges |
| dist_p95, chamfers | bevel | 2000 | at most 0.55 e (guard only) |
| faces / target | all | 500 | 0.85 to 1.15 (added on 2026-12-24) |

**Known misses of the face count.** `KNOWN_COUNTS` in `hard_surface.py` can list runs of the hard-surface engine that `--check`
names as `KNOWN` and lets pass as long as they do not get worse. It is empty: the three runs of 2026-12-23, `bracket fine 500`
(1.39), `gear fine 2000` (1.38) and `gear fine 8000` (1.61), have 1.10, 0.93 and 1.02 since 2026-12-24.

Reasons:

- **Limits sit just outside the worst QuadriFlow value** at 2000 and 8000, and far from every scaffold value for distance and
  coverage. A run cannot pass by luck: no scaffold run on a sharp scene is above 34% coverage.
- **0.90 coverage** is also what ARCHITECTURE 12.4 asks of a guide loop round the cube, by the same rule (0.15 e, 20 degrees).
- **At 500 quads** a gear tooth tip is 1.3 e wide and the small holes have a radius of 0.8 e. QuadriFlow reached 88% on the gear and
  lost its bore. So only coverage of 0.80 and a closed mesh are asked there.
- **Straight edges are easier than circles**, hence the stricter line for cube and bracket.
- **Poles:** QuadriFlow had at most 18 in a run; the scaffold engine up to 128.
- **`rings_clean` is reported, not required.** One break in a ring fails it. The clean plate scores 8 of 8, QuadriFlow 3 to 7 of 8.
  Aim for all rims once coverage passes.
- **`dist_max` and `gaps`** are for diagnosis: single corners reach 1.3 e in QuadriFlow too.

If E1 only moves edges onto the features, `dist_*`, `coverage` and `area_ratio` should change first. If it also freezes the field
there, `angle_mean` and the poles should fall.

## Chamfers need a decision

A flat chamfer turns one 90-degree edge into two of 45 degrees, with 35-degree edges at the corners. The preset's 60 degrees sees
none of them, so perfect sharp-edge support would still not hold a bevel. On the scaffold engine they are a median of 0.14 to 0.28 e from
the nearest chain, with 14 to 56% coverage at 2000 and 8000. QuadriFlow does no better (0.12 to 0.22 e, 21 to 58%).

Lowering the angle does not help today. At 44 degrees `bevel_wide` went from 14 to 27% coverage at 2000 and stayed at 33% at 8000,
while the cube at 2000 went from 6 to 25 poles. Once sharp edges are held, measure again with `--preset-args --sharp-angle 40`. Until then
45-degree bevels are a known limit, and the user guide should say so.

## Limits of this measurement

- `e` is one median for the whole mesh. Where quads are much smaller than that, distances look better than they are.
- The scaffold engine does not fit the quad count (31 to 265% of the target), so rows with the same target differ in
  resolution. Dividing by `e` removes most of that effect.
- All parts are synthetic, single closed solids with exact flat faces. No real CAD export was tested.
- Running the baseline twice gave identical metrics.

## Scaffold engine, all runs

```
scene         tris     target  faces  any50   d50   d95  dmax  cov%  lock%  gaps   ang  ang95  off95  offmx  tilt95  poles  min  open  rings  rim%   area  bnd   nm    sec
cube          fine        500    489   0.37  0.39  0.85  1.60     2      2    18  10.0   31.6  0.065   0.52     6.8     22    0     -      -     -  0.931    0    0   0.13
cube          fine       2000   1135   0.31  0.32  0.64  1.11     7      7    22   7.0   18.9  0.014   0.09     2.8      6    0     -      -     -  0.964    0    0   0.33
cube          fine       8000   2484   0.18  0.18  0.38  0.88    34     34    32   4.3   12.7  0.000   0.09     0.0      1    0     -      -     -  0.982    0    0   0.68
cube          sliver      500    747   0.84  0.91  1.57  2.00     0      0    12  15.9   39.7  0.506   1.19    43.0    142    0     -      -     -  0.894    5   16   0.33
cube          sliver     2000   1219   0.39  0.41  0.91  1.71     0      0    12  14.7   39.9  0.038   0.96     7.0     81    0     -      -     -  0.954    0   24   0.61
cube          sliver     8000   3947   0.21  0.22  0.46  0.93    20     20    38   8.8   31.0  0.000   0.15     1.4     33    0     -      -     -  0.984    0    0   1.89
bevel_wide    fine        500    488   0.27  0.35  0.56  0.82     6      -    48   3.2    8.2  0.047   0.14     4.1      0    0     -      -     -  0.957    0    0   0.09
bevel_wide    fine       2000   1610   0.22  0.27  0.49  0.68    14      -    57   4.1   10.9  0.002   0.09     1.1      0    0     -      -     -  0.982    0    0   0.26
bevel_wide    fine       8000   4024   0.16  0.21  0.36  0.47    33      -    56   2.7    8.6  0.000   0.02     0.0      8    8     -      -     -  0.992    0    0   0.71
bevel_wide    sliver      500    503   0.26  0.33  0.57  1.09     3      -    53   7.1   16.8  0.050   0.17     4.1      1    0     -      -     -  0.954    0    0   0.06
bevel_wide    sliver     2000   1856   0.21  0.25  0.45  0.58    14      -    62   3.9   10.8  0.011   0.15     2.2      0    3     -      -     -  0.980    0    0   0.22
bevel_wide    sliver     8000   5156   0.18  0.22  0.33  0.50    20      -    76   3.6   11.3  0.000   0.06     0.1      8    8     -      -     -  0.991    0    0   0.98
bevel_narrow  fine        500    414   0.28  0.30  0.56  1.84     7      -    36   6.5   15.2  0.010   0.12     2.1      0    0     -      -     -  0.938    0    0   0.10
bevel_narrow  fine       2000   1124   0.19  0.22  0.42  0.93    29      -    25   2.8    6.9  0.000   0.03     0.0      0    0     -      -     -  0.978    0    0   0.21
bevel_narrow  fine       8000   3056   0.15  0.18  0.29  0.74    39      -    26   2.4    7.2  0.000   0.00     0.0      0    0     -      -     -  0.991    0    0   0.80
bevel_narrow  sliver      500    429   0.33  0.35  0.75  2.00     2      -    27   9.0   22.3  0.018   0.30     3.0      2    0     -      -     -  0.927    0    0   0.07
bevel_narrow  sliver     2000   1418   0.20  0.23  0.40  1.03    19      -    39   5.2   17.0  0.000   0.06     0.5      0    0     -      -     -  0.977    0    0   0.25
bevel_narrow  sliver     8000   4100   0.13  0.14  0.27  0.56    56      -    41   3.2   11.0  0.000   0.04     0.0      0    0     -      -     -  0.991    0    0   1.17
cylinder      fine        500    652   0.39  0.42  0.71  0.78     0      0     2   9.0   28.0  0.030   0.25     3.8      6    8     -      -     -  0.959    0    0   0.16
cylinder      fine       2000   1704   0.49  0.55  0.79  0.98     0      0     2  11.9   35.5  0.000   0.73     0.6      8    8     -      -     -  0.975    0    0   0.57
cylinder      fine       8000   4533   0.40  0.44  0.67  0.76     4      4     8   9.5   31.5  0.000   0.45     0.0     12    8     -      -     -  0.987    0    0   1.38
cylinder      sliver      500    586   0.59  0.70  1.06  1.19     0      0     2  17.2   39.3  0.262   1.00    22.3      3    8     -      -     -  0.945    0    4   0.17
cylinder      sliver     2000   1762   0.44  0.46  0.66  0.76     0      0     2  14.4   39.2  0.000   0.24     4.7      6    8     -      -     -  0.977    0    0   0.55
cylinder      sliver     8000   5376   0.32  0.33  0.46  0.60     1      1     3   8.4   28.9  0.000   0.16     0.0     11    8     -      -     -  0.988    0    0   2.08
bracket       fine        500    648   0.42  0.46  0.79  1.28     0      0    18   9.7   25.7  0.113   0.54     8.9     13    0     -      -     -  0.917    0    0   0.14
bracket       fine       2000   1623   0.31  0.33  0.70  1.29     6      6    33   8.8   24.6  0.033   0.97     3.8     10    0     -      -     -  0.959    0    0   0.35
bracket       fine       8000   2918   0.21  0.22  0.45  0.98    23     23    50   6.2   19.5  0.000   0.47     0.6      4    0     -      -     -  0.977    0    0   0.77
bracket       sliver      500    640   0.65  0.79  1.50  2.00     0      0    18  15.9   39.9  0.286   1.50    27.2     95    0     -      -     -  0.870    0    8   0.25
bracket       sliver     2000   1346   0.36  0.37  0.84  1.63     1      1    20  11.6   35.7  0.040   0.70     5.6     32    0     -      -     -  0.944    0    4   0.37
bracket       sliver     8000   3794   0.25  0.26  0.55  1.29     6      6    35   8.8   30.8  0.002   0.54     2.3     48    0     -      -     -  0.974    0    0   1.66
plate         fine        500    880   0.44  0.49  1.05  2.00     0      0    20  16.6   39.9  0.176   0.88    15.1     35   32   4/4    0/8     0  0.906    0    0   0.23
plate         fine       2000   2080   0.39  0.43  0.93  1.72     1      1    29  13.0   35.0  0.083   1.19     8.1     83   32   4/4    0/8     2  0.949    0    0   0.51
plate         fine       8000   4019   0.31  0.34  0.64  0.92     6      6    48   9.0   28.0  0.006   0.62     2.6     99   32   4/4    0/8     3  0.969    0    0   1.18
plate         sliver      500   1326   0.72  0.87  2.00  2.00     0      0    20  20.6   42.6  0.607   1.34    40.9    126   32   4/4    0/8     0  0.879   95   24   0.69
plate         sliver     2000   2130   0.48  0.53  1.14  2.00     0      0    22  17.5   40.7  0.145   1.15    15.5    128   32   4/4    0/8     0  0.937    0   20   0.89
plate         sliver     8000   4324   0.31  0.33  0.64  1.20     4      4    36  12.8   37.2  0.014   0.98     3.1    123   32   4/4    0/8     1  0.969    4   20   2.32
gear          fine        500   1203   0.47  0.70  1.91  2.00     0      0   146  18.4   40.3  0.260   1.36    20.6     20    0   1/1    0/2     0  0.854    0    0   0.22
gear          fine       2000   3006   0.41  0.49  1.05  2.00     1      1   148  13.0   35.5  0.150   1.29    13.4     68    0   1/1    0/2     1  0.930    0    0   0.82
gear          fine       8000   6703   0.35  0.40  0.73  1.31     2      2   173   9.3   27.5  0.058   0.81     5.2     57    0   1/1    0/2     0  0.959    0    0   1.75
gear          sliver      500    869   0.71  1.03  2.00  2.00     1      1   150  22.7   42.9  0.512   1.60    35.1     94    0   1/1    0/2     0  0.731    0   16   0.31
gear          sliver     2000   1862   0.46  0.57  1.42  2.00     1      1   150  16.4   40.5  0.163   1.16    16.9     76    0   1/1    0/2     0  0.893    0    4   0.48
gear          sliver     8000   5370   0.34  0.38  0.79  2.00     2      2   171  11.1   33.2  0.048   1.02     6.1     83    0   1/1    0/2     0  0.952    0    0   1.63
blend         fine        500    658   0.37  0.39  0.84  1.22     0      0    14   8.3   19.9  0.093   0.37     8.3      4    0     -      -     -  0.934    0    0   0.12
blend         fine       2000   1366   0.35  0.38  0.82  1.16     3      3    18   8.0   25.3  0.033   1.01     3.5      6    0     -      -     -  0.959    0    0   0.32
blend         fine       8000   3376   0.28  0.30  0.51  0.80    14     14    37   5.7   15.6  0.000   0.08     0.5      2    0     -      -     -  0.980    0    0   0.93
blend         sliver      500    599   0.54  0.58  1.40  1.97     0      0    12  15.3   39.9  0.229   1.22    28.4     61    0     -      -     -  0.901    0   16   0.16
blend         sliver     2000   1257   0.35  0.38  0.72  1.58     0      0    12  12.1   34.5  0.062   0.37     8.1     34    0     -      -     -  0.954    0    0   0.31
blend         sliver     8000   3748   0.28  0.29  0.60  1.20     5      5    29  10.1   31.7  0.001   0.21     2.5     21    0     -      -     -  0.978    0    4   1.27
```

Column names are explained below the table that the script prints.

## QuadriFlow reference, all runs

```
scene         tris     target  faces  any50   d50   d95  dmax  cov%  lock%  gaps   ang  ang95  off95  offmx  tilt95  poles  min  open  rings  rim%   area  bnd   nm    sec
cube          fine        500    486   0.00  0.00  0.01  0.01   100    100     0   0.1    0.3  0.000   0.00     0.0      0    0     -      -     -  1.000    0    0   0.37
cube          fine       2000   1944   0.00  0.00  0.01  0.01   100    100     0   0.1    0.3  0.000   0.00     0.0      0    0     -      -     -  1.000    0    0   0.55
cube          fine       8000   7883   0.01  0.01  0.03  0.08   100    100     0   0.7    2.9  0.000   0.00     0.0      0    0     -      -     -  1.000    0    0   4.77
cube          sliver      500    486   0.00  0.00  0.01  0.02   100    100     0   0.2    0.5  0.000   0.00     0.0      0    0     -      -     -  0.999    0    0   0.71
cube          sliver     2000   2016   0.00  0.00  0.01  0.02   100    100     0   0.1    0.5  0.000   0.00     0.0      0    0     -      -     -  1.000    0    0   2.41
cube          sliver     8000   7920   0.00  0.00  0.03  0.06   100    100     0   0.2    1.0  0.000   0.00     0.0      0    0     -      -     -  1.000    0    0   8.93
bevel_wide    fine        500    493   0.16  0.19  0.46  0.85    35      -    38   3.3   13.6  0.000   0.00     0.0      0    0     -      -     -  0.980    0    0   0.43
bevel_wide    fine       2000   1979   0.13  0.15  0.45  0.67    50      -    50   3.2   12.0  0.000   0.00     0.0      0    1     -      -     -  0.993    0    0   0.52
bevel_wide    fine       8000   8010   0.11  0.12  0.45  0.60    58      -    65   3.5   14.2  0.000   0.29     0.0      3    8     -      -     -  0.997    0    0   4.54
bevel_wide    sliver      500    502   0.16  0.19  0.46  0.95    35      -    33   3.0   11.4  0.000   0.00     0.0      0    0     -      -     -  0.982    0    0   0.28
bevel_wide    sliver     2000   1869   0.17  0.22  0.52  0.99    34      -    48   3.9   13.0  0.000   0.12     0.0      0    0     -      -     -  0.990    0    0   1.18
bevel_wide    sliver     8000   8066   0.16  0.18  0.47  1.33    41      -    67   3.5   14.9  0.000   0.14     0.0      4    8     -      -     -  0.996    0    0   4.90
bevel_narrow  fine        500    498   0.17  0.19  0.49  2.00     7      -    25   0.5    2.4  0.000   0.00     0.0      0    0     -      -     -  0.978    0    0   0.41
bevel_narrow  fine       2000   1958   0.17  0.21  0.50  1.41    39      -    24   2.1    6.5  0.000   0.00     0.0      0    0     -      -     -  0.991    0    0   0.62
bevel_narrow  fine       8000   7938   0.18  0.21  0.39  0.75    21      -    41   1.2    4.2  0.000   0.00     0.0      0    0     -      -     -  0.995    0    0   6.12
bevel_narrow  sliver      500    476   0.16  0.23  0.51  2.00    38      -    17   1.9    7.3  0.000   0.02     0.0      0    0     -      -     -  0.982    0    0   0.61
bevel_narrow  sliver     2000   2031   0.18  0.20  0.48  1.12    34      -    24   2.3    7.3  0.000   0.00     0.0      0    0     -      -     -  0.990    0    0   2.85
bevel_narrow  sliver     8000   7976   0.19  0.22  0.45  0.77    21      -    50   1.4    4.9  0.000   0.00     0.0      0    0     -      -     -  0.995    0    0   7.91
cylinder      fine        500    503   0.02  0.02  0.06  0.08   100    100     0   5.7   25.3  0.000   0.00     0.0      0    8     -      -     -  0.999    0    0   0.52
cylinder      fine       2000   1945   0.03  0.03  0.13  0.29    95     95     1   6.2   24.9  0.000   0.01     0.0      3    8     -      -     -  1.001    0    0   0.59
cylinder      fine       8000   7806   0.04  0.04  0.17  0.24    92     92     3   5.2   19.7  0.000   0.01     0.0      6    8     -      -     -  0.999    0    0   5.39
cylinder      sliver      500    472   0.05  0.05  0.13  0.20    98     98     0   7.3   26.1  0.000   0.02     0.1      1    8     -      -     -  0.997    0    0   0.64
cylinder      sliver     2000   2039   0.07  0.07  0.13  0.30    97     97     2   6.3   22.8  0.000   0.02     0.0      1    8     -      -     -  0.998    0    0   2.01
cylinder      sliver     8000   8037   0.02  0.02  0.04  0.10   100    100     0   4.1   15.9  0.000   0.00     0.0      6    8     -      -     -  1.000    0    0   8.23
bracket       fine        500    502   0.01  0.01  0.03  0.05   100    100     0   1.5    4.7  0.000   0.01     0.0      0    0     -      -     -  0.999   12    0   0.60
bracket       fine       2000   1989   0.02  0.02  0.04  0.08   100    100     0   0.5    1.5  0.000   0.00     0.0      1    0     -      -     -  1.000    6    0   0.75
bracket       fine       8000   7902   0.01  0.01  0.03  0.22   100    100     0   0.7    2.8  0.000   0.00     0.0      1    0     -      -     -  1.000    0    0   4.93
bracket       sliver      500    503   0.01  0.02  0.04  0.91    98     98     0   1.5    5.1  0.000   0.00     0.0      0    0     -      -     -  0.999    0    0   0.27
bracket       sliver     2000   1934   0.01  0.01  0.03  0.10   100    100     0   0.4    1.4  0.000   0.02     0.0      0    0     -      -     -  1.000    0    0   0.97
bracket       sliver     8000   7918   0.01  0.01  0.03  0.35   100    100     0   0.3    0.9  0.000   0.02     0.0      0    0     -      -     -  1.000    0    0   4.52
plate         fine        500    501   0.01  0.01  0.10  1.06    95     95     2   5.7   26.7  0.001   0.05     1.3      2   32   3/4    7/8    85  1.003    0    0   0.48
plate         fine       2000   1965   0.01  0.01  0.16  0.90    94     94     5   4.9   28.7  0.000   0.09     0.0      3   32   4/4    3/8    84  1.003    0    0   0.52
plate         fine       8000   8111   0.01  0.01  0.08  0.18   100    100     1   3.3   17.1  0.000   0.03     0.0      9   32   4/4    7/8    99  1.000    0    0   4.74
plate         sliver      500    508   0.02  0.02  0.16  1.04    92     92     6   6.3   27.9  0.001   0.05     0.8     10   32   4/4    6/8    79  1.005    0    0   0.42
plate         sliver     2000   2030   0.01  0.01  0.08  0.63    99     99     1   5.2   26.0  0.000   0.18     0.0     18   32   4/4    6/8    98  1.001    0    0   1.67
plate         sliver     8000   8089   0.01  0.01  0.09  0.74    98     98     5   3.8   19.2  0.000   0.22     0.0     15   32   4/4    4/8    94  1.001    0    0   6.53
gear          fine        500    412   0.04  0.04  0.34  1.77    88     88    11   6.6   29.2  0.048   0.13     3.0      6    0   0/1    0/2    65  1.006    0    0   0.45
gear          fine       2000   1819   0.03  0.03  0.10  0.71    98     98     3   3.5   16.5  0.000   0.08     0.3      8    0   1/1    1/2    89  1.002    0    0   0.60
gear          fine       8000   7321   0.02  0.02  0.10  0.80    97     97     7   3.7   18.2  0.000   0.09     0.0     17    0   1/1    0/2    83  1.000    0    0   5.23
blend         fine        500    445   0.01  0.01  0.04  0.27   100    100     0   3.3   13.8  0.000   0.01     0.1      1    0     -      -     -  0.999    6    0   0.43
blend         fine       2000   1874   0.01  0.01  0.05  0.10   100    100     0   1.3    5.0  0.000   0.03     0.0      2    0     -      -     -  0.999    6    0   0.54
blend         fine       8000   7088   0.01  0.01  0.09  1.32    96     96     5   3.2   12.0  0.000   1.09     0.0      5    0     -      -     -  1.000    0    0   3.81
blend         sliver      500    418   0.01  0.01  0.06  0.11   100    100     0   2.4   11.6  0.003   0.02     0.3      2    0     -      -     -  0.998    0    0   0.31
blend         sliver     2000   1866   0.01  0.01  0.05  0.08   100    100     0   2.2   10.8  0.000   0.32     0.0      0    0     -      -     -  0.999   10    0   1.40
blend         sliver     8000   6876   0.00  0.00  0.06  1.15    98     98     3   1.9   10.4  0.000   0.04     0.0      0    0     -      -     -  0.999    0    0   4.54
```
