# LIBS Viewer — Commit-Sized Work Chunks

Companion checklist to `PLAN_API_TS_ASD.md`, broken into small, reviewable, commit-sized chunks
mapped to the 5 overarching phases.

> **Profiling habit**: As each chunk adds a new heavy stage or hot path (e.g., `JobRunner`,
> binary Float32 API serialization, NIST ASD queries, ICP-MS loaders), add a timing hook to
> `scripts/profile_pipeline.py` so Chunk 5.3's performance audit has a complete end-to-end picture.

---

## Phase 1 — Hygiene Finish & Tag `v0.2.0`
*Branch: `refactor-hygiene` -> merge to `main` -> tag `v0.2.0`*

- [x] **Chunk 1.1 — Public repo hygiene & Streamlit perf/bug pass** *(committed `9eaf347`)*
  - Added MIT `LICENSE`, GitHub Actions CI, cleaned `CLAUDE.md`/`README.md`/`processing.py`,
    removed empty legacy test files, and fixed all 8 Inspect/Study bugs & caching bottlenecks.
- [x] **Chunk 1.2 — `CHANGELOG.md`, release checks & tag `v0.2.0`** *(committed `ac741b4`, merged `73e7a0d`, tagged `v0.2.0`)*
  - [x] Add `CHANGELOG.md` covering `v0.2.0`.
  - [x] CI runs on Linux **and Windows** (Python 3.11 + 3.12); `plotly` moved into the `[dev]` extra
    (needed by `tests/test_ui_figures.py`); `.gitattributes` pins LF line endings and marks binaries.
  - [x] `CLAUDE.md` points at `docs/plan/`, describes `src/ui/`, and adds FastAPI to the import rule.
  - [x] Move this plan out of the ignored `old_scratch_work/` into tracked `docs/plan/`.
  - [x] `README.md`: say the Streamlit UI runs from a clone (`pip install -e ".[ui]"` +
    `streamlit run src/ui/app.py`) because `pip install git+...` ships only the library + CLI.
  - [x] `README.md`: replace the old Phase 1–6 roadmap with a short summary linking to
    `docs/plan/`, so the two numbering schemes don't conflict.
  - [x] Verify clean package build/editable install + `pytest` passing + `examples/` sanity check.
  - [x] Merge `refactor-hygiene` into `main`, tag `v0.2.0`, and publish GitHub Release.
  - *Done when*: CI is green on `main` and `v0.2.0` tag is pushed.

---

## Phase 2 — Refactor Into Internal APIs
*Branch: `feat/internal-api`*

- [x] **Chunk 2.1 — Library extraction & typed `Recipe` (`schema_version = 1`)** *(committed `94d9c86`, hardened `b610bc5`)*
  - Move remaining UI selection logic (`Mean` / `Locations` / `Single shot`, file summary, optional
    peak-preserving thinning) into `libs_viewer/libs/`.
  - Add `pydantic>=2` to core dependencies in `pyproject.toml`; define versioned `Recipe` model
    matching `StudyResult.settings` / `settings.json`.
  - Adopt `Recipe` in `run_study` and Streamlit (`inspect.py` / `study.py`).
  - **Backward compatibility**: a `settings.json` without `schema_version` (every `v0.2.0` study)
    loads as version 0 and is migrated to `Recipe` v1. `run_study`'s current keyword arguments
    (`baseline=`, `baseline_params=`, `lines=`, `ref=`, ...) keep working alongside `recipe=`;
    deprecate them with a warning instead of removing them.
  - *Done when*: `pytest` passes (including `Recipe` <-> `settings.json` round-trip tests and
    loading a `v0.2.0` `settings.json` fixture), `examples/*.ipynb` still run unchanged, and
    Streamlit works unchanged.

- [x] **Chunk 2.2 — Bounded `SessionStore`, `core/tools.py`, & cancellable studies**
  - Add `libs_viewer/core/session.py` (LRU-bounded dataset/study store + explicit unload). Each
    entry carries an instrument tag (`kind: 'libs' | 'icpms'`) so ICP-MS datasets (Chunk 4.2 and
    later) fit without redesigning the store.
  - Add `libs_viewer/core/tools.py` (Tier 0–3 registry with Pydantic I/O schemas; respects
    `CLAUDE.md` import rule — zero FastAPI/MCP imports in `core`, `nist`, or `libs`).
  - Add `StudyCancelled` exception + cancellation flag check inside `run_study`'s progress hook and
    a `ThreadPoolExecutor`-backed local job runner (`libs_viewer/core/jobs.py`).
  - *Done when*: unit tests pass for LRU eviction, explicit unload, `kind` tagging, tier filtering
    (0–2 vs 3), and mid-study cancellation.

