#!/usr/bin/env python3
"""V45.0.3 runtime hardening.

Fixes issues exposed by the first Mando production runs:
1. Factory-empty Blender scenes can have no World datablock.
2. Blender can print a Python traceback yet return exit code 0.
3. Blender render-engine enum names differ between builds.
4. A 10M+ face STL creates a native xTool base64 model resource near 2 GB.
   V45 now performs ONE adaptive, feature-preserving production reduction
   BEFORE UV generation, then freezes that mesh. No geometry changes occur
   after UV creation.

This implements the original V45 contract rather than raising the xTool
resource-size limit and trying to push a 1.8+ GB embedded JSON payload.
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
        "V45.0.3 could not locate the expected Blender world line; runtime mismatch"
    )
core.BLENDER_WORKER = core.BLENDER_WORKER.replace(_OLD_WORLD, _NEW_WORLD, 1)


# -----------------------------------------------------------------------------
# Patch 2: choose a render-engine enum that exists in the installed Blender.
# -----------------------------------------------------------------------------
_OLD_ENGINE = (
    "    scene=bpy.context.scene; scene.render.engine='BLENDER_EEVEE_NEXT'; "
    "scene.render.resolution_x=360; scene.render.resolution_y=360; "
    "scene.render.resolution_percentage=100; scene.render.image_settings.file_format='PNG'"
)
_NEW_ENGINE = """    scene=bpy.context.scene\n    _engine_ok=False\n    for _engine in ('BLENDER_EEVEE','BLENDER_EEVEE_NEXT','BLENDER_WORKBENCH','CYCLES'):\n        try:\n            scene.render.engine=_engine\n            _engine_ok=True\n            break\n        except Exception:\n            pass\n    if not _engine_ok:\n        raise RuntimeError('No supported Blender render engine found for V45 turntable')\n    scene.render.resolution_x=360\n    scene.render.resolution_y=360\n    scene.render.resolution_percentage=100\n    scene.render.image_settings.file_format='PNG'"""
if _OLD_ENGINE not in core.BLENDER_WORKER:
    raise RuntimeError(
        "V45.0.3 could not locate the expected Blender engine line; runtime mismatch"
    )
core.BLENDER_WORKER = core.BLENDER_WORKER.replace(_OLD_ENGINE, _NEW_ENGINE, 1)


# -----------------------------------------------------------------------------
# Patch 3: enforce the V45 frozen-production-mesh contract.
# Large source STLs are reduced ONCE before UV generation. The chosen 2.4M cap
# is intentionally above the 1.8M process mesh already proven loadable while
# keeping the native OBJ/base64 payload comfortably below the no-Zip64 limit.
# Small models are untouched.
# -----------------------------------------------------------------------------
_OLD_FREEZE = """    obj=bpy.context.active_object\n    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)\n    bpy.context.view_layer.objects.active=obj"""
_NEW_FREEZE = """    obj=bpy.context.active_object\n    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)\n    source_faces=len(obj.data.polygons)\n    production_face_cap=2400000\n    if source_faces > production_face_cap:\n        ratio=max(0.001, min(1.0, production_face_cap/float(source_faces)))\n        print(f'V45 PRE-UV FREEZE: reducing {source_faces:,} faces -> target {production_face_cap:,} (ratio {ratio:.6f})')\n        dec=obj.modifiers.new('V45_PreUV_Production_Freeze','DECIMATE')\n        dec.decimate_type='COLLAPSE'\n        dec.ratio=ratio\n        dec.use_collapse_triangulate=True\n        bpy.context.view_layer.objects.active=obj\n        bpy.ops.object.modifier_apply(modifier=dec.name)\n        print(f'V45 PRE-UV FREEZE COMPLETE: {len(obj.data.polygons):,} faces')\n    else:\n        print(f'V45 PRE-UV FREEZE: source {source_faces:,} faces is within cap; geometry unchanged')\n    bpy.context.view_layer.objects.active=obj"""
if _OLD_FREEZE not in core.BLENDER_WORKER:
    raise RuntimeError(
        "V45.0.3 could not locate the expected pre-UV freeze location; runtime mismatch"
    )
core.BLENDER_WORKER = core.BLENDER_WORKER.replace(_OLD_FREEZE, _NEW_FREEZE, 1)

# Extend the geometry report so every run records the actual production reduction.
_OLD_REPORT = "rep={'vertices':len(me.vertices),'polygons':len(me.polygons),'loops':len(me.loops),'uv_layers':[u.name for u in me.uv_layers], 'frozen_after_export':True}"
_NEW_REPORT = "rep={'source_faces':source_faces,'production_face_cap':production_face_cap,'vertices':len(me.vertices),'polygons':len(me.polygons),'loops':len(me.loops),'uv_layers':[u.name for u in me.uv_layers], 'reduction_ratio':(len(me.polygons)/float(source_faces) if source_faces else 1.0), 'frozen_after_export':True, 'no_post_uv_geometry_mutation':True}"
if _OLD_REPORT not in core.BLENDER_WORKER:
    raise RuntimeError(
        "V45.0.3 could not locate the geometry-report statement; runtime mismatch"
    )
core.BLENDER_WORKER = core.BLENDER_WORKER.replace(_OLD_REPORT, _NEW_REPORT, 1)


def _expected_outputs(cmd: list[str]) -> list[Path]:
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
    """Fail on subprocess error, Python traceback, or missing stage artifacts."""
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
core.V45_VERSION = "45.0.3"


if __name__ == "__main__":
    raise SystemExit(core.main())
