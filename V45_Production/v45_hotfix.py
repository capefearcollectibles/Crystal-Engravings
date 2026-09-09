#!/usr/bin/env python3
"""V45.0.2 runtime hotfix.

Fixes issues found in the first two Mando production tests:
1. Blender --factory-startup can leave scene.world as None.
2. Blender may print a Python traceback yet still return exit code 0.
3. Blender 5.2.1 LTS on the target Windows system exposes BLENDER_EEVEE,
   not BLENDER_EEVEE_NEXT. The turntable renderer now selects the first
   supported engine at runtime instead of assuming one enum name.

No geometry, UV, texture, or xTool packaging behavior is changed here.
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

import v45_pipeline as core


# -----------------------------------------------------------------------------
# Patch 1: ensure the factory-empty Blender scene has a World datablock.
# -----------------------------------------------------------------------------
_OLD_WORLD = "    bpy.context.scene.world.color=(0.02,0.02,0.02)"
_NEW_WORLD = """    if bpy.context.scene.world is None:\n        bpy.context.scene.world=bpy.data.worlds.new('V45World')\n    bpy.context.scene.world.color=(0.02,0.02,0.02)"""
if _OLD_WORLD not in core.BLENDER_WORKER:
    raise RuntimeError(
        "V45.0.2 hotfix could not locate the expected Blender world line; "
        "runtime version mismatch"
    )
core.BLENDER_WORKER = core.BLENDER_WORKER.replace(_OLD_WORLD, _NEW_WORLD, 1)


# -----------------------------------------------------------------------------
# Patch 2: choose a render-engine enum that actually exists in this Blender.
# Blender 5.2.1 LTS on Sam's Windows install reports:
#   BLENDER_EEVEE, BLENDER_WORKBENCH, CYCLES
# whereas some Blender builds expose BLENDER_EEVEE_NEXT instead.
# -----------------------------------------------------------------------------
_OLD_ENGINE = (
    "    scene=bpy.context.scene; scene.render.engine='BLENDER_EEVEE_NEXT'; "
    "scene.render.resolution_x=360; scene.render.resolution_y=360; "
    "scene.render.resolution_percentage=100; scene.render.image_settings.file_format='PNG'"
)
_NEW_ENGINE = """    scene=bpy.context.scene\n    _engine_ok=False\n    for _engine in ('BLENDER_EEVEE','BLENDER_EEVEE_NEXT','BLENDER_WORKBENCH','CYCLES'):\n        try:\n            scene.render.engine=_engine\n            _engine_ok=True\n            break\n        except Exception:\n            pass\n    if not _engine_ok:\n        raise RuntimeError('No supported Blender render engine found for V45 turntable')\n    scene.render.resolution_x=360\n    scene.render.resolution_y=360\n    scene.render.resolution_percentage=100\n    scene.render.image_settings.file_format='PNG'"""
if _OLD_ENGINE not in core.BLENDER_WORKER:
    raise RuntimeError(
        "V45.0.2 hotfix could not locate the expected Blender engine line; "
        "runtime version mismatch"
    )
core.BLENDER_WORKER = core.BLENDER_WORKER.replace(_OLD_ENGINE, _NEW_ENGINE, 1)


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
    """Run subprocess and fail on traceback or missing output artifacts.

    Blender can return process exit code 0 after a Python script traceback.
    Treat that as a hard failure so the log reports the original Blender error
    rather than cascading into a misleading FileNotFoundError in the next stage.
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
core.V45_VERSION = "45.0.2"


if __name__ == "__main__":
    raise SystemExit(core.main())