- [x] **Chunk 2.3 — FastAPI skeleton, loopback security & `/api/nist` routes**
  - Create `libs_viewer/api/` (`[api]` extra in `pyproject.toml`).
  - Enforce required per-launch `X-Session-Token`, strict `Host` header check (`127.0.0.1:<port>` /
    `localhost:<port>`), and **no CORS**.
  - Implement `/api/core/status`, `/api/core/jobs/{job_id}` (status + cancel + NDJSON events), and
    `/api/nist/...` (`status`, `elements`, `lines`, Tier-3 `build` background job with
    `source: 'handbook' | 'asd'`, returning `501` for `asd` until the ASD builder lands in
    Chunk 5.3).
  - **Memory boundary**: background job wrappers store heavy outputs in `SessionStore` inside the
    worker and return only lightweight handles/summaries (e.g. `{'study_id': sid}` or NIST build
    counts), keeping `JobRunner` history out of the RAM budget.
  - *Done when*: FastAPI `TestClient` suite verifies auth/host rejection and NIST routes against
    offline fixtures.

- [x] **Chunk 2.4 — `/api/libs/...` routes, binary Float32 arrays & OpenAPI export**
  - Implement dataset load/unload (`/api/libs/datasets`), draft-manifest pattern fill,
    `/api/libs/baselines`, binary `Float32` spectrum & cached plain-`def` baseline endpoints,
    background `run_study` with streamed progress (`fetch` + `X-Session-Token`; worker stores
    `StudyResult` in `SessionStore` and returns only `{'study_id': ...}`), and `.zip` export.
  - Add script to dump OpenAPI JSON for `openapi-typescript`.
  - *Done when*: `TestClient` covers Load -> Inspect -> Baseline -> Study -> Cancel -> Export on
    synthetic `.tdms` files.

- [x] **Chunk 2.5 — Bind `core/tools.py` registry across NIST & LIBS**
  - Register all Tier 0–2 tools (NIST read-only lookups, LIBS dataset/file inspection, baselines,
    studies, exports) and Tier 3 user-only tools (`nist.build`) in `core/tools.py` with Pydantic
    I/O schemas, so FastAPI and the future MCP server share one registered tool surface.
  - *Done when*: Registry tests verify every tool's schema, Tier 0–2 vs Tier 3 isolation
    (`mcp_tools()` never includes Tier 3), and end-to-end invocation against synthetic fixtures.

---

## Phase 3 — TypeScript Frontend & Clickable `.exe` Launcher
*Branch: `feat/ts-desktop-app`*

- [x] **Chunk 3.1 — Frontend scaffold, generated TS types & Load page**
  - Scaffold `frontend/` (Vite + React + TypeScript) + `openapi-typescript` generated types +
    typed API client (`X-Session-Token`, `Float32Array` binary decoding, streamed progress).
  - Build top-level app shell (with instrument switcher: `LIBS` active, `ICP-MS (Planned)` stub)
    and the **Load** page (`overview()`, warnings, unload button).
  - **Frontend CI** (`.github/workflows/frontend.yml`): `npm ci`, `npm run build`, `tsc --noEmit`,
    plus a **type-drift check**: regenerate the OpenAPI JSON + `openapi-typescript` types and fail
    on `git diff --exit-code`, so the TS types can't silently fall behind the API.
  - *Done when*: Dev proxy loads a `.tdms` file, folder, or manifest cleanly, and frontend CI is
    green.

- [x] **Chunk 3.2 — TypeScript Inspect page (`Plotly.js scattergl`)**
  - File switcher, `Mean` / `Locations` / `Single shot` views, debounced baseline controls driven
    by `/api/libs/baselines`, saturation shading, instant client-side zoom/pan/log toggle,
    client-side NIST overlay filtering (zoom-independent `Recipe`), collapsible raw table, and
    draft manifest editor + CSV download.
  - *Done when*: Inspect reaches full feature parity with Streamlit at 60 fps.

