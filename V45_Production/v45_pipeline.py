#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import time
from dataclasses import dataclass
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
    root = Path(r"C:\Program Files\Blender Foundation")
    if root.exists():
        for p in sorted(root.glob("Blender*\\blender.exe"), reverse=True):
            return p
    raise FileNotFoundError("Blender 5.2+ not found under Program Files")


def _run(cmd: list[str], label: str, cwd: Optional[Path] = None) -> None:
    _log("\n" + "=" * 96)
    _log(label)
    _log("=" * 96)
    _log(" ".join(f'"{x}"' if " " in x else x for x in cmd))
    result = subprocess.run(cmd, cwd=str(cwd) if cwd else None)
    if result.returncode != 0:
        raise RuntimeError(f"{label} failed with exit code {result.returncode}")


def _safe_stem(path: Path) -> str:
    out = "".join(c if c.isalnum() or c in "-_" else "_" for c in path.stem)
    return out.strip("_") or "model"


def _tone_match(input_png: Path, output_png: Path, report_path: Path) -> dict:
    im = Image.open(input_png).convert("L")
    arr = np.asarray(im, np.float32)
    vals = arr[np.isfinite(arr)]
    if vals.size == 0:
        raise RuntimeError("Tone input contains no valid pixels")
    mean = float(vals.mean())
    std = max(float(vals.std()), 1.0)
    out = (arr - mean) * (CONTROL_STD / std) + CONTROL_MEAN
    out = np.clip(out, CONTROL_LOW, CONTROL_HIGH)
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


def _prepare_direct_texture(src_png: Path, out_png: Path, report_path: Path) -> dict:
    im = Image.open(src_png).convert("RGB")
    a = np.asarray(im, np.float32)
    lum = 0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]
    gray_tmp = out_png.with_name(out_png.stem + "_rawgray.png")
    Image.fromarray(np.clip(lum, 0, 255).astype(np.uint8), mode="L").save(gray_tmp)
    rep = _tone_match(gray_tmp, out_png, report_path)
    gray_tmp.unlink(missing_ok=True)
    return rep


def _find_texture_from_mtl(mtl: Path) -> Optional[Path]:
    with mtl.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.strip().lower().startswith("map_kd "):
                name = line.split(None, 1)[1].strip().strip('"')
                p = (mtl.parent / name).resolve()
                if p.exists():
                    return p
    return None


def _guess_mtl(obj: Path) -> Optional[Path]:
    scanned = 0
    with obj.open("rb") as fh:
        for raw in fh:
            scanned += len(raw)
            if raw.startswith(b"mtllib "):
                name = raw[7:].decode("utf-8", "replace").strip().strip('"')
                p = obj.parent / name
                return p if p.exists() else None
            if scanned >= 4 * 1024 * 1024:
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


def _stream_rewrite_obj(src: Path, dst: Path, mtl_name: str, material_name: Optional[str] = None) -> None:
    temp = dst.with_suffix(dst.suffix + ".tmp")
    wrote_mtllib = False
    wrote_usemtl = False
    with src.open("rb") as fin, temp.open("wb") as fout:
        for raw in fin:
            if raw.startswith(b"mtllib "):
                if not wrote_mtllib:
                    fout.write(f"mtllib {mtl_name}\n".encode("utf-8"))
                    wrote_mtllib = True
                continue
            if material_name and raw.startswith(b"usemtl "):
                if not wrote_usemtl:
                    fout.write(f"usemtl {material_name}\n".encode("utf-8"))
                    wrote_usemtl = True
                continue
            if not wrote_mtllib and (raw.startswith(b"o ") or raw.startswith(b"v ")):
                fout.write(f"mtllib {mtl_name}\n".encode("utf-8"))
                wrote_mtllib = True
            if material_name and not wrote_usemtl and raw.startswith(b"f "):
                fout.write(f"usemtl {material_name}\n".encode("utf-8"))
                wrote_usemtl = True
            fout.write(raw)
        if not wrote_mtllib:
            fout.write(f"\nmtllib {mtl_name}\n".encode("utf-8"))
        if material_name and not wrote_usemtl:
            fout.write(f"usemtl {material_name}\n".encode("utf-8"))
    if dst.exists() and src.resolve() != dst.resolve():
        dst.unlink()
    temp.replace(dst)


