#!/usr/bin/env python3
from __future__ import annotations

import base64
import hashlib
import json
import random
import string
import tempfile
import time
import uuid
import zipfile
from pathlib import Path
from typing import Iterable

# Native Heracles-calibrated INNER_THREE_D defaults.
POWER = 72
DOT_DURATION_US = 360
LAYER_HEIGHT = 0.03
POINT_SPACING = 0.05
FREQUENCY_KHZ = 40
REFRACTIVE_INDEX = 1.5
K9_MATERIAL_ID = 3849

TARGET_X = 35.0
TARGET_Y = 35.0
TARGET_Z = 25.0

PROJECT_COVER_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def _uuid() -> str:
    return str(uuid.uuid4())


def _local_id(length: int = 20) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(length))


def _now_ms() -> int:
    return int(time.time() * 1000)


def _json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def scan_obj(path: Path | str) -> dict:
    path = Path(path)
    mins = [float("inf")] * 3
    maxs = [float("-inf")] * 3
    vertices = texcoords = normals = faces = 0
    malformed_uv_faces = 0
    mtllib = None
    materials: list[str] = []
    seen_materials: set[str] = set()

    with path.open("rb") as fh:
        for raw in fh:
            if raw.startswith(b"v "):
                parts = raw.split()
                if len(parts) >= 4:
                    try:
                        xyz = [float(parts[1]), float(parts[2]), float(parts[3])]
                    except ValueError:
                        continue
                    for i, value in enumerate(xyz):
                        mins[i] = min(mins[i], value)
                        maxs[i] = max(maxs[i], value)
                    vertices += 1
            elif raw.startswith(b"vt "):
                texcoords += 1
            elif raw.startswith(b"vn "):
                normals += 1
            elif raw.startswith(b"f "):
                faces += 1
                fields = raw.split()[1:]
                if len(fields) != 3 or any(b"/" not in token or token.split(b"/")[1] == b"" for token in fields):
                    malformed_uv_faces += 1
            elif raw.startswith(b"mtllib ") and mtllib is None:
                try:
                    mtllib = Path(raw[7:].decode("utf-8", "replace").strip()).name
                except Exception:
                    mtllib = None
            elif raw.startswith(b"usemtl "):
                name = raw[7:].decode("utf-8", "replace").strip()
                if name and name not in seen_materials:
                    seen_materials.add(name)
                    materials.append(name)

    if not vertices:
        raise RuntimeError(f"No OBJ vertices found: {path}")
    if not faces:
        raise RuntimeError(f"No OBJ faces found: {path}")

    return {
        "path": str(path),
        "vertices": vertices,
        "texcoords": texcoords,
        "normals": normals,
        "faces": faces,
        "malformed_uv_faces": malformed_uv_faces,
        "has_uv": texcoords > 0 and malformed_uv_faces == 0,
        "mtllib": mtllib,
        "materials": materials or ["V45Material"],
        "bbox_min": mins,
        "bbox_max": maxs,
        "bbox_extent": [maxs[i] - mins[i] for i in range(3)],
    }


def build_display_transform(obj_path: Path | str, target_max_mm: float) -> dict:
    stats = scan_obj(obj_path)
    mins = stats["bbox_min"]
    maxs = stats["bbox_max"]
    dims = stats["bbox_extent"]
    largest = max(dims)
    if largest <= 0:
        raise RuntimeError("OBJ has zero-size bounds")

    scale = float(target_max_mm) / largest
    cx = (mins[0] + maxs[0]) * 0.5
    cy = (mins[1] + maxs[1]) * 0.5
    cz = (mins[2] + maxs[2]) * 0.5

    # xTool's native OBJ transform is column-major. Standard OBJ is Y-up;
    # the matrix maps OBJ Y -> xTool world Z (display.sizeY = engraving height).
    tx = TARGET_X - cx * scale
    ty = TARGET_Z - cz * scale
    tz = TARGET_Y + cy * scale
    matrix = [
        scale, 0, 0, 0,
        0, 0, -scale, 0,
        0, scale, 0, 0,
        tx, ty, tz, 1,
    ]
    return {
        "matrix": matrix,
        "sizeX": dims[0] * scale,
        "sizeZ": dims[2] * scale,
        "sizeY": dims[1] * scale,
        "scale": scale,
        "obj_stats": stats,
    }


