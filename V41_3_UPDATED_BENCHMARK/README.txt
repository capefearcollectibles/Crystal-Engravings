V41.3 UPDATED BENCHMARK
=======================

This package deliberately goes BACK to the proven V41.3 production architecture.
It does not replace the V41.2/V41.3 processing stages with V42/V43/V44/V45 logic.

WHAT IT DOES
------------
1. Verifies the original V41.3 runtime is present under C:\STL.
2. Verifies Python 3.10, Blender, numpy, Pillow and OpenCV.
3. Snapshots all V41/V41.3 runtime scripts and hashes them before every production run.
4. Launches C:\STL\v41_production.py unchanged.
5. Finds the new V41.3 Job JSON and compares its key settings to the known-good benchmark.
6. Writes a reproducibility/session report under:
   C:\STL\V41_3_UPDATED_BENCHMARK\Sessions

BENCHMARK PROCESSING LEFT UNCHANGED
-----------------------------------
- V41.2 registration mode and front probing
- V41.2 tonal architecture
- medium sigma 12 / broad sigma 48
- medium-detail weight 0.35 / clip 0.05
- dead zone 0.12 / power 1.20 / final smooth sigma 3
- V41 projection texture size 4096
- front-facing reject 0.08 / full 0.22
- CUDA projection attempt
- dark gain 32 / light gain 16
- native xTool V30 packaging
- no Zip64
- frozen V41.2 enforcement

REQUIRED EXISTING FILES IN C:\STL
---------------------------------
v41_production.py
blender_worker_selective_reduce_local_v32_4.py
blender_worker_local_texture_v32_4.py
blender_v41_front.py
blender_v41_project_tone.py
blender_v41_preview.py
xtool_packager_v30_native.py

HOW TO RUN
----------
1. Extract V41_3_UPDATED_BENCHMARK anywhere.
2. Run SELF_TEST_V41_3_UPDATED.bat first.
3. If it passes, run RUN_V41_3_UPDATED.bat.

IMPORTANT
---------
This package is intentionally conservative. It does not add a new complex-model
architecture. The immediate goal is to return to the known-good V41.3 benchmark
and establish a clean, reproducible baseline before changing one component at a time.
