#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run RetoPro from this repository in a separate Blender profile, without building a zip.

    python3 tools/dev_install.py --profile DIR [--enable]

makes DIR a Blender profile whose "User Default" extension repository contains a symbolic link to addon/retopro.
An edit is picked up after restarting Blender. --enable also switches the addon on in that profile, through
tools/blender-isolated.sh.

    python3 tools/dev_install.py

changes nothing. It only prints how to do the same by hand in your own Blender.

The addon runs the engines of addon/retopro/bin/<platform>/: retopro-engine for the Surface Type Organic and
retopro-engine-hard for Hard Surface. Both ways say which of the two are there, because the addon never takes one in
place of the other: without its engine a Surface Type cannot generate.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADDON = ROOT / "addon" / "retopro"
WRAPPER = ROOT / "tools" / "blender-isolated.sh"
REPOSITORY = "user_default"         # Blender's own local repository, called "User Default"
FOLDERS = ("resources", "config", "scripts", "extensions")
PLATFORM = {"darwin": "macos", "win32": "windows-x64"}.get(sys.platform, "linux-x64")
# Surface Type -> (file name of its engine, the --core of tools/build-engine.sh that builds it)
ENGINES = {"Organic": ("retopro-engine", "organic"), "Hard Surface": ("retopro-engine-hard", "hard")}

ENABLE = f"""
import bpy, addon_utils
if addon_utils.enable("bl_ext.{REPOSITORY}.retopro", default_set=True, persistent=True) is None:
    raise SystemExit("RetoPro could not be enabled")
bpy.ops.wm.save_userpref()
print("RetoPro is enabled in this profile")
"""


def user_folders() -> list[Path]:
    """Where Blender keeps the settings of the person who runs this. They are off limits."""
    home = Path.home()
    folders = [home / "Library/Application Support/Blender", home / ".config/blender"]
    if os.environ.get("APPDATA"):
        folders.append(Path(os.environ["APPDATA"]) / "Blender Foundation" / "Blender")
    return [folder.resolve() for folder in folders]


def engines(addon: Path = ADDON) -> str:
    """Which of the two engines this addon folder has for this system, and how to get one that is missing."""
    folder = addon / "bin" / PLATFORM
    suffix = ".exe" if sys.platform == "win32" else ""
    lines = [f"Engines in {folder}:"]
    missing = []
    for surface, (name, core) in ENGINES.items():
        found = (folder / (name + suffix)).is_file()
        lines.append(f"  {name + suffix:<24} {'found' if found else 'MISSING'}   (Surface Type {surface})")
        if not found:
            missing.append((surface, core))
    for surface, core in missing:
        lines.append(f"Without it, Generate refuses the Surface Type {surface}. Build it with:\n"
                     f"  tools/build-engine.sh build --core {core} --install")
    return "\n".join(lines)


def manual_steps() -> str:
    link_command = (f'mklink /D "<that folder>\\retopro" "{ADDON}"' if sys.platform == "win32"
                    else f'ln -s "{ADDON}" "<that folder>/retopro"')
    return f"""Nothing was changed. To run RetoPro from this repository in your own Blender:

 1. In Blender: Edit > Preferences > Get Extensions, open the "Repositories" menu at the top right, select
    "User Default" and note its folder (open "Advanced" to see it).
 2. Quit Blender and link the addon into that folder:
      {link_command}
 3. Start Blender, open Preferences > Add-ons, search for RetoPro and enable it.
 4. After an edit, restart Blender.

Removing the extension in Blender then deletes only the link. Do NOT add this repository's addon/ folder as a custom
directory of an extension repository: removing the extension there deletes the source code.

To leave your own Blender alone, use a separate profile:
      python3 "{Path(__file__).resolve()}" --profile DIR --enable"""


def link(profile: Path) -> Path:
    """Put the link into the profile and return its path."""
    target = profile.resolve()
    for folder in user_folders():
        if target == folder or folder in target.parents:
            raise SystemExit(f"{profile} belongs to your own Blender. Choose another folder, or run this without "
                             "--profile to see the manual steps.")
    for name in FOLDERS:
        (target / name).mkdir(parents=True, exist_ok=True)
    repository = target / "extensions" / REPOSITORY
    repository.mkdir(exist_ok=True)
    path = repository / "retopro"
    if path.is_symlink():
        path.unlink()
    elif path.exists():
        raise SystemExit(f"{path} exists and is not a link. Remove it first.")
    try:
        path.symlink_to(ADDON, target_is_directory=True)
    except OSError as ex:
        hint = " On Windows this needs Developer Mode or an administrator." if sys.platform == "win32" else ""
        raise SystemExit(f"Could not create the link: {ex}.{hint}") from ex
    return path


def enable_command(profile: Path, posix: bool | None = None) -> tuple[list[str], dict[str, str]]:
    """Command and environment that enable the addon in `profile` without touching anybody's Blender settings.

    tools/blender-isolated.sh is a shell script, which Windows cannot start. There Blender is started directly with
    what the script would set up, as tools/build_extension.py does: Blender from the BLENDER variable or from PATH."""
    posix = os.name == "posix" if posix is None else posix
    env = {**os.environ, "RETOPRO_BLENDER_PROFILE": str(profile)}
    if posix:
        return [str(WRAPPER), "--python-exit-code", "1", "--python-expr", ENABLE], env
    blender = os.environ.get("BLENDER") or shutil.which("blender") or "blender"
    for name in FOLDERS:
        env[f"BLENDER_USER_{name.upper()}"] = str(profile / name)
    return [blender, "-b", "--factory-startup", "--python-exit-code", "1", "--python-expr", ENABLE], env


def start_hint(profile: Path, posix: bool | None = None) -> str:
    """How to start Blender with `profile`, in the syntax of this system's shell."""
    posix = os.name == "posix" if posix is None else posix
    if posix:
        blender = os.environ.get("BLENDER", "/Applications/Blender.app/Contents/MacOS/Blender")
        variables = " \\\n  ".join(f'BLENDER_USER_{name.upper()}="{profile / name}"' for name in FOLDERS)
        return f"Start Blender with this profile:\n  {variables} \\\n  \"{blender}\""
    blender = os.environ.get("BLENDER") or shutil.which("blender") or "blender.exe"
    variables = "\n".join(f'  set "BLENDER_USER_{name.upper()}={profile / name}"' for name in FOLDERS)
    return f"Start Blender with this profile, in a Command Prompt:\n{variables}\n  \"{blender}\""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--profile", type=Path, help="folder of a separate Blender profile; created when missing")
    parser.add_argument("--enable", action="store_true", help="also enable the addon in that profile")
    args = parser.parse_args()
    if args.profile is None:
        if args.enable:
            parser.error("--enable needs --profile")
        print(manual_steps())
        print()
        print(engines())
        return 0
    path = link(args.profile)
    profile = args.profile.resolve()
    print(f"Linked {path} -> {ADDON}")
    print(engines())
    if args.enable:
        command, env = enable_command(profile)
        try:
            code = subprocess.run(command, env=env).returncode
        except OSError as ex:
            print(f"Could not start {command[0]}: {ex.strerror or ex}. Set the BLENDER variable to the Blender "
                  "program and try again.", file=sys.stderr)
            return 1
        if code != 0:
            print("Blender could not enable the addon, see above.", file=sys.stderr)
            return 1
    print(start_hint(profile))
    if not args.enable:
        print("Then enable RetoPro in Preferences > Add-ons.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
