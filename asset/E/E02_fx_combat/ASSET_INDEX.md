# E02_fx_combat

Active `polish-r02` combat VFX generated with Codex CLI (`gpt-6.2-sol`, `medium`) built-in GPT Image:

- Raw sheets: [impact_raw.png](sheet/gpt_image_r02/impact_raw.png), [dust_raw.png](sheet/gpt_image_r02/dust_raw.png) ([notes](sheet/gpt_image_r02/README.md))
- Runtime maps (48x48 `base`, `normal`, `emissive`): [manifest.json](2D/polish-r02/manifest.json)
- Runtime shading: preloaded in `polish_art.py` and rendered in `combat_juice.py` via shared linear double-precision composition (CPU + D3D11 GPU) with 2.5D point-light shading, dual-lobe Gaussian emissive bloom, kind-specific linear color grading, radial chromatic dispersion, and filmic highlight rolloff.
- Inactive `polish-r01` and `sheet/gpt_image_20261202` archived and SHA-256 verified in [E02_polish_r01_20261202.7z](document/versions/E02_polish_r01_20261202.7z) ([receipt](document/versions/E02_polish_r01_20261202.verified.json)).