def _stream_base64(out, source: Path | str) -> None:
    with Path(source).open("rb") as src:
        while True:
            chunk = src.read(3 * 1024 * 1024)
            if not chunk:
                break
            out.write(base64.b64encode(chunk))


def _write_resource_json(temp: Path, obj: Path, mtl: Path, png: Path) -> None:
    def js(value: str) -> bytes:
        return json.dumps(value, ensure_ascii=False).encode("utf-8")

    with temp.open("wb") as out:
        out.write(b'{"modelSerializedData":{"data":"data:application/octet-stream;base64,')
        _stream_base64(out, obj)
        out.write(b'","filename":')
        out.write(js(obj.name))
        out.write(b',"mimeType":""},"pointCloudSampling":{},"resources":[')

        out.write(b'{"data":{"data":"data:image/png;base64,')
        _stream_base64(out, png)
        out.write(b'","filename":')
        out.write(js(png.name))
        out.write(b',"mimeType":"image/png"},"filename":')
        out.write(js(png.name))
        out.write(b'},')

        out.write(b'{"data":{"data":"data:application/octet-stream;base64,')
        _stream_base64(out, mtl)
        out.write(b'","filename":')
        out.write(js(mtl.name))
        out.write(b',"mimeType":""},"filename":')
        out.write(js(mtl.name))
        out.write(b'}]}')


def _zip64_entries(zf: zipfile.ZipFile) -> list[str]:
    found: list[str] = []
    for info in zf.infolist():
        extra = info.extra
        pos = 0
        while pos + 4 <= len(extra):
            header_id = int.from_bytes(extra[pos:pos + 2], "little")
            data_size = int.from_bytes(extra[pos + 2:pos + 4], "little")
            if header_id == 0x0001:
                found.append(info.filename)
            pos += 4 + data_size
    return found


