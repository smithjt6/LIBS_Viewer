# LIBS Viewer — Architecture Plan: API, TypeScript UI, NIST ASD, MCP & Versioning

Saved working notes for evolving `libs_viewer` from a single-user Streamlit prototype into a fast,
local-first desktop application + MCP tool suite that supports **LIBS first** and **ICP-MS (Agilent 7000)** next.

---

## 1. Guiding Principles & Local Security

1. **Local-only internal API (locked down against browser attacks)**:
   - The FastAPI server runs strictly on `127.0.0.1:<ephemeral-port>` (never exposed to the
     network). Loopback binding alone does **not** stop other open browser tabs from hitting
     `localhost:<port>` or reading responses via DNS rebinding — which matters because we expose
     local filesystem browsing and Tier 3 (`nist build`) routes.
   - **Three mandatory guards**:
     1. **Required per-launch session token**: generated randomly at startup, injected into the
        frontend by `pywebview` (and required in `X-Session-Token` on every `/api/*` request,
        including streamed progress via `fetch` rather than `EventSource` so tokens never appear
        in query strings).
     2. **Strict `Host` header validation**: reject any request whose `Host` is not the exact
        bound `127.0.0.1:<port>` (or `localhost:<port>`).
     3. **No CORS**: same-origin static serving in production (Vite dev proxy only during local dev).
2. **Keep the API thin ("one code path")**:
   - FastAPI calls `libs_viewer`; the MCP server later calls the **exact same** library/registry
     functions.
   - Any logic currently living in Streamlit UI code — e.g., selecting spectra (`Mean` / `Locations` /
     `Single shot`), assembling a `Recipe`, or summarizing a file — moves into `libs_viewer` as
     typed, JSON-in/JSON-out functions first (so Streamlit benefits immediately too).
3. **Import boundary (`CLAUDE.md` rule)**:
   - `pydantic>=2` in `core/` (for `Recipe` and `core/tools.py` schemas) is fine.
   - FastAPI (`libs_viewer/api/`) and MCP (`libs_viewer/mcp/`) stay in their own subpackages and
     optional extras (`[api]`, `[mcp]`). Nothing in `core`, `nist`, or `libs` imports matplotlib,
     Streamlit, FastAPI, or MCP.
4. **Tier 3 boundary stays strict**:
   - Tiers 0–2 (`Look`, `Analyse`, `Report`) are registered in `core/tools.py` and shared by FastAPI
     (UI) and MCP (LLM).
   - Tier 3 (`User only`: building/rebuilding NIST databases, managing page caches, baseline
     benchmarks, project defaults) is **FastAPI / CLI only** — never registered as an MCP tool.
5. **UI and MCP do NOT share live sessions**:
   - MCP over stdio runs in its own process, so UI `dataset_id` handles mean nothing to it.
   - Handoff between UI, notebooks, CLI, and MCP happens cleanly through **files on disk**:
     `settings.json` (typed `Recipe`), `plan.csv`, and study output folders.
6. **Keep Streamlit working until parity**: Do not retire `src/ui/` until the TypeScript frontend
   passes the explicit Parity Checklist (Section 7).

---

## 2. Data Flow, Concurrency & Memory

### Bounded `SessionStore` on the server; browser uses IDs
- `core/session.py` (`SessionStore`) holds loaded datasets (`dataset_id` -> `LoadLIBSData`, later
  `LoadICPMSData`) and finished studies (`study_id` -> `StudyResult`).
- **Memory limit**: Datasets with many shots can reach hundreds of MB. Bound the store with an
  **LRU eviction policy** (by entry count and/or estimated byte size) plus an explicit
  `DELETE /api/libs/datasets/{id}` unload endpoint so long sessions don't grow unbounded.
- **Keep `JobRunner` out of the RAM budget**: Background job workers store heavy results (e.g.
  `StudyResult`) in `SessionStore` and return only lightweight handles/summaries (`{'study_id': ...}`),
  so `JobRunner` history never holds large objects alive outside `SessionStore`'s byte limit.
