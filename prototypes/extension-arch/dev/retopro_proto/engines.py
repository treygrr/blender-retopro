"""Locates engine executables and builds their command lines."""
import os, platform, shutil, stat, sys
import bpy

HERE = os.path.dirname(os.path.realpath(__file__))


def platform_dir():
    system = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
    arch = {"arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), "x64")
    return f"{system}-{arch}"


def native_engine_path():
    exe = "retopro_engine" + (".exe" if sys.platform == "win32" else "")
    path = os.path.join(HERE, "bin", platform_dir(), exe)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"RetoPro engine is not available for {platform_dir()}")
    if not os.access(path, os.X_OK):
        # Blender's extension installer drops the executable bit when unzipping.
        try:
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:                       # read-only (system) repository: run a private copy
            dst = os.path.join(bpy.utils.extension_path_user(__package__, path="bin", create=True), exe)
            shutil.copyfile(path, dst); os.chmod(dst, 0o755)
            path = dst
    return path


def native_argv(src, dst, settings):
    return [native_engine_path(), "--input", src, "--output", dst,
            "--steps", settings.debug_steps, "--step-ms", settings.debug_step_ms, "--fail", settings.debug_fail]


def quadriflow_argv(src, dst, settings):
    worker = os.path.join(HERE, "engine_workers", "quadriflow_worker.py")
    return [bpy.app.binary_path, "-b", "--factory-startup", "--python-exit-code", "9", "--python", worker, "--",
            src, dst, settings.target_faces, settings.seed]
