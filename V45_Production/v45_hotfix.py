#!/usr/bin/env python3
"""V45.0.1 runtime hotfix.

Fixes two issues found in the first Mando production test:
1. Blender --factory-startup --use_empty can leave scene.world as None.
2. Blender may print a Python traceback yet still return exit code 0, so V45 must
   inspect Blender output and verify stage artifacts before continuing.

This wrapper patches the V45.0 runtime in memory, then calls its normal CLI.
No geometry, UV, texture, or xTool packaging behavior is changed here.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

import v45_pipeline as core


# Patch the generated Blender worker so an empty factory scene always gets a World.
_OLD_WORLD = "    bpy.context.scene.world.color=(0.02,0.02,0.02)"
_NEW_WORLD = """    if bpy.context.scene.world is None:\n        bpy.context.scene.world=bpy.data.worlds.new('V45World')\n    bpy.context.scene.world.color=(0.02,0.02,0.02)"""
if _OLD_WORLD not in core.BLENDER_WORKER:
    raise RuntimeError("V45 hotfix could not locate the expected Blender world line; runtime version mismatch")
core.BLENDER_WORKER = core.BLENDER_WORKER.replace(_OLD_WORLD, _NEW_WORLD, 1)


def _expected_outputs(cmd: list[str]) -> list[Path]:
    """Infer required Blender worker outputs from the command line."""
    try:
        marker = cmd.index("--")
        args = cmd[marker + 1:]
    except ValueError:
        return []
    if not args:
        return []
    if args[0] == "stl_to_obj_uv" and len(args) >= 4:
        return [Path(args[2]), Path(args[3])]
    if args[0] == "preview_turntable" and len(args) >= 3:
        return [Path(args[2])]
    return []


def robust_run(cmd: list[str], label: str, cwd: Optional[Path] = None) -> None:
    """Run a subprocess and fail on Python traceback or missing output artifacts.

    Blender can occasionally exit 0 after a Python script traceback. That made the
    original V45 run continue into a secondary FileNotFoundError. This wrapper makes
    the first real failure the reported failure.
    """
    core._log("\n" + "=" * 96)
    core._log(label)
    core._log("=" * 96)
    core._log(" ".join(f'\"{x}\"' if " " in x else x for x in cmd))

    result = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    )
    output = result.stdout or ""
    if output:
        print(output, end="" if output.endswith("\n") else "\n", flush=True)

    traceback_seen = "Traceback (most recent call last):" in output
    if result.returncode != 0 or traceback_seen:
        reason = f"exit code {result.returncode}"
        if traceback_seen:
            reason += "; Blender Python traceback detected"
        raise RuntimeError(f"{label} failed: {reason}")

    missing = []
    for p in _expected_outputs(cmd):
        if not p.exists() or p.stat().st_size <= 0:
            missing.append(str(p))
    if missing:
        raise RuntimeError(
            f"{label} returned success but did not create required output(s): "
            + "; ".join(missing)
        )


core._run = robust_run
core.V45_VERSION = "45.0.1"


if __name__ == "__main__":
    raise SystemExit(core.main())