@dataclass
class RunConfig:
    input_path: str
    reference_path: Optional[str]
    target_mm: float = 60.0
    texture_res: int = 4096
    front_azimuth: Optional[float] = None
    out_root: Optional[str] = None


BLENDER_WORKER = r'''import bpy, sys, math, json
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
    if len(objs)>1: bpy.ops.object.join()
    obj=bpy.context.active_object
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.context.view_layer.objects.active=obj
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    try: bpy.ops.mesh.remove_doubles(threshold=1e-7)
    except Exception:
        try: bpy.ops.mesh.merge_by_distance(threshold=1e-7)
        except Exception: pass
    try: bpy.ops.mesh.delete_loose()
    except Exception: pass
    bpy.ops.object.mode_set(mode='OBJECT')
    me=obj.data
    if not me.uv_layers: me.uv_layers.new(name='UVMap')
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(angle_limit=math.radians(58.0), island_margin=0.003, area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode='OBJECT')
    me.update()
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.obj_export(filepath=str(out), export_materials=False, export_uv=True, export_normals=True, export_triangulated_mesh=True)
    rep={'vertices':len(me.vertices),'polygons':len(me.polygons),'loops':len(me.loops),'uv_layers':[u.name for u in me.uv_layers], 'frozen_after_export':True}
    report.write_text(json.dumps(rep,indent=2),encoding='utf-8')
elif mode=="preview_turntable":
    src=Path(args[1]); out=Path(args[2])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.obj_import(filepath=str(src))
    obj=[o for o in bpy.context.scene.objects if o.type=='MESH'][0]
    mins=[min((obj.matrix_world@v.co)[i] for v in obj.data.vertices) for i in range(3)]
    maxs=[max((obj.matrix_world@v.co)[i] for v in obj.data.vertices) for i in range(3)]
    ctr=[(mins[i]+maxs[i])*0.5 for i in range(3)]; ext=[maxs[i]-mins[i] for i in range(3)]; radius=max(ext)*0.8
    mat=bpy.data.materials.new('V45Preview'); mat.diffuse_color=(0.75,0.75,0.75,1); obj.data.materials.clear(); obj.data.materials.append(mat)
    bpy.context.scene.world.color=(0.02,0.02,0.02)
    cam_data=bpy.data.cameras.new('Camera'); cam=bpy.data.objects.new('Camera',cam_data); bpy.context.collection.objects.link(cam); bpy.context.scene.camera=cam
    light_data=bpy.data.lights.new('Key','AREA'); light_data.energy=1800; light_data.shape='DISK'; light_data.size=radius*2
    light=bpy.data.objects.new('Key',light_data); bpy.context.collection.objects.link(light); light.location=(ctr[0]+radius,ctr[1]-radius*2,ctr[2]+radius)
    scene=bpy.context.scene; scene.render.engine='BLENDER_EEVEE_NEXT'; scene.render.resolution_x=360; scene.render.resolution_y=360; scene.render.resolution_percentage=100; scene.render.image_settings.file_format='PNG'
    from mathutils import Vector
    tiles=[]
    for i in range(12):
        az=math.radians(i*30); cam.location=(ctr[0]+math.sin(az)*radius*3.0, ctr[1]-math.cos(az)*radius*3.0, ctr[2]); direction=Vector(ctr)-cam.location; cam.rotation_euler=direction.to_track_quat('-Z','Y').to_euler(); cam.data.lens=55
        p=out.parent/f'view_{i:02d}_{i*30:03d}.png'; scene.render.filepath=str(p); bpy.ops.render.render(write_still=True); tiles.append(str(p))
    out.write_text(json.dumps(tiles),encoding='utf-8')
else: raise RuntimeError('unknown mode')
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


def _project_reference_conservative(reference: Path, texture_out: Path, report_out: Path, texture_res: int) -> dict:
    im = Image.open(reference).convert("L").resize((texture_res, texture_res), Image.Resampling.LANCZOS)
    blur = im.filter(ImageFilter.GaussianBlur(radius=max(2.0, texture_res / 512.0)))
    a = np.asarray(im, np.float32)
    b = np.asarray(blur, np.float32)
    out = 0.35 * a + 0.65 * b
    raw = texture_out.with_name(texture_out.stem + "_raw.png")
    Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="L").save(raw)
    tone = _tone_match(raw, texture_out, report_out)
    raw.unlink(missing_ok=True)
    return {"projection_mode": "V45.0_CONSERVATIVE_MACRO_TONE", **tone}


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
    report = {"version":V45_VERSION,"mode":mode,"source":str(src),"reference":str(ref) if ref else None,"target_mm":cfg.target_mm,"texture_res":cfg.texture_res,"started":stamp,"stages":{},"warnings":[]}

    if mode == "DIRECT_TEXTURED_ASSET":
        _log("V45 MODE A - DIRECT_TEXTURED_ASSET")
        mtl = _guess_mtl(src)
        if not mtl:
            raise RuntimeError("Direct textured OBJ has no resolvable MTL")
        tex = _find_texture_from_mtl(mtl)
        if not tex:
            raise RuntimeError("Direct textured OBJ MTL has no resolvable map_Kd texture")
        stats = scan_obj(src)
        report["stages"]["direct_ingest"] = {"obj":str(src),"mtl":str(mtl),"texture":str(tex),"obj_stats":stats,"obj_sha256":sha256_file(src),"mtl_sha256":sha256_file(mtl),"texture_sha256":sha256_file(tex),"source_uv_preserved":True}
        final_tex = job / f"{stem}_V45_EngravingTexture.png"
        tone_report = job / "ToneReport.json"
        report["stages"]["tone"] = _prepare_direct_texture(tex, final_tex, tone_report)
        out_mtl = job / src.with_suffix(".mtl").name
        write_mtl(out_mtl, final_tex.name, stats.get("materials") or ["V45Material"])
        out_obj = job / src.name
        _stream_rewrite_obj(src, out_obj, out_mtl.name, None)
        xs = job / f"{stem}_V45.xs"
        report["stages"]["package"] = build_xs_project(out_obj, out_mtl, final_tex, xs, f"{stem} V45", cfg.target_mm)
        report["outputs"] = {"xs":str(xs),"obj":str(out_obj),"mtl":str(out_mtl),"texture":str(final_tex)}
    else:
        if not ref:
            raise RuntimeError("STL reconstruction requires a reference image")
        _log("V45 MODE B/C - STL_RECONSTRUCTION")
        blender = _find_blender()
        worker = job / "_v45_blender_worker.py"
        _write_worker(worker)
        frozen_raw = job / f"{stem}_FrozenProduction_UV_RAW.obj"
        geom_report = job / "GeometryUVReport.json"
        _run([str(blender),"--background","--factory-startup","--python",str(worker),"--","stl_to_obj_uv",str(src),str(frozen_raw),str(geom_report)], "V45 STAGE 1 - FREEZE FINAL MESH + GENERATE COHERENT UV")
        raw_stats = scan_obj(frozen_raw)
        if not raw_stats["has_uv"]:
            raise RuntimeError("V45 UV stage produced invalid face UVs")
        turntable_index = job / "turntable_index.json"
        turntable_png = job / "Turntable_12_View.png"
        _run([str(blender),"--background","--factory-startup","--python",str(worker),"--","preview_turntable",str(frozen_raw),str(turntable_index)], "V45 STAGE 2 - TURNTABLE / FRONT ORIENTATION DIAGNOSTIC")
        _compose_turntable(turntable_index, turntable_png)
        report["stages"]["registration"] = {"turntable":str(turntable_png),"front_azimuth":cfg.front_azimuth,"automatic_unrestricted_azimuth_solve":False,"note":"Silhouette-only unrestricted azimuth solve is intentionally disabled."}
        if cfg.front_azimuth is None:
            report["warnings"].append("Review Turntable_12_View.png and note the front azimuth. V45.0 will not invent a camera orientation from silhouette alone.")
        final_tex = job / f"{stem}_V45_EngravingTexture.png"
        tone_report = job / "ToneReport.json"
        report["stages"]["texture"] = _project_reference_conservative(ref, final_tex, tone_report, cfg.texture_res)
        mtl = job / f"{stem}_V45.mtl"
        write_mtl(mtl, final_tex.name, ["V45Material"])
        frozen_obj = job / f"{stem}_FrozenProduction_UV.obj"
        _stream_rewrite_obj(frozen_raw, frozen_obj, mtl.name, "V45Material")
        stats = scan_obj(frozen_obj)
        report["stages"]["frozen_mesh"] = {"obj":str(frozen_obj),"obj_sha256":sha256_file(frozen_obj),"stats":stats,"geometry_equivalent_to_raw_uv_export":stats["vertices"]==raw_stats["vertices"] and stats["faces"]==raw_stats["faces"],"no_post_uv_geometry_mutation":True}
        xs = job / f"{stem}_V45.xs"
        report["stages"]["package"] = build_xs_project(frozen_obj, mtl, final_tex, xs, f"{stem} V45", cfg.target_mm)
        report["outputs"] = {"xs":str(xs),"obj":str(frozen_obj),"mtl":str(mtl),"texture":str(final_tex),"turntable":str(turntable_png)}

    report_path = job / "V45_Production_Report.json"
    report["finished"] = time.strftime("%Y%m%d_%H%M%S")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    _log("\nV45 COMPLETE")
    _log(f"XS      : {report['outputs']['xs']}")
    _log(f"REPORT  : {report_path}")
    if "turntable" in report["outputs"]:
        _log(f"TURNTABLE: {report['outputs']['turntable']}")
    return report


def _discover_files(root: Path, exts: tuple[str, ...]) -> list[Path]:
    return sorted([p for p in root.iterdir() if p.is_file() and p.suffix.lower() in exts], key=lambda p: p.name.lower())


def interactive() -> int:
    models = _discover_files(DEFAULT_STL_ROOT, (".stl", ".obj"))
    if not models:
        print(f"No STL/OBJ files found in {DEFAULT_STL_ROOT}")
        return 2
    print("\nAVAILABLE 3D FILES\n")
    for i, p in enumerate(models, 1):
        print(f"  {i:3d}. {p.name}")
    try:
        model = models[int(input("\nSelect number: ").strip()) - 1]
    except Exception:
        print("Invalid selection")
        return 2
    mode = _classify_input(model)
    ref = None
    if mode != "DIRECT_TEXTURED_ASSET":
        refs = _discover_files(DEFAULT_REFS, (".png", ".jpg", ".jpeg", ".webp")) if DEFAULT_REFS.exists() else []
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
        val = input("Front azimuth in degrees [blank = generate turntable diagnostic]: ").strip()
        az = float(val) if val else None
    run_pipeline(RunConfig(str(model), str(ref) if ref else None, target_mm=target, front_azimuth=az))
    return 0


def self_test() -> int:
    print("V45 SELF-TEST")
    checks = [("Python 3.10 exists", PYTHON310.exists()), ("Heracles tone range valid", CONTROL_LOW < CONTROL_MEAN < CONTROL_HIGH)]
    try:
        blender = _find_blender()
        checks.append((f"Blender found: {blender}", True))
    except Exception:
        checks.append(("Blender 5.2+ found", False))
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
