# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Installable Python package `libs_viewer` for loading, processing and comparing LIBS spectra from
**Applied Spectra `.tdms` files only**, with a local NIST Handbook line database. [README.md](README.md)
holds the CONOPS (actors, operating principles, loading contract, tool access tiers) and the
phased roadmap; read it before adding features. A Streamlit prototype UI lives in `src/ui/`; it
will be replaced by a TypeScript front end over a local FastAPI API, which a later MCP server shares.
ICP-MS (Agilent 7000) comes after. The architecture plan and commit-sized work chunks are in
[docs/plan/](docs/plan/): check `WORK_CHUNKS.md` for the current chunk before starting new work.

## Environment and commands

- Conda env `libs_viewer` (Python 3.11+ / 3.12), installed editable (`pip install -e ".[dev]"`).
  An older base conda Python (e.g. numpy 1.x, no pybaselines) will not work.
- Tests: `python -m pytest` from the repo root (no network; NIST tests build from `tests/fixtures/nist`).
- CLI: `libs-viewer analyze | paths | nist status | nist build` (`Scripts\libs-viewer.exe` in the env).
- Profiling: `python scripts/profile_pipeline.py <data folder>` times load, session store and
  (with `--study --manifest`) `run_study`; `--cprofile` lists the slowest functions. For flame
  graphs use py-spy (a `dev` extra): `py-spy record -o profile.svg -- python scripts/profile_pipeline.py <folder> --repeat 5`.
  Profile before optimising, keep timings out of the pytest suite (too noisy), and keep profiling
  scripts in `scripts/`, not in the installed package.
- `data/` (real `.tdms` files) is gitignored and may be empty; tests use synthetic files from
  [tests/conftest.py](tests/conftest.py).

## Layout

- [src/libs_viewer/libs/](src/libs_viewer/libs/): `loading` (LIBSFile, LoadLIBSData),
  `plan` (read_manifest, study_plan, temperature_from_name), `processing` (per-shot scaling, baseline registry `BASELINES` / `register_baseline`, saturation), `metrics` (total / line areas),
  `lines` (NIST line selection), `analysis` (analyze_sample, ratio tables), `study` (run_study: the
  whole pipeline in one call, mirrored step by step in examples/end_to_end_temp_study.ipynb),
  `plotting` (returns Figure).
  `libs/__init__` re-exports everything except plotting.
- [src/libs_viewer/nist/](src/libs_viewer/nist/): `build` (Handbook scraper/parsers, user-only),
  `query` (read-only lookups; wavelengths stored in Å as published (vacuum below 200 nm),
  returned as **air** wavelengths in nm, what the spectrometer measures).
- [src/libs_viewer/core/paths.py](src/libs_viewer/core/paths.py): per-user data folder
  (`%LOCALAPPDATA%\libs_viewer`, override `LIBS_VIEWER_DATA`) holding the NIST DB and page cache.
- [src/ui/](src/ui/): Streamlit prototype (`streamlit run src/ui/app.py`), not part of the installed
  package. `app_pages/` (Load, Inspect, Study, NIST Tables, Settings), `study_figures.py` (plotly
  figures, tested in `tests/test_ui_figures.py`), `ui_cache.py` (shared `st.cache_data` helpers:
  heavy args take a leading underscore and the cache key must name the dataset, file and series).
  The user writes the UI pages; guide rather than rewrite them unless asked.
- [docs/plan/](docs/plan/): `PLAN_API_TS_ASD.md` (API, TypeScript UI, NIST ASD, MCP, versioning)
  and `WORK_CHUNKS.md` (ordered, commit-sized checklist).
- [scripts/profile_pipeline.py](scripts/profile_pipeline.py): dev profiling script timing real
  `.tdms` loading, inspection, baselines, `SessionStore`, and studies (not part of the package).
- A legacy `nist_handbook.sqlite` / `nist_cache/` may still sit in the repo root (gitignored).

## Data model

- One `.tdms` file stores spectra in channels `Grid Location # L-S` (location L, shot S).
  Accumulate = 1: each spectrum is N summed shots at one location. Accumulate = 0: each is one
  shot, N per location. Files can mix both.
- `LIBSFile.acquisitions` has one row per stored spectrum (`location`, `shot`, `shots_summed`,
  positions, every parameter). Per-shot scaling divides by `shots_summed`. Select spectra with
  `f.subset(columns=, locations=)` rather than passing column lists into functions;
  `f.accumulate()` sums each location's spectra. Loader problems raise `SettingsWarning` /
  `LayoutWarning` (both UserWarning); `ratio_tables` raises `RatioWarning`; `run_study` turns
  layout and ratio warnings into `notes`.
- Words: *spectrum/column* = one stored spectrum, *location* = grid location, *shot* = laser shot.
  Never call a column a "grid location".

## Rules

- Raw `.tdms` files are read-only. Never write, move or delete them.
- Analysis code returns data (arrays/DataFrames); plotting returns a `matplotlib.figure.Figure`
  built without pyplot. No `plt.show()`, no print-only functions.
- Nothing in `core`, `nist` or the analysis modules imports matplotlib, Streamlit, FastAPI or MCP.
  Pydantic is allowed there. FastAPI and MCP code go in their own subpackages (`libs_viewer/api/`,
  `libs_viewer/mcp/`) behind optional extras.
- Profiling and tracing are wanted: slow paths (loading, baselines, study runs, the session
  store) should be measurable. For tracing, use the stdlib `logging` module (a module-level
  `logging.getLogger(__name__)`, no `print`) at stage boundaries such as load, study start/end
  and store evictions, so the API and MCP server can trace a request through the core. Use
  `tracemalloc` when checking memory against the session store's `max_bytes`. Never log raw
  spectra or full file contents, and don't add tracing dependencies to `core` or the
  analysis modules without asking.
- Tier 3 (user-only) actions, such as building the NIST DB, must never be exposed as LLM/MCP tools.
- Study-level loading must be explicit (manifest CSV or file-name pattern), raising if neither is
  given. Don't add filename guessing.
- Keep the NIST parsers' behaviour pinned by `tests/test_nist.py`; validate parser changes across
  all 99 elements (Ek − Ei = 1/λ_vac for persistent lines), not just Ce/Gd.
- Keep [scripts/profile_pipeline.py](scripts/profile_pipeline.py) up to date as new pipeline
  stages, hot paths, or heavy operations are added (e.g., job runner, binary API encoding, NIST
  ASD queries, ICP-MS loading) so future optimization decisions are backed by real timings.
