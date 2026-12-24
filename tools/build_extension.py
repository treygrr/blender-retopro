#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the installable zip of RetoPro for one platform.

    python3 tools/build_extension.py --platform macos --engine addon/retopro/bin/macos/retopro-engine --out dist

writes dist/retopro-<version>-<platform>.zip with the addon, the two engines, the licences and the user guide.

RetoPro has two engines, one for each Surface Type: --engine is the organic one (retopro-engine), --engine-hard the
hard-surface one (retopro-engine-hard). Without --engine-hard it is taken from the folder of --engine, where
tools/build-engine.sh puts both. A package needs both: the build fails when one is missing.

Blender validates and packs the zip, in a temporary profile, when it is found: --blender PATH, or the environment
variable BLENDER, or the usual places. Without Blender (a build server, for example) or without
tools/blender-isolated.sh this script packs the zip itself.
In both cases the finished zip is checked before it gets its final name. Needs only Python 3.9 or later.
"""
from __future__ import annotations

import argparse
import filecmp
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
WRAPPER = ROOT / "tools" / "blender-isolated.sh"
GUIDE = ROOT / "docs" / "USER_GUIDE.md"

# --platform -> name of the organic engine, and the platforms of Blender that can use the package
PLATFORMS = {
    "macos": ("retopro-engine", ("macos-arm64", "macos-x64")),
    "windows-x64": ("retopro-engine.exe", ("windows-x64",)),
    "linux-x64": ("retopro-engine", ("linux-x64",)),
}
# The two engines of a package, by the name of their guides core: how messages call them, and what their file name
# has after "retopro-engine". The addon looks for exactly these names (core/engine_client.py).
ENGINES = {"organic": ("organic engine", ""), "hard": ("hard-surface engine", "-hard")}
LICENSES = tuple(f"licenses/{name}.txt" for name in
                 ("AutoRemesher", "Eigen", "isotropicremesher", "meshoptimizer", "oneTBB"))
REQUIRED = ("blender_manifest.toml", "__init__.py", "LICENSE", "THIRD_PARTY_NOTICES.txt", "USER_GUIDE.txt", *LICENSES)
JUNK = ("__pycache__", ".*", "*.pyc", "*.zip", "*.part", "*.orig", "*.rej", "*.blend[1-9]", "*~")


class BuildError(Exception):
    """A problem that the person who builds can solve; the text says what it is."""


# -- the engine ------------------------------------------------------------------------------------------------------

def engine_platforms(path: Path) -> set[str]:
    """Blender's names of the platforms that can run this executable, from its header. Empty when it is none."""
    with open(path, "rb") as fh:
        data = fh.read(4096)
    mac = {0x01000007: "macos-x64", 0x0100000C: "macos-arm64"}
    try:
        if data[:4] == b"\xcf\xfa\xed\xfe":                                     # Mach-O, one architecture
            found = {mac.get(struct.unpack_from("<I", data, 4)[0])}
        elif data[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):            # Mach-O, universal
            step = 20 if data[3] == 0xBE else 32
            count = min(struct.unpack_from(">I", data, 4)[0], 16)
            found = {mac.get(struct.unpack_from(">I", data, 8 + step * i)[0]) for i in range(count)}
        elif data[:4] == b"\x7fELF":
            found = {"linux-x64" if struct.unpack_from("<H", data, 18)[0] == 62 else None}
        elif data[:2] == b"MZ":
            start = struct.unpack_from("<I", data, 60)[0]
            signature, machine = struct.unpack_from("<4sH", data, start)
            found = {"windows-x64" if (signature, machine) == (b"PE\0\0", 0x8664) else None}
        else:
            found = set()
    except struct.error:
        found = set()
    return {name for name in found if name}


def engine_name(platform: str, core: str) -> str:
    """File name of the engine with this core in bin/<platform>/: retopro-engine, retopro-engine-hard, with .exe."""
    stem, dot, extension = PLATFORMS[platform][0].partition(".")
    return stem + ENGINES[core][1] + dot + extension


def engine_paths(platform: str, engine: Path, hard: Optional[Path]) -> dict[str, Path]:
    """Where each engine comes from. The hard-surface one lies next to the organic one unless it was named."""
    engine = Path(engine).absolute()
    return {"organic": engine,
            "hard": Path(hard).absolute() if hard else engine.parent / engine_name(platform, "hard")}


