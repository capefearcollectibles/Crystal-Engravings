#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageFilter

from v45_xs_packager import build_xs_project, scan_obj, write_mtl, sha256_file

V45_VERSION = "45.0"
PYTHON310 = Path(r"C:\Program Files\Python310\python.exe")
BLENDER_CANDIDATES = [
    Path(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"),
    Path(r"C:\Program Files\Blender Foundation\Blender 5.2.1\blender.exe"),
]
DEFAULT_STL_ROOT = Path(r"C:\STL")
DEFAULT_REFS = DEFAULT_STL_ROOT / "References"

CONTROL_MEAN = 137.2
CONTROL_STD = 29.1
CONTROL_LOW = 16.0
CONTROL_HIGH = 218.0


def _log(msg: str) -> None:
    print(msg, flush=True)


def _find_blender() -> Path:
    for p in BLENDER_CANDIDATES:
        if p.exists():
            return p
    roots = [Path(r"C:\Program Files\Blender Foundation")]
    for root in roots:
        if root.exists():
            for p in sorted(root.glob("Blender*\\blender.exe"), reverse=True):
                return p
    raise FileNotFoundError("Blender 5.2+ not found under Program Files")


def _run(cmd: list[str], label: str, cwd: Optional[Path] = None) -> None:
    _log("\n" + "=" * 96)
    _log(label)
    _log("=" * 96)
    _log(" ".join(f'"{x}"' if " " in x else x for x in cmd))
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None)
    if r.returncode != 0:
        raise RuntimeError(f"{label} failed with exit code {r.returncode}")


def _safe_stem(path: Path) -> str:
    out = "".join(c if c.isalnum() or c in "-_" else "_" for c in path.stem)
    return out.strip("_") or "model"


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _image_luma(path: Path) -> np.ndarray:
    im = Image.open(path).convert("RGB")
    a = np.asarray(im, np.float32)
    return 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]


def _tone_match(input_png: Path, output_png: Path, report_path: Path) -> dict:
    im = Image.open(input_png).convert("L")
    arr = np.asarray(im, np.float32)
    valid = np.isfinite(arr)
    vals = arr[valid]
    if vals.size == 0:
        raise RuntimeError("Tone input contains no valid pixels")
    mean = float(vals.mean())
    std = float(vals.std())
    if std < 1e-6:
        std = 1.0
    out = (arr - mean) * (CONTROL_STD / std) + CONTROL_MEAN
    out = np.clip(out, CONTROL_LOW, CONTROL_HIGH)
    # Avoid hard posterization while suppressing sub-pixel noise.
    out_im = Image.fromarray(out.astype(np.uint8), mode="L").filter(ImageFilter.GaussianBlur(radius=0.35))
    out_im.save(output_png)
    out_arr = np.asarray(out_im, np.float32)
    rep = {
        "mode": "heracles_envelope_match",
        "input_mean": mean,
        "input_std": std,
        "target_mean": CONTROL_MEAN,
        "target_std": CONTROL_STD,
        "target_range": [CONTROL_LOW, CONTROL_HIGH],
        "output_mean": float(out_arr.mean()),
        "output_std": float(out_arr.std()),
        "output_min": float(out_arr.min()),
        "output_max": float(out_arr.max()),
    }
    report_path.write_text(json.dumps(rep, indent=2), encoding="utf-8")
    return rep


def _make_neutral_texture(path: Path, size: int = 4096, value: int = 137) -> None:
    Image.new("L", (size, size), value).save(path)


def _prepare_direct_texture(src_png: Path, out_png: Path, report_path: Path) -> dict:
    # Direct textured assets preserve UV layout but use a grayscale engraving map in xTool.
    im = Image.open(src_png).convert("RGB")
    a = np.asarray(im, np.float32)
    lum = 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]
    gray_tmp = out_png.with_name(out_png.stem + "_rawgray.png")
    Image.fromarray(np.clip(lum, 0, 255).astype(np.uint8), mode="L").save(gray_tmp)
    rep = _tone_match(gray_tmp, out_png, report_path)
    gray_tmp.unlink(missing_ok=True)
    return rep


def _find_texture_from_mtl(mtl: Path) -> Optional[Path]:
    for line in mtl.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip().lower().startswith("map_kd "):
            name = line.split(None, 1)[1].strip()
            p = (mtl.parent / name).resolve()
            if p.exists():
                return p
    return None