def build_xs_project(
    obj_path: Path | str,
    mtl_path: Path | str,
    png_path: Path | str,
    xs_path: Path | str,
    project_name: str,
    target_max_mm: float = 60.0,
    forbid_zip64: bool = True,
    max_resource_bytes: int = 1_800_000_000,
) -> dict:
    obj = Path(obj_path)
    mtl = Path(mtl_path)
    png = Path(png_path)
    xs = Path(xs_path)

    for item in (obj, mtl, png):
        if not item.exists():
            raise FileNotFoundError(item)

    transform = build_display_transform(obj, target_max_mm)
    stats = transform["obj_stats"]
    if not stats["has_uv"]:
        raise RuntimeError("xTool textured packaging requires valid OBJ face UV indices")

    project_id = _uuid()
    canvas_id = _uuid()
    display_id = _uuid()
    resource_id = _uuid()
    group_tag = _uuid()
    local_project_id = _local_id()
    timestamp = _now_ms()

    profile_textured = "profile_" + uuid.uuid4().hex[:8]
    profile_fill = "profile_" + uuid.uuid4().hex[:8]
    patch_textured = "patch_" + uuid.uuid4().hex[:8]
    patch_fill = "patch_" + uuid.uuid4().hex[:8]
    binding_textured = "binding_" + uuid.uuid4().hex[:8]
    binding_fill = "binding_" + uuid.uuid4().hex[:8]

    temp = Path(tempfile.mkstemp(prefix="v45_xtool_resource_", suffix=".json")[1])
    try:
        _write_resource_json(temp, obj, mtl, png)
        if temp.stat().st_size > max_resource_bytes:
            raise RuntimeError(
                f"Embedded model resource too large: {temp.stat().st_size:,} bytes "
                f"> {max_resource_bytes:,}"
            )

        resource_hash = sha256_file(temp)
        resource_name = f"{resource_hash}.json"
        resource_ref = f"resources/{resource_name}"

        project_json = {
            "__v2__": True,
            "version": "2.0.0",
            "schemaMeta": {
                "schemaVersion": "2.1.0",
                "format": "directory",
                "migratedFrom": "1.0",
                "migratedAt": timestamp,
            },
            "projectId": project_id,
            "projectTraceID": project_id,
            "projectName": project_name,
            "activeCanvasId": canvas_id,
            "activeDeviceId": "GS009-CLASS-4-1",
            "versionInfo": {
                "source": "pc",
                "appVersion": "1.8.25",
                "savedAt": timestamp,
                "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 xToolStudio/1.8.25",
                "minRequiredVersion": "2.6.0",
                "appMinRequiredVersion": "",
                "webMinRequiredVersion": "",
            },
            "created": timestamp,
            "modify": timestamp,
            "modules": {"canvases": [canvas_id], "devices": ["GS009-CLASS-4-1"]},
            "cover": "resources/project-cover.png",
            "customProjectData": {"projectTraceID": project_id},
        }

        textured_values = {
            "subdivide": POINT_SPACING,
            "speed": 80,
            "dotDuration": DOT_DURATION_US,
            "layer_h": LAYER_HEIGHT,
            "power": POWER,
            "repeat": 1,
            "frequency": FREQUENCY_KHZ,
            "refractive_index": REFRACTIVE_INDEX,
            "isPrintTexture": True,
            "innerProcessMode": "dot_cloud",
            "strengthenEnable": True,
            "strengthDirection": 2,
            "strengthenMultiple": 3,
            "isWhiteModel": False,
            "supportWhiteModel": True,
            "xySubdivideEnable": False,
            "xySubdivide": 300,
            "depthCompensation": False,
            "compensationStrength": "standard",
            "processingType": "INNER_THREE_D",
        }
        fill_values = {
            "density": 300,
            "speed": 80,
            "dotDuration": 200,
            "layer_h": 0.1,
            "power": 1,
            "repeat": 1,
            "frequency": FREQUENCY_KHZ,
            "depthCompensation": False,
            "compensationStrength": "standard",
        }
        profiles = {
            "profiles": {
                profile_textured: {
                    "id": profile_textured,
                    "processingType": "INNER_THREE_D",
                    "values": textured_values,
                },
                profile_fill: {
                    "id": profile_fill,
                    "processingType": "INNER_THREE_D_FILL",
                    "values": fill_values,
                },
            }
        }

        canvas = {
            "id": canvas_id,
            "title": "{panel}1",
            "hidden": False,
            "layerData": {},
            "groupData": {},
            "batchData": {"entryType": "BATCH_TEMPLATE", "bindings": []},
            "extendInfo": {
                "type": "3d",
                "consumable": {
                    "type": "Box", "x": 0, "z": 0, "y": 0,
                    "sizeX": 70, "sizeZ": 70, "sizeY": 70,
                },
                "version": "1.0.54",
                "gridSize": 70,
            },
            "chunkLayout": {"displayCount": 1, "chunkCount": 1, "chunkIndexes": [0]},
        }

        displays = {
            "canvasId": canvas_id,
            "chunkIndex": 0,
            "displays": [{
                "id": display_id,
                "type": "MODEL_3D",
                "matrix": transform["matrix"],
                "x": TARGET_X,
                "z": TARGET_Z,
                "y": TARGET_Y,
                "sizeX": transform["sizeX"],
                "sizeZ": transform["sizeZ"],
                "sizeY": transform["sizeY"],
                "processId": "",
                "groupTag": group_tag,
                "visible": True,
                "visibleState": True,
                "lockState": False,
                "enableTransform": True,
                "zOrder": 1,
                "sourceId": "",
                "lockRatio": True,
                "name": project_name,
                "customData": {},
                "userData": {"id": display_id, "localProjectId": local_project_id},
                "alpha": 1,
                "resourceId": resource_id,
                "modelDataRef": resource_ref,
                "isWhiteModel": False,
                "isPointCloudModel": False,
                "displayMode": "simplified",
                "hasSimplifiedModel": False,
            }],
        }

        textured_patch = {
            "id": patch_textured,
            "profileId": profile_textured,
            "source": "material",
            "material": {
                "materialType": "customize",
                "materialId": K9_MATERIAL_ID,
                "paramSource": "customParams",
                "planType": "dot_cloud",
            },
            "overrides": dict(textured_values),
        }
        fill_patch = {
            "id": patch_fill,
            "profileId": profile_fill,
            "source": "material",
            "material": {
                "materialType": "customize",
                "materialId": K9_MATERIAL_ID,
                "paramSource": "customParams",
                "planType": "dot_cloud",
            },
            "overrides": dict(fill_values),
        }
        device = {
            "id": "GS009-CLASS-4-1",
            "deviceCode": "GS009-CLASS-4",
            "extId": "GS009-CLASS-4",
            "extName": "F2 Ultra UV",
            "power": [5],
            "processing": {
                canvas_id: {
                    "id": canvas_id,
                    "activeMode": "INNER_LASER",
                    "modes": {
                        "INNER_LASER": {
                            "ignoredDisplayIds": [],
                            "data": {
                                "material": K9_MATERIAL_ID,
                                "lightSourceMode": "uv",
                                "thickness": 0,
                                "processPath": "auto",
                                "pathPlanning": "noSupport",
                                "fillPlanning": "separate",
                                "xcsUsed": [],
                            },
                            "profileRefs": [profile_textured, profile_fill],
                            "patches": {
                                patch_textured: textured_patch,
                                patch_fill: fill_patch,
                            },
                            "bindings": [
                                {
                                    "bindingId": binding_textured,
                                    "baseProfileId": profile_textured,
                                    "patchIds": [patch_textured],
                                    "displayIds": [display_id],
                                    "canvasId": canvas_id,
                                    "mode": "INNER_LASER",
                                },
                                {
                                    "bindingId": binding_fill,
                                    "baseProfileId": profile_fill,
                                    "patchIds": [patch_fill],
                                    "displayIds": [],
                                    "shadowOf": binding_textured,
                                    "canvasId": canvas_id,
                                    "mode": "INNER_LASER",
                                },
                            ],
                        }
                    },
                }
            },
            "customProjectData": {},
        }

        resource_meta = {
            "ref": resource_ref,
            "metadata": {
                "kind": "template",
                "source": {"type": "workspace", "value": resource_name},
            },
        }
        cover_meta = {
            "ref": "resources/project-cover.png",
            "metadata": {
                "kind": "image",
                "source": {"type": "workspace", "value": "project-cover.png"},
                "mimeType": "image/png",
            },
        }
        persistence_meta = {"schemaVersion": "2.0.0", "protocol": "xcs-workspace-v2"}

        xs.parent.mkdir(parents=True, exist_ok=True)
        if xs.exists():
            xs.unlink()

        with zipfile.ZipFile(
            xs,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=6,
            allowZip64=not forbid_zip64,
        ) as zf:
            zf.writestr("meta/persistence-meta.json", _json_bytes(persistence_meta))
            zf.writestr("project.json", _json_bytes(project_json))
            zf.writestr("profiles.json", _json_bytes(profiles))
            zf.writestr(f"canvases/{canvas_id}.json", _json_bytes(canvas))
            zf.writestr(f"canvases/{canvas_id}/displays-0.json", _json_bytes(displays))
            zf.writestr("devices/device-GS009-CLASS-4-1.json", _json_bytes(device))
            zf.writestr(f"resources/{resource_name}.meta.json", _json_bytes(resource_meta))
            zf.write(temp, arcname=resource_ref)
            zf.writestr("resources/project-cover.png.meta.json", _json_bytes(cover_meta))
            zf.writestr("resources/project-cover.png", PROJECT_COVER_PNG)
            zf.writestr(".format", b"v2")

        report = validate_xs(xs)
        report.update({
            "xs": str(xs),
            "process_faces": stats["faces"],
            "process_vertices": stats["vertices"],
            "process_texcoords": stats["texcoords"],
            "process_obj_bytes": obj.stat().st_size,
            "process_texture_bytes": png.stat().st_size,
            "native_resource_json_bytes": temp.stat().st_size,
            "official_material_id": K9_MATERIAL_ID,
            "texture_engraving_enabled": True,
            "has_simplified_model": False,
            "native_full_model": True,
            "xtool_model_layout": "NATIVE_INLINE_PROCESS_SAFE",
            "target_max_mm": float(target_max_mm),
        })
        return report
    finally:
        try:
            temp.unlink()
        except OSError:
            pass


