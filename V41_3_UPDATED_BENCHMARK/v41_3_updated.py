#!/usr/bin/env python3
"""V41.3 Updated Benchmark Launcher

Purpose
-------
Run the proven V41.3 production pipeline without changing its processing
architecture. This launcher adds only operational hardening:

* locks execution to Python 3.10 and C:\STL
* verifies the original V41.3 runtime is present
* snapshots every benchmark runtime file before the run
* records SHA-256 hashes for reproducibility
* launches the original C:\STL\v41_production.py unchanged
* validates the newest V41.3 Job JSON against the frozen benchmark contract
* refuses to substitute V42/V43/V44/V45 code paths

The V41.2 tone, registration, UV projection, material conversion and native
xTool packaging logic remain the original V41.3 implementation.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

VERSION = "V41.3-UPDATED-BENCHMARK-1"
ROOT = Path(r"C:\STL")
PY310 = Path(r"C:\Program Files\Python310\python.exe")
BLENDER_CANDIDATES = [
    Path(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"),
    Path(r"C:\Program Files\Blender Foundation\Blender 5.2.1\blender.exe"),
]
PACKAGE_DIR = Path(__file__).resolve().parent
SNAPSHOT_ROOT = ROOT / "V41_3_UPDATED_BENCHMARK" / "RuntimeSnapshots"
SESSION_ROOT = ROOT / "V41_3_UPDATED_BENCHMARK" / "Sessions"

# These files are the proven V41.3 processing path. Nothing from V42+ is used.
REQUIRED_RUNTIME = [
    "v41_production.py",
    "blender_worker_selective_reduce_local_v32_4.py",
    "blender_worker_local_texture_v32_4.py",
    "blender_v41_front.py",
    "blender_v41_project_tone.py",
    "blender_v41_preview.py",
    "xtool_packager_v30_native.py",
]

# Additional V41 files are snapshotted if present because v41_production.py may
# import helper modules by local filename.
OPTIONAL_PATTERNS = [
    "v41*.py",
    "blender_v41*.py",
    "*v41*.json",
]

# Frozen benchmark values recovered from a known-good V41.3 production Job.
EXPECTED = {
    "config.version": "V41_3_Production",
    "config.output_folder_name": "LocalTextureV41_3_Production",
    "config.geometry.max_faces": 6000000,
    "config.geometry.texture_size": 8192,
    "config.geometry.bake_backend": "CUDA",
    "config.geometry.selective_profile": "adaptive_roi",
    "config.geometry.smooth_angle_degrees": 180.0,
    "config.geometry.selective_worker": "blender_worker_selective_reduce_local_v32_4.py",
    "config.geometry.bake_worker": "blender_worker_local_texture_v32_4.py",
    "config.front.axis": "AUTO",
    "config.front.sign": "AUTO",
    "config.front.probe_resolution": 768,
    "config.front.render_resolution": 1152,
    "config.front.margin": 1.08,
    "config.registration.mode": "silhouette_bbox_similarity",
    "config.registration.apply_sift_transform": False,
    "config.registration.min_target_coverage": 0.88,
    "config.registration.min_silhouette_iou": 0.38,
    "config.registration.min_subject_mask_fraction": 0.08,
    "config.registration.max_subject_mask_fraction": 0.995,
    "config.registration.sift_evidence_only": True,
    "config.tone.preblur_sigma_px": 2.5,
    "config.tone.medium_sigma_px": 12.0,
    "config.tone.broad_sigma_px": 48.0,
    "config.tone.dead_zone": 0.12,
    "config.tone.power": 1.2,
    "config.tone.final_smooth_sigma_px": 3.0,
    "config.tone.tone_mode": "broad_plus_clipped_medium_detail",
    "config.tone.medium_detail_weight": 0.35,
    "config.tone.medium_detail_clip": 0.05,
    "config.projection.texture_size": 4096,
    "config.projection.front_facing_reject": 0.08,
    "config.projection.front_facing_full": 0.22,
    "config.projection.bake_margin_px": 2,
    "config.projection.try_cuda": True,
    "config.material.dark_gain_levels": 32.0,
    "config.material.light_gain_levels": 16.0,
    "config.material.final_black": 28,
    "config.material.final_white": 246,
    "config.package.forbid_zip64": True,
    "config.package.max_resource_bytes": 1800000000,
    "config.package.xtool_texture_enhancement": False,
    "config.workflow.enforce_frozen_v41_2": True,
}

FORBIDDEN_RUNTIME_NAMES = {
    "v42_production.py",
    "v43_production.py",
    "v44_production.py",
    "v45_pipeline.py",
    "v45_hotfix.py",
}


def banner(title: str) -> None:
    print("\n" + "=" * 96)
    print(title)
    print("=" * 96)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def find_blender() -> Path | None:
    for p in BLENDER_CANDIDATES:
        if p.exists():
            return p
    base = Path(r"C:\Program Files\Blender Foundation")
    if base.exists():
        found = sorted(base.glob(r"Blender*\blender.exe"), reverse=True)
        if found:
            return found[0]
    return None


def module_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def collect_runtime_files() -> list[Path]:
    files: dict[str, Path] = {}
    for name in REQUIRED_RUNTIME:
        p = ROOT / name
        if p.exists():
            files[p.name.lower()] = p
    for pattern in OPTIONAL_PATTERNS:
        for p in ROOT.glob(pattern):
            if p.is_file():
                files[p.name.lower()] = p
    # Also include the exact V32.4 workers even if their name did not match a V41 pattern.
    for name in REQUIRED_RUNTIME:
        p = ROOT / name
        if p.exists():
            files[p.name.lower()] = p
    return sorted(files.values(), key=lambda p: p.name.lower())


def self_test(verbose: bool = True) -> tuple[bool, dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def check(name: str, passed: bool, detail: str = "") -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})
        if verbose:
            print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""))

    check("C:\\STL exists", ROOT.exists(), str(ROOT))
    check("Python 3.10 executable exists", PY310.exists(), str(PY310))
    check("running interpreter is Python 3.10", sys.version_info[:2] == (3, 10), platform.python_version())
    blender = find_blender()
    check("Blender 5.2+ executable found", blender is not None, str(blender) if blender else "not found")

    for name in REQUIRED_RUNTIME:
        check(f"benchmark runtime present: {name}", (ROOT / name).exists(), str(ROOT / name))

    check("numpy import available", module_available("numpy"))
    check("Pillow import available", module_available("PIL"))
    check("OpenCV import available", module_available("cv2"))

    # Guard against accidentally running later architecture scripts.
    chosen_entry = ROOT / "v41_production.py"
    check("entry point is V41 only", chosen_entry.name.lower() not in FORBIDDEN_RUNTIME_NAMES, str(chosen_entry))

    ok = all(c["passed"] for c in checks)
    return ok, {"version": VERSION, "checks": checks, "ok": ok}


def snapshot_runtime() -> tuple[Path, dict[str, Any]]:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dest = SNAPSHOT_ROOT / stamp
    dest.mkdir(parents=True, exist_ok=False)
    rows: list[dict[str, Any]] = []

    for src in collect_runtime_files():
        dst = dest / src.name
        shutil.copy2(src, dst)
        rows.append({
            "name": src.name,
            "source": str(src),
            "snapshot": str(dst),
            "bytes": src.stat().st_size,
            "sha256": sha256(src),
        })

    manifest = {
        "version": VERSION,
        "created": stamp,
        "root": str(ROOT),
        "entry_point": str(ROOT / "v41_production.py"),
        "architecture_lock": "V41.3 production + frozen V41.2 core only",
        "forbidden_later_versions": sorted(FORBIDDEN_RUNTIME_NAMES),
        "files": rows,
    }
    path = dest / "BenchmarkRuntimeManifest.json"
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return dest, manifest


def dig(obj: Any, dotted: str) -> Any:
    cur = obj
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise KeyError(dotted)
        cur = cur[part]
    return cur


def newest_v413_job(started_epoch: float) -> Path | None:
    candidates: list[Path] = []
    # Search only known V41.3 output trees, never V42+ trees.
    try:
        for model_dir in ROOT.iterdir():
            if not model_dir.is_dir():
                continue
            vdir = model_dir / "LocalTextureV41_3_Production"
            if not vdir.exists():
                continue
            for p in vdir.rglob("Job*.json"):
                try:
                    if p.stat().st_mtime >= started_epoch - 5:
                        candidates.append(p)
                except OSError:
                    pass
    except OSError:
        pass
    return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def validate_job(job_path: Path) -> dict[str, Any]:
    data = json.loads(job_path.read_text(encoding="utf-8"))
    rows = []
    for key, expected in EXPECTED.items():
        try:
            actual = dig(data, key)
            passed = actual == expected
        except KeyError:
            actual = "<missing>"
            passed = False
        rows.append({"field": key, "expected": expected, "actual": actual, "passed": passed})
    return {
        "job": str(job_path),
        "version_field": data.get("version"),
        "passed": all(r["passed"] for r in rows),
        "checks": rows,
    }


def write_session_report(started: float, exit_code: int, snapshot: Path, manifest: dict[str, Any], validation: dict[str, Any] | None) -> Path:
    SESSION_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    report = {
        "version": VERSION,
        "started_epoch": started,
        "finished_epoch": time.time(),
        "exit_code": exit_code,
        "snapshot_dir": str(snapshot),
        "runtime_manifest": manifest,
        "job_validation": validation,
    }
    out = SESSION_ROOT / f"V41_3_Updated_Session_{stamp}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return out


def run_original() -> int:
    banner(f"{VERSION} - BENCHMARK LOCK")
    print("This launcher runs the ORIGINAL C:\\STL\\v41_production.py unchanged.")
    print("Frozen V41.2 registration/tone/projection and V41.3 xTool packaging remain intact.")
    print("No V42/V43/V44/V45 code is imported or substituted.\n")

    ok, test_report = self_test(verbose=True)
    if not ok:
        print("\nSELF-TEST FAILED. The benchmark runtime is incomplete; V41.3 was not started.")
        return 2

    snapshot, manifest = snapshot_runtime()
    print(f"\nRuntime snapshot: {snapshot}")
    print(f"Files locked      : {len(manifest['files'])}")

    started = time.time()
    entry = ROOT / "v41_production.py"
    banner("STARTING ORIGINAL V41.3 PRODUCTION")
    result = subprocess.run([str(PY310), str(entry)], cwd=str(ROOT))

    validation = None
    job = newest_v413_job(started)
    if job:
        try:
            validation = validate_job(job)
        except Exception as exc:
            validation = {"job": str(job), "passed": False, "error": repr(exc)}

    session = write_session_report(started, result.returncode, snapshot, manifest, validation)

    banner("V41.3 UPDATED BENCHMARK RESULT")
    print(f"Original pipeline exit code : {result.returncode}")
    print(f"Session report              : {session}")
    if validation is None:
        print("Benchmark config validation : no new V41.3 Job JSON found")
    elif validation.get("passed"):
        print("Benchmark config validation : PASS - frozen V41.3/V41.2 settings match")
    else:
        print("Benchmark config validation : WARNING - generated Job differs from frozen benchmark")
        for row in validation.get("checks", []):
            if not row.get("passed"):
                print(f"  {row['field']}: expected {row['expected']!r}, got {row['actual']!r}")

    # Preserve the original pipeline result as the primary result. Config drift is
    # reported loudly, but does not overwrite a successful production run.
    return int(result.returncode)


def main() -> int:
    ap = argparse.ArgumentParser(description="V41.3 updated benchmark-locked launcher")
    ap.add_argument("--self-test", action="store_true", help="verify benchmark runtime without running a model")
    args = ap.parse_args()

    if args.self_test:
        banner(f"{VERSION} SELF-TEST")
        ok, report = self_test(verbose=True)
        SESSION_ROOT.mkdir(parents=True, exist_ok=True)
        out = SESSION_ROOT / "LastSelfTest.json"
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nSELF-TEST: {'PASS' if ok else 'FAIL'}")
        print(f"Report   : {out}")
        return 0 if ok else 1

    return run_original()


if __name__ == "__main__":
    raise SystemExit(main())