- Load returns `dataset_id`, `overview`, and `warnings`.
- **Binary transfer for arrays**: Send spectrum/baseline/corrected arrays as binary (`Float32` via
  `application/octet-stream` or Apache Arrow), **not** JSON float lists (~10× smaller, sub-ms
  parsing via `new Float32Array(buf)`).

### Do cheap work in the browser; heavy math off the event loop
- **Client-side (60 fps, zero server round-trips)**:
  - Zooming, panning, linear/log intensity toggle, wavelength cropping, hover inspection.
  - NIST line overlays: lines for one element are small — fetch once per element, then filter by
    wavelength range / ion stage / intensity, toggle, and label entirely in TypeScript.
- **Server-side (debounced, cached, non-blocking)**:
  - `.tdms` loading, baseline fitting (SNIP / airPLS / AsLS / ...), saturation masks, `run_study`.
  - **Do not block FastAPI's asyncio event loop**: make CPU-bound routes plain `def` (so FastAPI
    runs them in its thread pool — `numpy`/`scipy`/`pybaselines` release the GIL during core
    solves), and run `run_study` in a background worker (`ThreadPoolExecutor` is cleanest on
    Windows + PyInstaller, avoiding `spawn` pickle/startup overhead; process pool optional later).
  - **Cancellable studies**: pass a `cancel_event` checked inside `run_study`'s `progress` callback
    that raises `StudyCancelled`, stopping a long study cleanly when the user clicks Cancel.
  - Debounce baseline sliders (~150 ms) and cache on the server keyed by
    `(dataset_id, file_key, selection, method, settings)`.

### Typed `Recipe` schema + generated TypeScript types
- Define a Pydantic `Recipe` model in Python with an explicit **`schema_version: int = 1`**
  (aligned with `StudyResult.settings` / `settings.json`) so older saved studies can be migrated or
  loaded cleanly later.
- **Generate TS types automatically** from FastAPI's OpenAPI schema via `openapi-typescript` — never
  hand-maintain a duplicate TypeScript copy that will drift.
- One schema drives: Inspect -> Study handoff, `settings.json` reproducibility, and MCP `run_study`.

### Plotting library choice
- **Plotly.js (`scattergl`)** *(selected first)*: Fastest port from existing Plotly figures,
  built-in scientific zoom/pan/export toolbar, smooth WebGL performance for 12k–250k points.
- **uPlot** *(fallback/future option)*: Ultra-lightweight `<canvas>` renderer if even faster
  multi-shot rendering is desired later (requires custom code for vertical NIST annotations).

---

## 3. Standalone Desktop Launcher & Packaging

- **Desktop shell (`pywebview` on Windows WebView2)** *(selected first)*:
  - Pure Python entrypoint (`libs-viewer app`) starts FastAPI on `127.0.0.1:<free_port>`, injects
    the random session token into the WebView, and opens a native Windows WebView2 window.
  - Native Windows file/folder dialogs via `pywebview` (no `tkinter` subprocess hack; a
    token-protected browse endpoint can exist if browser-tab dev mode needs it).
  - Clean future upgrade path to **Tauri v2** if a smaller `.msi` installer / auto-updater is
    needed later (same React/TS frontend and FastAPI backend).
- **Ship built frontend inside the Python package**:
  - Compile the TypeScript app (`frontend/dist`) and bundle the static assets inside `libs_viewer`
    so users only need `pip install` (or a bundled `.exe`) and **never need Node**.

---

## 4. Internal API Surface (Planned)

Namespaced cleanly so `core` stays strictly instrument-agnostic (LIBS + ICP-MS) while optical line
databases live under `/api/nist`:

- **Core (`/api/core/...`)** *(instrument-agnostic)*:
  - `GET /api/core/status` — data paths, app version, active session memory usage
  - `GET /api/core/docs` & `GET /api/core/docs/{topic}` — chunked Markdown guides (shared with MCP)
  - `GET /api/core/jobs/{job_id}` & `DELETE /api/core/jobs/{job_id}` — background job status/cancel
- **NIST (`/api/nist/...`)** *(optical spectroscopy; not under `core` because ICP-MS uses isotopes)*:
  - `GET /api/nist/status` — Handbook DB & ASD DB status/counts
  - `GET /api/nist/elements` — available elements
  - `GET /api/nist/lines?element=Ce&source=handbook|asd` — full element line list (filtered client-side)
  - `POST /api/nist/build` *(Tier 3, UI-only, background job + streamed progress)* — build/update local DBs