def check_engine(engine: Path, platform: str, core: str = "organic") -> None:
    what = ENGINES[core][0]
    if not engine.is_file():
        if core == "hard":
            raise BuildError(f"There is no {what} at {engine}. A package needs both engines: build it with "
                             "tools/build-engine.sh, or name it with --engine-hard")
        raise BuildError(f"There is no engine at {engine}")
    wanted, found = set(PLATFORMS[platform][1]), engine_platforms(engine)
    if not wanted & found:
        reason = f"is for {', '.join(sorted(found))}" if found else "is not a program for any supported platform"
        raise BuildError(f"{engine} {reason}, so it cannot go into the {platform} package")
    if wanted - found:
        print(f"WARNING: the {what} does not run on {', '.join(sorted(wanted - found))}, although the package can be "
              "installed there. Use a universal engine for a release.", file=sys.stderr)


# -- staging ---------------------------------------------------------------------------------------------------------

def manifest_value(text: str, key: str) -> str:
    """A top-level string of the manifest. Python has a TOML reader only since 3.11; Blender checks the file properly."""
    top = re.split(r"^\s*\[\w", text, maxsplit=1, flags=re.MULTILINE)[0]
    found = re.findall(rf'^{key}\s*=\s*"([^"\n]+)"', top, flags=re.MULTILINE)
    if len(found) != 1:
        raise BuildError(f"blender_manifest.toml needs exactly one line {key} = \"...\"")
    return found[0]


def set_platforms(text: str, platforms: tuple[str, ...]) -> str:
    """The manifest with another `platforms` list."""
    line = "platforms = [" + ", ".join(f'"{name}"' for name in platforms) + "]"
    text, count = re.subn(r"^platforms\s*=\s*\[[^\]]*\]", line, text, flags=re.MULTILINE)
    if count != 1:
        raise BuildError("blender_manifest.toml needs exactly one list platforms = [...]")
    return text


def stage(addon: Path, engines: dict[str, Path], platform: str, folder: Path) -> str:
    """Fill `folder` with the content of the package. `engines` is core -> file. Returns the version."""
    if not (addon / "blender_manifest.toml").is_file():
        raise BuildError(f"There is no addon in {addon}")
    junk = shutil.ignore_patterns(*JUNK)

    def ignore(directory: str, names: list[str]) -> set[str]:
        skipped = set(junk(directory, names))
        if Path(directory) == addon:
            skipped |= {"bin", "tests", "USER_GUIDE.txt"} & set(names)
        return skipped
    shutil.copytree(addon, folder, ignore=ignore)

    manifest = folder / "blender_manifest.toml"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(set_platforms(text, PLATFORMS[platform][1]), encoding="utf-8")
    if GUIDE.is_file():
        shutil.copyfile(GUIDE, folder / "USER_GUIDE.txt")
    missing = [name for name in REQUIRED if not (folder / name).is_file() or not (folder / name).stat().st_size]
    if missing:
        missing = [f"{name} (from {GUIDE})" if name == "USER_GUIDE.txt" else name for name in missing]
        raise BuildError(f"Missing or empty, but the package must have it: {', '.join(missing)}")

    (folder / "bin" / platform).mkdir(parents=True)
    for core, engine in engines.items():
        target = folder / "bin" / platform / engine_name(platform, core)
        shutil.copyfile(engine, target)
        target.chmod(0o755)             # the installer drops this bit again; the addon restores it
    return manifest_value(text, "version")


# -- packing ---------------------------------------------------------------------------------------------------------

def find_blender(wanted: Optional[str]) -> Optional[Path]:
    """The Blender to use, or None when there is none. One that was asked for must exist."""
    if os.name == "posix" and not WRAPPER.is_file():        # without it Blender would use somebody's own settings
        if wanted:
            raise BuildError(f"--blender needs {WRAPPER}, which does not exist")
        return None
    wanted = wanted or os.environ.get("BLENDER")
    if wanted:
        found = shutil.which(wanted)
        if not found:
            raise BuildError(f"There is no Blender at {wanted}")
        return Path(found).absolute()
    usual = "/Applications/Blender.app/Contents/MacOS/Blender"
    found = usual if os.path.isfile(usual) else shutil.which("blender")
    return Path(found).absolute() if found else None