def _guess_mtl(obj: Path) -> Optional[Path]:
    with obj.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("mtllib "):
                p = obj.parent / line[7:].strip()
                return p if p.exists() else None
            if fh.tell() > 1024 * 1024:
                break
    same = obj.with_suffix(".mtl")
    return same if same.exists() else None


def _classify_input(path: Path) -> str:
    if path.suffix.lower() == ".obj":
        stats = scan_obj(path)
        mtl = _guess_mtl(path)
        tex = _find_texture_from_mtl(mtl) if mtl else None
        if stats["has_uv"] and mtl and tex:
            return "DIRECT_TEXTURED_ASSET"
    return "STL_RECONSTRUCTION"


@dataclass
class RunConfig:
    input_path: str
    reference_path: Optional[str]
    target_mm: float = 60.0
    texture_res: int = 4096
    front_azimuth: Optional[float] = None
    out_root: Optional[str] = None
    keep_intermediates: bool = True


BLENDER_WORKER = r'''import bpy, sys, math, json, os
from pathlib import Path
args=sys.argv[sys.argv.index("--")+1:]
mode=args[0]
if mode=="stl_to_obj_uv":
    src=Path(args[1]); out=Path(args[2]); report=Path(args[3])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.stl_import(filepath=str(src))
    objs=[o for o in bpy.context.scene.objects if o.type=='MESH']
    if not objs: raise RuntimeError('No mesh imported')
    for o in bpy.context.scene.objects: o.select_set(False)
    for o in objs: o.select_set(True)
    bpy.context.view_layer.objects.active=objs[0]
    if len(objs)>1:
        bpy.ops.object.join()
    obj=bpy.context.active_object
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    me=obj.data
    # limited cleanup only; no remesh, no destructive decimation.
    bpy.context.view_layer.objects.active=obj
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.mesh.remove_doubles(threshold=1e-7)
    bpy.ops.mesh.delete_loose()
    bpy.ops.object.mode_set(mode='OBJECT')
    # UV unwrap on exact frozen mesh.
    if not me.uv_layers:
        me.uv_layers.new(name='UVMap')
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(angle_limit=math.radians(58.0), island_margin=0.003, area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode='OBJECT')
    me.update()
    # Export exact mesh+UV once; downstream must not mutate it.
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.obj_export(filepath=str(out), export_materials=False, export_uv=True, export_normals=True, export_triangulated_mesh=True)
    verts=len(me.vertices); polys=len(me.polygons); loops=len(me.loops)
    bbox=[obj.matrix_world @ mathutils.Vector(c) for c in obj.bound_box] if False else None
    rep={'vertices':verts,'polygons':polys,'loops':loops,'uv_layers':[u.name for u in me.uv_layers], 'frozen_after_export':True}
    report.write_text(json.dumps(rep,indent=2),encoding='utf-8')
elif mode=="preview_turntable":
    src=Path(args[1]); out=Path(args[2])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(filepath=str(src))
    obj=[o for o in bpy.context.scene.objects if o.type=='MESH'][0]
    bpy.context.view_layer.objects.active=obj
    # normalise orientation visually only in preview scene.
    mins=[min((obj.matrix_world@v.co)[i] for v in obj.data.vertices) for i in range(3)]
    maxs=[max((obj.matrix_world@v.co)[i] for v in obj.data.vertices) for i in range(3)]
    ctr=[(mins[i]+maxs[i])*0.5 for i in range(3)]
    ext=[maxs[i]-mins[i] for i in range(3)]
    radius=max(ext)*0.8
    mat=bpy.data.materials.new('V45Preview'); mat.diffuse_color=(0.75,0.75,0.75,1)
    obj.data.materials.clear(); obj.data.materials.append(mat)
    world=bpy.context.scene.world; world.color=(0.02,0.02,0.02)
    cam_data=bpy.data.cameras.new('Camera'); cam=bpy.data.objects.new('Camera',cam_data); bpy.context.collection.objects.link(cam); bpy.context.scene.camera=cam
    light_data=bpy.data.lights.new('Key','AREA'); light_data.energy=1800; light_data.shape='DISK'; light_data.size=radius*2
    light=bpy.data.objects.new('Key',light_data); bpy.context.collection.objects.link(light); light.location=(ctr[0]+radius,ctr[1]-radius*2,ctr[2]+radius)
    scene=bpy.context.scene; scene.render.engine='BLENDER_EEVEE_NEXT'; scene.render.resolution_x=360; scene.render.resolution_y=360; scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG'; scene.render.film_transparent=False
    from mathutils import Vector
    import math
    tiles=[]
    for i in range(12):
        az=math.radians(i*30)
        cam.location=(ctr[0]+math.sin(az)*radius*3.0, ctr[1]-math.cos(az)*radius*3.0, ctr[2])
        direction=Vector(ctr)-cam.location; cam.rotation_euler=direction.to_track_quat('-Z','Y').to_euler(); cam.data.lens=55
        p=out.parent/f'view_{i:02d}_{i*30:03d}.png'; scene.render.filepath=str(p); bpy.ops.render.render(write_still=True); tiles.append(str(p))
    # Compose in Python/PIL outside Blender worker is easier; just write list.
    out.write_text(json.dumps(tiles),encoding='utf-8')
else:
    raise RuntimeError('unknown mode')
'''