- [x] **Chunk 3.3 — TypeScript Study, NIST & Settings pages**
  - Study runner using `Recipe`, live progress bar + Cancel button, `Plotly.js` ratio / baseline /
    measured-line plots, all 5 tables (`R_rel`, `R_direct`, `Areas`, `Scatter`, `Lines used`),
    notes/skipped-line banners, and `.zip` export.
  - Settings & NIST pages: DB paths/status, Tier-3 `nist build` progress, and interactive
    18-column Periodic Table + NIST atomic data & strong-line browser.
  - *Done when*: Every item in the Parity Checklist (`PLAN_API_TS_ASD.md` §7) passes.

- [x] **Chunk 3.4 — `pywebview` desktop launcher, bundled frontend, custom icon & `.exe` spike**
  - Add `libs-viewer app` CLI entrypoint spawning FastAPI on `127.0.0.1:<free_port>`, injecting
    `X-Session-Token`, and opening a native Windows WebView2 window with native file/folder dialogs.
  - Bundle built `frontend/dist` inside `libs_viewer` so `pip install` never requires Node.
  - Custom app icon (`icon.ico` / `icon.png` / favicons), frameless dark PyInstaller splash screen
    (`splash.png` + live `pyi_splash` startup status), and working `packaging/libs_viewer.spec` +
    `scripts/build_exe.py` producing `dist/LIBS_Viewer/LIBS_Viewer.exe` (resolved Conda `Library\bin`
    DLL precedence and Tcl braced font quoting).
  - *Done when*: `libs-viewer app` and the frozen `LIBS_Viewer.exe` both launch cleanly end-to-end.

- [ ] **Chunk 3.5 — UI/UX Polish Pass, Windows Installer (`Setup.exe`), GitHub Actions CI & Retire Streamlit**
  - Complete the **Discovered UI Bugs & Polish Backlog** below (maximized launch + 1440p scaling,
    full-width plots, Plotly double-click reset, visual/layout polish, line-selection transparency).
  - Build a clickable **Windows Installer (`LIBS_Viewer-Setup.exe`)** using Inno Setup so end users
    download one installer from GitHub Releases and choose install folder, Desktop/Start Menu
    shortcuts, and optional components (per-user install, no admin privileges required).
  - Add a Windows GitHub Actions workflow building both the portable `.zip` and `LIBS_Viewer-Setup.exe`
    artifacts (verifying `freeze_support()`, WebView2, and `%LOCALAPPDATA%` NIST DB paths).
  - After lab smoke test confirms full parity, retire `src/ui/`.
  - *Done when*: A fresh Windows machine without conda/Node can download `LIBS_Viewer-Setup.exe` from
    GitHub, install with their chosen options, launch maximized, and run a complete LIBS study.

### Discovered UI Bugs & Polish Backlog (fix in Chunk 3.5 before retiring Streamlit / `v0.3.0`)
- [ ] **Launch maximized by default + 1440p / HiDPI scaling polish** (`webview.create_window(..., maximized=True)` in `launcher.py`, plus responsive typography/spacing & overall visual elevation so the app feels crisp and spacious on 1440p/4K monitors).
- [ ] **Plotly double-click does not reset/autoscale the graph** (`SpectrumPlot.tsx` / `RatioPlot.tsx` — check explicit `xaxis.range` + `uirevision` interaction so double-clicking cleanly resets to full range / autoscale).
- [ ] **Full-width / responsive plots & layout** (remove narrow max-width cap on plot pages so spectra & study figures expand smoothly across widescreen / fullscreen monitors).
- [ ] **Inspect & Study UI/UX clarity pass** (reorganize controls into a desktop sidebar + full-width canvas so the spectrum stays front-and-center with zero scrolling, add **Split (Raw + Corrected)** vs **Corrected only** view with NIST markers on the corrected spectrum too, and make the Inspect -> Study flow intuitive).
- [ ] **Transparent line detection & selection explanations** (clearly show *which* emission lines were chosen, *which* were rejected/skipped, and *why* — interferents, saturation, low SNR, or out-of-range — and support weighting/ranking by NIST transition probabilities $A_{ki}$ / Boltzmann expected strength once ASD lands).
- [ ] **Future high-priority spectroscopy feature — Blank matrix background & multi-file corrected comparison** (designate a blank matrix `.tdms` file/shot as a physical background spectrum to subtract from or overlay against sample shots, and compare baseline-corrected spectra across multiple files side-by-side in Inspect).

---

## Phase 4 — Chunked Documentation (LIBS + ICP-MS Placeholders)
*Branch: `docs/chunked-guides`*

