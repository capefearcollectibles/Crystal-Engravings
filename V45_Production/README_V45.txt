V45 UV-FIRST SUBSURFACE ENGRAVING PIPELINE
===========================================

INSTALL
1. Copy/extract the V45_Production folder under C:\STL\V45_Production
2. Double-click INSTALL_V45.bat
3. Run SELF_TEST_V45.bat

RUN
Double-click RUN_V45_PRODUCTION.bat

The launcher scans C:\STL for .STL and .OBJ models and C:\STL\References for images.

MODES
- DIRECT_TEXTURED_ASSET: OBJ + valid UV + MTL + texture. Preserves source UV indices and geometry.
- STL_RECONSTRUCTION: freezes imported STL geometry, creates UVs on that exact mesh, produces a 12-view turntable diagnostic, builds an engraving texture, and packages an xTool .xs.

V45 RULES
- no post-UV remesh
- no post-UV decimation
- no vertex/face colors as tonal signal
- texture stays UV-sampled
- Heracles-calibrated grayscale envelope
- native xTool INNER_THREE_D / dot_cloud packaging
- official K9 material id 3849
- hasSimplifiedModel=false
- no Zip64

IMPORTANT V45.0 LIMITATION
The current STL reconstruction path intentionally uses a conservative broad-tone reference texture rather than pretending that an unrestricted silhouette-only camera solve is reliable. The generated Turntable_12_View.png is included so the correct front azimuth can be identified. The next projection milestone will use that fixed orientation for true occlusion-aware reference projection.

OUTPUT
Each run writes to:
  <model folder>\V45_Production\YYYYMMDD_HHMMSS\

Primary outputs:
- *_V45.xs
- *_FrozenProduction_UV.obj
- *_V45_EngravingTexture.png
- V45_Production_Report.json
- Turntable_12_View.png (STL mode)