def run_blender(blender: Path, profile: Path, *args: str) -> None:
    """Run `blender --command extension ...` without touching anybody's Blender settings."""
    env = {**os.environ, "BLENDER": str(blender), "RETOPRO_BLENDER_PROFILE": str(profile)}
    if os.name == "posix":
        command = ["/bin/sh", str(WRAPPER)]
    else:                               # the wrapper is a shell script, so do the same here
        command = [str(blender), "-b", "--factory-startup"]
        for name in ("resources", "config", "scripts", "extensions"):
            (profile / name).mkdir(parents=True, exist_ok=True)
            env[f"BLENDER_USER_{name.upper()}"] = str(profile / name)
    done = subprocess.run([*command, "--command", "extension", *args], env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    if done.returncode != 0:
        raise BuildError(f"Blender's 'extension {args[0]}' failed:\n{done.stdout.strip()}")


def pack(folder: Path, path: Path) -> None:
    """Write the zip without Blender, in the same layout: the files at the top level, no folder entries."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                archive.write(file, file.relative_to(folder).as_posix())


def check_zip(path: Path, platform: str) -> None:
    """Raise when the finished zip lacks something, or holds something that does not belong there."""
    with zipfile.ZipFile(path) as archive:
        damaged, names = archive.testzip(), [name for name in archive.namelist() if not name.endswith("/")]
        manifest = archive.read("blender_manifest.toml").decode("utf-8") if "blender_manifest.toml" in names else ""
    problems = [f"{damaged} is damaged"] if damaged else []
    problems += [f"{name} is missing" for name in REQUIRED if name not in names]
    engines = sorted(f"bin/{platform}/{engine_name(platform, core)}" for core in ENGINES)
    if sorted(name for name in names if name.startswith("bin/")) != engines:
        problems.append(f"bin/ must hold {' and '.join(engines)} and nothing else")
    for name in names:
        parts = name.split("/")
        if any(p == "__pycache__" or p.startswith(".") for p in parts) or parts[0] == "tests" or name.endswith(".pyc"):
            problems.append(f"{name} does not belong into the package")
    if manifest and set_platforms(manifest, PLATFORMS[platform][1]) != manifest:
        problems.append("the manifest lists other platforms")
    if problems:
        raise BuildError("The finished zip is wrong: " + "; ".join(problems))


def build(platform: str, engine: Path, out: Path, addon: Path, blender: Optional[Path],
          engine_hard: Optional[Path] = None) -> Path:
    """Build the package and return its path. `blender` None packs without Blender. `engine` is the organic engine;
    `engine_hard` None takes the hard-surface engine from the same folder."""
    out, addon = (Path(p).absolute() for p in (out, addon))
    engines = engine_paths(platform, engine, engine_hard)
    for core, path in engines.items():
        check_engine(path, platform, core)
    if filecmp.cmp(engines["organic"], engines["hard"], shallow=False):
        raise BuildError(f"{engines['hard']} is the same program as {engines['organic']}. A package needs the two "
                         "different engines: retopro-engine and retopro-engine-hard")
    with tempfile.TemporaryDirectory(prefix="retopro-build-") as temporary:
        folder, packed, profile = (Path(temporary) / name for name in ("retopro", "package.zip", "profile"))
        version = stage(addon, engines, platform, folder)
        if blender is None:
            print("WARNING: Blender has not validated this package, because it or its wrapper was not found.",
                  file=sys.stderr)
            pack(folder, packed)
        else:
            run_blender(blender, profile, "validate", str(folder))
            run_blender(blender, profile, "build", "--source-dir", str(folder), "--output-filepath", str(packed))
            if not packed.is_file():
                raise BuildError("Blender reported success but wrote no zip")
        check_zip(packed, platform)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"retopro-{version}-{platform}.zip"
        part = out / f".{path.name}.part"
        try:
            shutil.copyfile(packed, part)
            os.replace(part, path)
        finally:
            if part.exists():
                part.unlink()
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--platform", required=True, choices=tuple(PLATFORMS), help="system that the package is for")
    parser.add_argument("--engine", required=True, type=Path, metavar="PATH",
                        help="the organic engine built for that system (retopro-engine)")
    parser.add_argument("--engine-hard", type=Path, metavar="PATH",
                        help="the hard-surface engine built for that system (default: retopro-engine-hard in the "
                             "folder of --engine)")
    parser.add_argument("--out", required=True, type=Path, metavar="DIR", help="folder for the zip; created if missing")
    parser.add_argument("--addon", type=Path, metavar="DIR", default=ROOT / "addon" / "retopro",
                        help="addon folder (default: addon/retopro)")
    parser.add_argument("--blender", metavar="PATH", help="Blender 5.3 or later, to validate and pack")
    args = parser.parse_args()
    try:
        path = build(args.platform, args.engine, args.out, args.addon, find_blender(args.blender), args.engine_hard)
    except (BuildError, OSError, shutil.Error, UnicodeDecodeError, zipfile.BadZipFile) as ex:
        print(f"build_extension.py: {ex}", file=sys.stderr)
        return 1
    print(f"Built {path} ({path.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