def validate_xs(xs_path: Path | str) -> dict:
    xs = Path(xs_path)
    with zipfile.ZipFile(xs, "r") as zf:
        bad = zf.testzip()
        names = set(zf.namelist())
        required = {
            ".format",
            "meta/persistence-meta.json",
            "project.json",
            "profiles.json",
            "devices/device-GS009-CLASS-4-1.json",
        }
        zip64 = _zip64_entries(zf)
        profiles = json.loads(zf.read("profiles.json"))
        device = json.loads(zf.read("devices/device-GS009-CLASS-4-1.json"))
        project = json.loads(zf.read("project.json"))

        textured = [
            p.get("values", {}) for p in profiles.get("profiles", {}).values()
            if p.get("processingType") == "INNER_THREE_D"
        ]
        if not textured:
            raise RuntimeError("XS has no INNER_THREE_D profile")
        values = textured[0]
        device_text = json.dumps(device, separators=(",", ":"))

        checks = {
            "zip_integrity_passed": bad is None,
            "required_entries_present": required.issubset(names),
            "zip64_entries": len(zip64),
            "workspace_schema": project.get("schemaMeta", {}).get("schemaVersion"),
            "texture_engraving_binding": values.get("isPrintTexture") is True,
            "dot_cloud": values.get("innerProcessMode") == "dot_cloud",
            "official_k9_material_binding": f'"materialId":{K9_MATERIAL_ID}' in device_text,
        }
        if not checks["zip_integrity_passed"]:
            raise RuntimeError(f"ZIP validation failed at {bad}")
        if not checks["required_entries_present"]:
            raise RuntimeError("XS is missing required workspace entries")
        if checks["zip64_entries"]:
            raise RuntimeError(f"XS contains Zip64 metadata: {zip64[:5]}")
        if not checks["texture_engraving_binding"] or not checks["dot_cloud"]:
            raise RuntimeError("XS textured engraving profile is incomplete")
        if not checks["official_k9_material_binding"]:
            raise RuntimeError("XS does not carry official K9 material id 3849")

        return {
            "xs_bytes": xs.stat().st_size,
            "xs_sha256": sha256_file(xs),
            **checks,
        }