- [ ] **Chunk 4.1 — LIBS chunked Markdown guides (`src/libs_viewer/docs/libs/`)**
  - Write focused, self-contained Markdown chunks:
    - `loading_and_manifests.md`
    - `spectra_and_saturation.md`
    - `baselines_and_metrics.md`
    - `nist_handbook_and_asd.md`
    - `study_recipes_and_provenance.md`
  - Expose via `GET /api/core/docs` & `GET /api/core/docs/{topic}` and wire a Help drawer into the
    TypeScript UI (the exact same chunks later power MCP Resources + `get_guide`).
  - **Revise `examples/`**: update the example notebooks (`examples/loading_data.ipynb`,
    `examples/quick_study.ipynb`, `examples/end_to_end_temp_study.ipynb`) and sample manifests so
    they match the current `LIBSRecipe` / internal API patterns and link cleanly to the new docs.
  - *Done when*: All chunks render in the UI Help drawer, pass a doc-index test, and `examples/`
    are updated and verified.

- [ ] **Chunk 4.2 — ICP-MS placeholders & roadmap docs**
  - Add `src/libs_viewer/docs/icpms/overview_roadmap.md` (Agilent 7000 `.xlsx` format contract,
    isotope tables, internal standard & drift correction plan).
  - Add `src/libs_viewer/icpms/__init__.py` stub and reserve `/api/icpms` namespace cleanly.
  - *Done when*: Both docs and package layout reflect the LIBS + ICP-MS structure with clear
    boundaries.

---

## Phase 5 — Refactor Pass, Version Tag (`v0.3.0`), Rename Check & Next Milestones
*Branch: `main`*

- [ ] **Chunk 5.1 — Codebase consolidation & structure refactor** *(sub-branch `refactor/cleanup` off `feats`)*
  - Review module boundaries across `core/`, `libs/`, `nist/`, `api/`, and `frontend/` to clean up
    scattered helpers, tighten public exports (`__init__.py`), remove dead code, and make imports
    and responsibilities consistent before locking in `v0.3.0` and MCP.
  - Keep frontend CSS tokens/theming clean and modular so ICP-MS styling can be customized hands-on
    on its own theme/tab once the ICP-MS section lands.
  - *Done when*: Module layout is cohesive, no circular/boundary-violating imports exist, and the
    full test suite + frontend build stay green.

- [ ] **Chunk 5.2 — Rename decision, release audit & tag `v0.3.0`**
  - Finalize any repo / package / server rename **before** MCP ships (so user MCP configs stay
    stable).
  - Run full test suite + Windows `.exe` smoke test, update `README.md` & `CHANGELOG.md`, bump
    `__version__ = '0.3.0'`, tag `v0.3.0`, and attach the `.exe` release bundle on GitHub.
  - *Done when*: `v0.3.0` is live on GitHub with downloadable Windows launcher.

- [ ] **Chunk 5.3 — Next-milestone check-in (Post-`v0.3.0`)**
  - Choose next branch from the independent follow-ons:
    1. **MCP Server** (`libs_viewer/mcp/`, Tiers 0–2 + chunked doc resources). Sanitize/relativize
       file paths in returned errors at the MCP boundary (against the configured data/output roots)
       so absolute host paths aren't leaked to LLMs while local UI errors stay detailed.
    2. **NIST ASD** (`nist_asd.sqlite` + SQLite `ATTACH` + Boltzmann-weighted interferents + levels).
       Building it is Tier 3: reuse the Chunk 2.2 job runner and the existing `/api/nist/build`
       route (e.g. a `source=asd` option) and `libs-viewer nist build`, rather than adding a second
       build path. Not exposed to MCP.
    3. **Auto-peak finding & labeling / autorun study** (`scipy.signal.find_peaks` matched against
       local NIST Handbook / ASD lines with wavelength tolerance + expected intensity ranking to
       auto-identify unknown peaks and seed a Study).
    4. **Baseline Benchmark** (synthetic + real sweep; old README roadmap Phase 4)
    5. **ICP-MS (Agilent 7000)** (loader + analysis + UI tab; old README roadmap Phase 6)
    6. **Optional Performance Audit — Rust / C Hotspots (Next Release)**: review accumulated timings
       from `scripts/profile_pipeline.py` (and `py-spy` / `--cprofile` on real `.tdms` workloads:
       file parsing, baseline fits, peak-window integration, `thin_minmax`, binary API encoding,
       `run_study` scatter) to see whether any Python-side bottlenecks would genuinely benefit from
       a Rust (`PyO3`/`maturin`) or C extension vs. vectorization / existing NumPy & SciPy C loops,
       while weighing Windows `.exe` / wheel packaging complexity.