- **LIBS (`/api/libs/...`)**:
  - `POST /api/libs/datasets` — load file / folder / manifest -> `dataset_id`, `overview`, `warnings`
  - `DELETE /api/libs/datasets/{id}` — explicit unload to free memory
  - `POST /api/libs/datasets/{id}/draft-manifest/fill` — pattern prefill via `guess_labels`
  - `GET /api/libs/datasets/{id}/files/{key}/spectrum` — binary Float32/Arrow arrays + saturation ranges
  - `GET /api/libs/baselines` — `BASELINES` metadata + parameter schemas
  - `POST /api/libs/datasets/{id}/files/{key}/baseline` — cached continuum fit (plain `def`, binary response)
  - `POST /api/libs/studies` *(background job + cancel + progress stream)* — `run_study` taking typed `Recipe`
  - `GET /api/libs/studies/{id}/export.zip` — `StudyResult.to_zip()`
- **ICP-MS (`/api/icpms/...`)** *(Roadmap Phase 6)*:
  - Agilent 7000 `.xlsx` loader, isotope/mass tables, calibration/drift checks, shared
    `SessionStore` + `manifest.py` + provenance envelope.

---

## 5. NIST ASD (Atomic Spectra Database) On-Disk DB Plan

Extend local spectroscopy data beyond the NIST Handbook Tables 1–7 with a **separate** SQLite file
for **NIST ASD**:

- **Separate file (`nist_asd.sqlite`)**:
  - Lives beside `nist_handbook.sqlite` in `core.paths.data_dir()`.
  - Building, deleting, or versioning ASD never touches or risks breaking the Handbook DB or
    `tests/test_nist.py`.
  - The query layer can join both databases cleanly using SQLite's `ATTACH DATABASE` when needed.
- **Schema & Physics**:
  - Store ASD **lines** (published wavelength + standardized air wavelength in nm, $A_{ki}$,
    $E_i$, $E_k$, $g_i$, $g_k$, relative intensity, ion stage) **and** ASD **energy levels**
    ($E$, $g$, $J$, configuration, ionization limit) so partition functions $U(T)$ are available for
    Boltzmann / Saha plasma temperature ($T_e$) and electron density ($n_e$) estimates.
  - Respectful, cached fetcher (`libs-viewer nist build-asd` / Tier 3 UI job) caching raw responses
    under `nist_cache/asd/`.
- **Interferent screening rule (important for dense lanthanides)**:
  - ASD is extremely dense for lanthanides (Ce, Gd, U); unweighted ASD interferent checks would
    flag nearly every line within tolerance.
  - Keep **Handbook persistent lines as the default** for `select_lines`.
  - Use **plain ASD** for peak identification ("what could this peak be?").
  - When screening interferents against ASD, weight candidates by expected Boltzmann line strength
    $A_{ki} \cdot g_k \cdot \exp(-E_k / k_B T)$ (at a configurable reference $T_e$) or apply an
    explicit strength cutoff.

---

## 6. MCP Server & Chunked Documentation Plan

- **Shared `core/tools.py` registry**:
  - Register Tier 0–2 tools once with Pydantic input/output models and concise docstrings.
  - MCP server runs over stdio in-process (no GUI required) and exposes only Tiers 0–2; never sends
    raw 12,288-point arrays (returns handles, peak tables, ratio tables, notes, saved PNG figures).
  - **Error path sanitization**: Keep detailed `str(exc)` errors for the local UI/CLI, but sanitize
    errors at the MCP boundary by relativizing paths within the configured data/output folders and
    redacting out-of-root absolute host paths.
- **Chunked Markdown documentation (`src/libs_viewer/docs/`)**:
  - Small topical chunks so LLMs load only the context they need:
    - `loading_and_manifests.md`
    - `spectra_and_saturation.md`
    - `baselines_and_metrics.md`
    - `nist_handbook_and_asd.md`
    - `study_recipes_and_provenance.md`
    - *(later)* `icpms_agilent7000.md`
  - Exposed via MCP Resources (`libs-viewer://docs/<topic>`), a Tier-0 `get_guide(topic)` tool, and
    the TS frontend's Help drawer (`GET /api/core/docs/<topic>`).