def write_mtl(path: Path | str, texture_name: str, materials: Iterable[str] = ("V45Material",)) -> Path:
    path = Path(path)
    blocks: list[str] = ["# V45 xTool texture material\n"]
    for material in materials:
        blocks.extend([
            f"newmtl {material}\n",
            "Ns 1.000000\n",
            "Ka 1.000000 1.000000 1.000000\n",
            "Kd 1.000000 1.000000 1.000000\n",
            "Ks 0.000000 0.000000 0.000000\n",
            "d 1.000000\n",
            "illum 1\n",
            f"map_Kd {texture_name}\n\n",
        ])
    path.write_text("".join(blocks), encoding="utf-8")
    return path


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Build native xTool XS from OBJ + UV texture.")
    ap.add_argument("--input-obj", required=True)
    ap.add_argument("--mtl", required=True)
    ap.add_argument("--texture", required=True)
    ap.add_argument("--output-xs", required=True)
    ap.add_argument("--project-name", default="V45_Model")
    ap.add_argument("--target-max-mm", type=float, default=60.0)
    args = ap.parse_args()

    result = build_xs_project(
        args.input_obj,
        args.mtl,
        args.texture,
        args.output_xs,
        args.project_name,
        target_max_mm=args.target_max_mm,
    )
    print(json.dumps(result, indent=2))
