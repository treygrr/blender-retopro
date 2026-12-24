# RetoPro

A Blender extension for guided quad retopology. Pick a high-res mesh, draw a few strokes where edges should run,
and get a quad mesh, a UV map and baked maps.

- **Guides on the surface.** Flow strokes steer the direction of edges, Loop strokes ask for an edge loop, Density
  strokes ask for smaller quads, Seam strokes cut the UV map.
- **Two engines, one switch.** Surface Type chooses between the Organic engine, for faces, bodies and sculpts, and
  the Hard Surface engine, which keeps sharp edges. The presets set it, and RetoPro never takes the other engine on
  its own.
- **Six steps, one panel.** Source, Guides, Generate, UVs, Bake, Done.
- **Bakes** normal, height, ambient occlusion and colour maps from the high-res mesh.
- **Your mesh is never modified.** Results are new objects. Each engine is a separate program: if it crashes,
  Blender does not.
- **Works offline** and collects nothing.

Needs Blender 5.3 or later. Version 0.1 is a first version: read the limits below.

## Limits

- RetoPro is a guided remesher, **not an anatomy generator**. It does not find eyes or mouths by itself. Loops
  appear only where you draw them, and one ring does not give you a set of nested loops.
- **Loops are not guaranteed.** They become unreliable when the ring has a radius of less than 3 to 4 quads. RetoPro
  warns before the run and reports strokes that it could not follow.
- Density strokes work for finer quads. **Coarser is experimental.**
- **Small separate parts vanish.** Teeth, buttons, rivets and other loose pieces of only a few quads across are lost
  from the result with both engines; RetoPro names them in a warning. Retopologise them as separate objects.
- **Each engine has a weak side.** Organic rounds off sharp edges and can tear thin parts with a sharp rim. Hard
  Surface needs enough quads on parts with many teeth, such as a gear: with too few it loses edges and can leave holes. Symmetry X is often
  dropped on scans and rough sculpts.
- Guides have been tested on synthetic shapes, not yet on a range of real sculpts.
- Developed and tested only on macOS with Apple Silicon. **The Windows and Linux packages are untested**:
  they are compiled automatically, and nobody has tried them yet.
- **The engines are not signed or notarised.** macOS or Windows may refuse to start them at first, each on its own.
  The user guide explains how to allow them (section "Engine blocked"). Without an engine you can still use Blender's
  own QuadriFlow, which ignores the guides.

## Install

1. Get the zip for your system: `retopro-<version>-macos.zip`, `-windows-x64.zip` or `-linux-x64.zip`. Do not unpack it.
2. In Blender: Edit > Preferences > Get Extensions, open the menu at the top right, choose "Install from Disk..." and
   pick the zip.
3. In the 3D Viewport, press N and open the RetoPro tab.

The [user guide](docs/USER_GUIDE.md) explains every step. It is also inside the package: Edit > Preferences > Add-ons >
RetoPro.

## Build it yourself

On macOS with the Xcode command line tools:

```sh
tools/build-engine.sh build --install        # builds both engines for this Mac and puts them into addon/retopro/bin/macos
python3 tools/build_extension.py --platform macos --engine addon/retopro/bin/macos/retopro-engine --out dist
```

The first command fetches cmake and ninja into `engine/build/venv` when they are not installed. It builds
`retopro-engine` (Surface Type Organic) and `retopro-engine-hard` (Hard Surface). The second one writes
`dist/retopro-<version>-macos.zip` with both: it takes `retopro-engine-hard` from the folder of `--engine`, or from
`--engine-hard PATH`, and fails when one of the two is missing. These engines run only on the kind of Mac that built
them; use `--universal` with the first command for engines that run on both. `docs/BUILDING.md` covers Windows, Linux
and releases.

To work on the addon without building a zip, use a separate Blender profile:

```sh
python3 tools/dev_install.py --profile /some/folder --enable
```

It also says which of the two engines are in `addon/retopro/bin/` and how to build one that is missing. On Windows,
`--enable` starts Blender itself (from the `BLENDER` variable or from `PATH`) instead of the shell script
`tools/blender-isolated.sh`; this path has not been run on Windows yet.

Tests run in a headless Blender with a temporary profile, so your own settings are safe:

```sh
tools/run-tests.sh unit          # or addon, engine, e2e, all, addon/test_uv
```

Blender is expected in `/Applications`; set the environment variable `BLENDER` for another place.

| Folder | Content |
|---|---|
| `addon/retopro/` | the extension (Python) |
| `engine/` | the engines (C++): two forks of the AutoRemesher core with guides, the organic one in `engine/` and the hard-surface one in `engine/hard/`, and one command-line program around each |
| `tests/` | tests for both |
| `tools/` | build, test and development scripts |
| `docs/` | user guide, plan, architecture, the contract between addon and engine, research |
| `prototypes/` | code of the feasibility study, for reference only |

## Licence

RetoPro is licensed under the GNU General Public License, version 3 or later: see [LICENSE](LICENSE). The files of the
engine carry the MIT licence, see [engine/LICENSE](engine/LICENSE), so that they can be used on their own.

Each of the two engines is a modified version of the core of [AutoRemesher](https://github.com/huxingyi/autoremesher)
by Jeremy Hu (MIT); [engine/UPSTREAM.md](engine/UPSTREAM.md) and [engine/hard/UPSTREAM.md](engine/hard/UPSTREAM.md) list
the changes. Both also contain meshoptimizer (MIT), Eigen (MPL-2.0) and oneTBB (Apache-2.0). Their notices are in
[THIRD_PARTY_NOTICES.txt](addon/retopro/THIRD_PARTY_NOTICES.txt). Eigen's source code is in `engine/third_party/eigen`,
and at https://gitlab.com/libeigen/eigen (version 5.0.1).

RetoPro is not affiliated with AutoRemesher or with the Blender Foundation.