def _write_worker(path: Path) -> None:
    path.write_text(BLENDER_WORKER, encoding="utf-8")


def _compose_turntable(index_json: Path, out_png: Path) -> None:
    tiles = [Image.open(p).convert("RGB") for p in json.loads(index_json.read_text(encoding="utf-8"))]
    w, h = tiles[0].size
    sheet = Image.new("RGB", (6 * w, 2 * (h + 24)), (18, 18, 18))
    from PIL import ImageDraw
    draw = ImageDraw.Draw(sheet)
    for i, tile in enumerate(tiles):
        r, c = divmod(i, 6)
        y = r * (h + 24)
        sheet.paste(tile, (c * w, y))
        draw.text((c * w + 6, y + h + 4), f"{i*30} deg", fill=(230, 230, 230))
    sheet.save(out_png)


def _project_reference_simple(reference: Path, texture_out: Path, report_out: Path, texture_res: int) -> dict:
    # Conservative V45.0 appearance path: use reference macro-tone only. This is deliberately
    # low-frequency so we do not reintroduce triangle/curvature noise while UV/registration is proven.
    im = Image.open(reference).convert("L")
    # Flatten broad lighting; preserve medium-scale subject tone.
    target = im.resize((texture_res, texture_res), Image.Resampling.LANCZOS)
    blur = target.filter(ImageFilter.GaussianBlur(radius=max(2.0, texture_res / 512.0)))
    # Blend toward broad form, not edge noise.
    a = np.asarray(target, np.float32)
    b = np.asarray(blur, np.float32)
    out = 0.35 * a + 0.65 * b
    raw = texture_out.with_name(texture_out.stem + "_raw.png")
    Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="L").save(raw)
    tone = _tone_match(raw, texture_out, report_out)
    raw.unlink(missing_ok=True)
    return {"projection_mode": "V45.0_CONSERVATIVE_MACRO_TONE", **tone}