---

## 7. Execution Order & Definition of Parity

### Ordered Roadmap
1. **Tag `v0.2.0`**: Commit hygiene cleanup + all 8 Streamlit bug fixes (`__version__` is already
   `0.2.0`), add `CHANGELOG.md`, and tag `v0.2.0` on GitHub.
2. **Library extraction + `Recipe` model**: Move remaining UI logic (spectrum-view selection,
   draft-manifest helpers if any, file summary) into `libs_viewer` and introduce the Pydantic
   `Recipe` model with `schema_version = 1`. Streamlit adopts it immediately too.
3. **FastAPI skeleton + `SessionStore` + security**: Build `libs_viewer/api/` with required
   session token, strict `Host` check, no CORS, bounded LRU `SessionStore`, cancellable background
   jobs, and full `TestClient` tests against the synthetic `.tdms` fixtures. Generate TS types via
   `openapi-typescript`.
4. **TypeScript Load & Inspect pages**: Vite + React + TS + Plotly.js (`scattergl`), binary array
   fetching, client-side zoom/log/NIST filtering, draft manifest editor, and `pywebview` launcher.
5. **TypeScript Study, NIST & Settings pages -> Parity check & retire Streamlit**: Complete the
   parity checklist below, ship built `frontend/dist` inside the Python package, then retire
   `src/ui/`.
6. **Decide repo/package/server rename (BEFORE MCP ships)**: Finalize any multi-instrument umbrella
   name before users put the MCP server name into their Claude Desktop / Gemini / IDE configs.
7. **MCP server + chunked docs**: Build `libs_viewer/mcp/` over `core/tools.py` (Tiers 0–2 only)
   and expose chunked Markdown docs via MCP Resources + `get_guide`.
8. **NIST ASD (`nist_asd.sqlite`)**: Independent of steps 2–7; can slot in at any point.

### Definition of Streamlit -> TypeScript Parity (Required Before Retiring `src/ui/`)
- [ ] **Load**: Load single `.tdms`, folder (with recursive option), or CSV/XLSX manifest; native
      file/folder picker via `pywebview`; display warnings + `overview()` table.
- [ ] **Inspect**: File switcher, `Mean` / `Locations` / `Single shot` views (with thinning/cap),
      baseline method + dynamic parameter controls (from `BASELINES`), saturation shading,
      zoom-independent NIST overlays, preserved zoom across control changes, collapsible raw
      spectra table, draft manifest editor with pattern fill + CSV download.
- [ ] **Study**: Apply typed `Recipe` (with optional marked lines), reference temperature,
      cancellable progress bar, ratio / baseline / measured-line plots, all 5 tables (`R_rel`,
      `R_direct`, `Areas`, `Scatter`, `Lines used`), notes/skipped-line warnings, `.zip` export.
- [ ] **Settings / NIST**: View NIST DB status & paths, run Tier 3 `nist build` with live progress,
      inspect NIST line tables.
- [ ] **Packaging**: Built frontend bundled in Python package (`pip install` works without Node)
      and launches cleanly via `libs-viewer app`.

---

## 8. Bugs Caught & Fixed in Streamlit UI (Completed for `v0.2.0`)

1. Study recipe decoupled from `wl_bounds` zoom (`inspect.py`).
2. `uirevision` added across Inspect and Study Plotly figures so zoom/pan survives control changes.
3. Saturation & baseline caches keyed on cheap IDs with `_f` / `_wl` / `_intensities` (`ui_cache.py`).
4. NIST markers rendered as 1 segment trace + 1 label/hover trace per element; saturation rects
   drawn once across shared x-axes and skipped when out of view.
5. Single-shot cap (`Max shots shown`) + min/max peak-preserving bucket thinning (`_thin_minmax`).
6. Fixed `number_input` `continue` bug in `inspect.py` so typed parameters reach `params`.
7. Deduplicated `_cached_study_baseline` into shared `ui_cache.py`.
8. Cached `strong_lines` per `(element, species)` across full DB and filtered by wavelength in memory.
