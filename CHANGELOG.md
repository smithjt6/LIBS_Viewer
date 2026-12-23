# Changelog

All notable changes to `libs_viewer` are documented here.

## [0.2.0] - 2026-12-23

First tagged public release of `libs_viewer`.

### Added
- **Core LIBS loading & acquisition model (`libs_viewer.libs.loading`)**:
  - `LIBSFile` and `LoadLIBSData` for Applied Spectra `.tdms` files (single file, folder/recursive,
    or CSV/XLSX manifests).
  - Full `acquisitions` table per stored spectrum (`location`, `shot`, `shots_summed`, stage
    positions, instrument parameters), `subset()`, `accumulate()`, `overview()`, and explicit
    `SettingsWarning` / `LayoutWarning` checks.
- **Study planning & temperature-series analysis (`plan`, `processing`, `metrics`, `lines`, `analysis`, `study`)**:
  - Explicit `study_plan` loading contract (manifest or file-name pattern; no silent guessing) and
    instrument-neutral draft-manifest helpers (`core.manifest`).
  - Per-shot scaling, saturation masking (`saturated_pixels`, `saturated_mask`, `saturation_summary`),
    and extensible continuum-removal registry (`BASELINES` / `@register_baseline` with `snip`,
    `airpls`, and `asls`).
  - Peak detection, fixed-window local-baseline line integration, NIST-backed line selection with
    interferent/blending/saturation screening, `R_direct` / `R_rel` ratio tables with `RatioWarning`,
    location/shot scatter, and one-call `run_study` with `save()` / `to_zip()` provenance output.
- **Local NIST Handbook database (`libs_viewer.nist`)**:
  - User-only builder (`libs-viewer nist build`) with polite raw-page caching in the per-user data
    folder (`core.paths`), plus read-only air-wavelength queries (`strong_lines`, `lines_near`,
    `elements`, `database_info`).
- **CLI (`libs-viewer`)**:
  - `libs-viewer analyze`, `libs-viewer paths`, `libs-viewer nist build`, and `libs-viewer nist status`.
- **Streamlit UI prototype (`src/ui/app.py`)**:
  - Multi-page Load, Inspect, and Study workflow with WebGL (`go.Scattergl`) interactive spectra,
    draft-manifest editing, NIST overlays, zoom preservation (`uirevision`), peak-preserving
    multi-shot thinning, and shared session caching (`ui_cache.py`).
- **Public repository infrastructure**:
  - MIT `LICENSE`, GitHub Actions `pytest` CI workflow, and offline test suite (synthetic `.tdms`
    files + cached NIST Handbook pages).

### Fixed
- Decoupled Inspect wavelength zoom (`wl_bounds`) from the Study recipe's selected NIST lines.
- Preserved interactive Plotly zoom across baseline/NIST/log control changes via `uirevision`.
- Prevented setuptools from packaging `src/ui` as a top-level `ui` namespace package.
- Fixed `inspect.py` baseline `number_input` fallback skipping parameter assignment.