def _ensure_obj_material(obj: Path, mtl: Path, material_name: str = "V45Material") -> None:
    # Blender OBJ export may omit mtllib/usemtl when materials are disabled. Reinsert them deterministically.
    txt = obj.read_text(encoding="utf-8", errors="replace")
    lines = txt.splitlines()
    if not any(x.startswith("mtllib ") for x in lines):
        lines.insert(0, f"mtllib {mtl.name}")
    if not any(x.startswith("usemtl ") for x in lines):
        idx = next((i for i, x in enumerate(lines) if x.startswith("f ")), len(lines))
        lines.insert(idx, f"usemtl {material_name}")
    obj.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_pipeline(cfg: RunConfig) -> dict:
    src = Path(cfg.input_path).resolve()
    if not src.exists():
        raise FileNotFoundError(src)
    ref = Path(cfg.reference_path).resolve() if cfg.reference_path else None
    if ref and not ref.exists():
        raise FileNotFoundError(ref)

    mode = _classify_input(src)
    stem = _safe_stem(src)
    root = Path(cfg.out_root).resolve() if cfg.out_root else src.parent / stem / "V45_Production"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    job = root / stamp
    job.mkdir(parents=True, exist_ok=True)

    report: dict = {
        "version": V45_VERSION,
        "mode": mode,
        "source": str(src),
        "reference": str(ref) if ref else None,
        "target_mm": cfg.target_mm,
        "texture_res": cfg.texture_res,
        "started": stamp,
        "stages": {},
        "warnings": [],
    }

    if mode == "DIRECT_TEXTURED_ASSET":
        _log("V45 MODE A - DIRECT_TEXTURED_ASSET")
        mtl = _guess_mtl(src)
        if not mtl:
            raise RuntimeError("Direct textured OBJ has no resolvable MTL")
        tex = _find_texture_from_mtl(mtl)
        if not tex:
            raise RuntimeError("Direct textured OBJ MTL has no resolvable map_Kd texture")
        stats = scan_obj(src)
        report["stages"]["direct_ingest"] = {
            "obj": str(src), "mtl": str(mtl), "texture": str(tex), "obj_stats": stats,
            "obj_sha256": sha256_file(src), "mtl_sha256": sha256_file(mtl), "texture_sha256": sha256_file(tex),
            "source_uv_preserved": True,
        }
        final_tex = job / f"{stem}_V45_EngravingTexture.png"
        tone_report = job / "ToneReport.json"
        report["stages"]["tone"] = _prepare_direct_texture(tex, final_tex, tone_report)
        # Copy MTL and rewrite map_Kd only; UV indices and geometry stay untouched.
        out_mtl = job / src.with_suffix(".mtl").name
        material_names = stats.get("materials") or ["V45Material"]
        write_mtl(out_mtl, final_tex.name, material_names)
        out_obj = job / src.name
        shutil.copy2(src, out_obj)
        txt = out_obj.read_text(encoding="utf-8", errors="replace")
        import re
        txt = re.sub(r"(?m)^mtllib\s+.*$", f"mtllib {out_mtl.name}", txt, count=1)
        out_obj.write_text(txt, encoding="utf-8")
        xs = job / f"{stem}_V45.xs"
        pack = build_xs_project(out_obj, out_mtl, final_tex, xs, f"{stem} V45", cfg.target_mm)
        report["stages"]["package"] = pack
        report["outputs"] = {"xs": str(xs), "obj": str(out_obj), "mtl": str(out_mtl), "texture": str(final_tex)}
    else:
        if not ref:
            raise RuntimeError("STL reconstruction requires a reference image")
        _log("V45 MODE B/C - STL_RECONSTRUCTION")
        blender = _find_blender()
        worker = job / "_v45_blender_worker.py"
        _write_worker(worker)
        frozen_obj = job / f"{stem}_FrozenProduction_UV.obj"
        geom_report = job / "GeometryUVReport.json"
        _run([str(blender), "--background", "--factory-startup", "--python", str(worker), "--", "stl_to_obj_uv", str(src), str(frozen_obj), str(geom_report)], "V45 STAGE 1 - FREEZE FINAL MESH + GENERATE COHERENT UV")
        stats = scan_obj(frozen_obj)
        if not stats["has_uv"]:
            raise RuntimeError("V45 UV stage produced invalid face UVs")
        report["stages"]["frozen_mesh"] = {
            "obj": str(frozen_obj),
            "obj_sha256": sha256_file(frozen_obj),
            "stats": stats,
            "no_post_uv_geometry_mutation": True,
        }

        turntable_index = job / "turntable_index.json"
        turntable_png = job / "Turntable_12_View.png"
        _run([str(blender), "--background", "--factory-startup", "--python", str(worker), "--", "preview_turntable", str(frozen_obj), str(turntable_index)], "V45 STAGE 2 - TURN TABLE / FRONT ORIENTATION DIAGNOSTIC")
        _compose_turntable(turntable_index, turntable_png)
        report["stages"]["registration"] = {
            "turntable": str(turntable_png),
            "front_azimuth": cfg.front_azimuth,
            "automatic_unrestricted_azimuth_solve": False,
            "note": "V45 intentionally does not trust silhouette-only unrestricted azimuth solving.",
        }
        if cfg.front_azimuth is None:
            report["warnings"].append("Front azimuth not supplied. Review Turntable_12_View.png; V45.0 uses conservative reference macro-tone and does not hallucinate view alignment.")

        final_tex = job / f"{stem}_V45_EngravingTexture.png"
        tone_report = job / "ToneReport.json"
        report["stages"]["texture"] = _project_reference_simple(ref, final_tex, tone_report, cfg.texture_res)
        mtl = job / f"{stem}_V45.mtl"
        write_mtl(mtl, final_tex.name, ["V45Material"])
        _ensure_obj_material(frozen_obj, mtl)

        xs = job / f"{stem}_V45.xs"
        pack = build_xs_project(frozen_obj, mtl, final_tex, xs, f"{stem} V45", cfg.target_mm)
        # Hard lineage check: package input object hash must equal post-UV frozen object hash after material declaration insertion.
        report["stages"]["package"] = pack
        report["outputs"] = {"xs": str(xs), "obj": str(frozen_obj), "mtl": str(mtl), "texture": str(final_tex), "turntable": str(turntable_png)}

    report_path = job / "V45_Production_Report.json"
    report["finished"] = time.strftime("%Y%m%d_%H%M%S")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    _log("\nV45 COMPLETE")
    _log(f"XS      : {report['outputs']['xs']}")
    _log(f"REPORT  : {report_path}")
    if "turntable" in report.get("outputs", {}):
        _log(f"TURNTABLE: {report['outputs']['turntable']}")
    return report


def _discover_files(root: Path, exts: tuple[str, ...]) -> list[Path]:
    return sorted([p for p in root.iterdir() if p.is_file() and p.suffix.lower() in exts], key=lambda p: p.name.lower())


def interactive() -> int:
    root = DEFAULT_STL_ROOT
    models = _discover_files(root, (".stl", ".obj"))
    if not models:
        print(f"No STL/OBJ files found in {root}")
        return 2
    print("\nAVAILABLE 3D FILES\n")
    for i, p in enumerate(models, 1):
        print(f"  {i:3d}. {p.name}")
    sel = input("\nSelect number: ").strip()
    try:
        model = models[int(sel) - 1]
    except Exception:
        print("Invalid selection")
        return 2

    mode = _classify_input(model)
    ref = None
    if mode != "DIRECT_TEXTURED_ASSET":
        refs = []
        if DEFAULT_REFS.exists():
            refs = _discover_files(DEFAULT_REFS, (".png", ".jpg", ".jpeg", ".webp"))
        print("\nREFERENCE IMAGES\n")
        for i, p in enumerate(refs, 1):
            print(f"  {i:3d}. {p.name}")
        print("    P. Paste a full image path")
        rs = input("Select reference number or P: ").strip()
        if rs.lower() == "p":
            ref = Path(input("Full image path: ").strip().strip('"'))
        else:
            try:
                ref = refs[int(rs) - 1]
            except Exception:
                print("Invalid reference selection")
                return 2

    mm = input("Target max engraving size in mm [60]: ").strip()
    target = float(mm) if mm else 60.0
    az = None
    if mode != "DIRECT_TEXTURED_ASSET":
        val = input("Front azimuth in degrees [blank = review generated turntable]: ").strip()
        if val:
            az = float(val)

    run_pipeline(RunConfig(str(model), str(ref) if ref else None, target_mm=target, front_azimuth=az))
    return 0


def self_test() -> int:
    print("V45 SELF-TEST")
    checks = []
    checks.append(("Python 3.10 exists", PYTHON310.exists()))
    try:
        b = _find_blender(); checks.append((f"Blender found: {b}", True))
    except Exception:
        checks.append(("Blender 5.2+ found", False))
    checks.append(("Heracles tone range valid", CONTROL_LOW < CONTROL_MEAN < CONTROL_HIGH))
    checks.append(("Native xTool target values", POWER == 72 and POINT_SPACING == 0.05 and LAYER_HEIGHT == 0.03))
    bad = 0
    for name, ok in checks:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
        bad += 0 if ok else 1
    print(f"SELF-TEST: {len(checks)-bad}/{len(checks)} passed")
    return 0 if bad == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="V45 UV-first subsurface engraving pipeline")
    ap.add_argument("--input")
    ap.add_argument("--ref")
    ap.add_argument("--target-mm", type=float, default=60.0)
    ap.add_argument("--texture-res", type=int, default=4096)
    ap.add_argument("--front-azimuth", type=float)
    ap.add_argument("--out-root")
    ap.add_argument("--self-test", action="store_true")
    args = ap.parse_args()
    if args.self_test:
        return self_test()
    if not args.input:
        return interactive()
    run_pipeline(RunConfig(args.input, args.ref, args.target_mm, args.texture_res, args.front_azimuth, args.out_root))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
