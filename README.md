<p align="center">
  <img src="src/libs_viewer/app/assets/splash.png" alt="LIBS Viewer: Laser-Induced Breakdown Spectroscopy" width="640" />
</p>

<h1 align="center">LIBS Viewer</h1>

<p align="center">
  Load, process and compare laser-induced breakdown spectroscopy (LIBS) spectra,<br />
  with a local NIST atomic-line database for line identification.
</p>

<p align="center">
  <a href="https://github.com/smithjt6/LIBS_Viewer/actions/workflows/tests.yml"><img src="https://github.com/smithjt6/LIBS_Viewer/actions/workflows/tests.yml/badge.svg?branch=main" alt="Tests" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-blue" alt="Python 3.11+" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License: MIT" /></a>
</p>

LIBS Viewer turns a folder of raw **Applied Spectra `.tdms` files** into reproducible numbers and
figures: continuum-corrected spectra, line areas, and area ratios across conditions. It is
available as a Python library, a command-line tool and a desktop app, all running the same
analysis code.

## Features

- **Data loading:** single files, folders or manifests, with accumulated and single-shot spectra
  put on the same per-shot scale.
- **Processing:** SNIP and airPLS continuum removal, saturation detection, and peak detection.
- **Line identification:** automatic selection of clean emission lines from a local copy of the
  NIST Handbook, checked for blending, saturation and interfering elements.
- **Temperature-series studies:** line areas and ratios for a whole folder in one call, saved
  with the settings that produced them.
- **Read-only raw data:** `.tdms` files are never written to, moved or deleted.

**Project status:** the library, CLI and desktop app work today. A Windows installer, full user
guides, an MCP server for LLM clients, and ICP-MS (Agilent 7000) support are planned; see the
[roadmap](#roadmap).

## Contents

- [Installation](#installation)
- [Quick start](#quick-start)
- [Desktop app](#desktop-app)
- [NIST line database](#nist-line-database)
- [Reference workflow: temperature-series study](#reference-workflow-temperature-series-study)
- [Concept of operations (CONOPS)](#concept-of-operations-conops)
- [API reference](#api-reference)
- [Package layout](#package-layout)
- [Development](#development)
- [Roadmap](#roadmap)
- [Contributing and contact](#contributing-and-contact)
- [License](#license)

## Installation

Requires Python 3.11 or later. To install the library and the `libs-viewer` command from GitHub:

```powershell
pip install "git+https://github.com/smithjt6/LIBS_Viewer.git@v0.2.0"
```

Then build the NIST line database once (downloaded from NIST and stored locally):

```powershell
libs-viewer nist build
libs-viewer nist status       # verify database path, size and row counts
```

You can also build it from the desktop app's **Settings** page. It is a separate step because
pip cannot run code or ask questions while installing a package.

The desktop app is newer than `v0.2.0` and currently runs from a clone; see
[Desktop app](#desktop-app).

## Quick start

### Command line

```powershell
# Map files to samples with a file-name pattern
libs-viewer analyze data/end_to_end `
    --pattern "{element}/{sample}/*{temperature}*" `
    --temperatures 300 350 400 `
    --elements Ce Gd `
    --out output/run1

# Or with an explicit CSV / XLSX manifest
libs-viewer analyze data/end_to_end --manifest examples/end_to_end_manifest.csv --out output/run1
```

### Python

```python
from libs_viewer.libs import LoadLIBSData, run_study
from libs_viewer.libs.plotting import plot_study

# Inspect a folder: one row of key settings per file
print(LoadLIBSData("data/end_to_end", recursive=True).overview())

# Run a whole temperature study, then save the tables and settings
result = run_study("data/end_to_end", elements=["Ce", "Gd"],
                   pattern="{element}/{sample}/*{temperature}*",
                   temperatures=[300, 350, 400])
result.save("output/run1")
plot_study(result).savefig("output/run1/ratios.png")
```

Measurement data is not included in the repository, so replace `data/end_to_end` with your own
folder. The notebooks in [examples/](examples/) go into more detail; start with
[quick_study.ipynb](examples/quick_study.ipynb).

## Desktop app

The desktop app is a native window over a local-only server. Building it from a clone requires
Node.js; people using the packaged `.exe` do not need it.

```powershell
pip install -e ".[desktop]"
cd frontend
npm install
cd ..
python scripts/build_frontend.py   # build the frontend and copy it into the package
libs-viewer app                    # open the app (add --debug for DevTools)
```

To build a standalone Windows executable at `dist/LIBS_Viewer/LIBS_Viewer.exe`:

```powershell
pip install pyinstaller
python scripts/build_exe.py        # add --zip for a portable archive
```

## NIST line database

[nist/build.py](src/libs_viewer/nist/build.py) builds `nist_handbook.sqlite` from the
[NIST Handbook of Basic Atomic Spectroscopic Data](https://physics.nist.gov/PhysRefData/Handbook/),
Tables 1-7 for Z = 1-99. To limit the load on NIST's servers, it is built once and stored on
disk. A prebuilt download may be offered in a future release.

Building or rebuilding it is a **user-only** (tier 3) action. The database and the raw-page
cache live in the per-user data folder (`%LOCALAPPDATA%\libs_viewer\` on Windows; set
`LIBS_VIEWER_DATA` to use another folder; `libs-viewer paths` shows it). Analysis code opens the
database read-only.

```powershell
libs-viewer nist build                         # full build, keeps raw pages for fast rebuilds
libs-viewer nist build --elements Ce Gd --force  # re-parse some elements (from cache if present)
libs-viewer nist build --no-cache              # don't read or keep raw pages
libs-viewer nist status
```

With every page cached, a rebuild needs no network at all (robots.txt is only requested when
a page has to be downloaded).

| Table | Contents |
|---|---|
| `atomic_data` | Atomic number and weight, ground configuration / term / J / g, ionization energy (I, II) |
| `strong_lines` | Strong lines with intensity and flags |
| `persistent_lines` | Persistent lines with Aki, lower / upper level energies, configurations, terms, J, g |
| `energy_levels` | Energy levels (I, II), including ionization limits |
| `bibliographic_refs` | Citation for each reference code |

**Wavelengths** (`wavelength_A`) are in **Å, exactly as published** (divide by 10 for nm).
The Handbook uses vacuum wavelengths below 2000 Å and air above; each line's `medium` column
says which, and `wavelength_air_A` gives the air value where defined.

If the schema changes, delete `nist_handbook.sqlite` before rebuilding (tables are only created
when missing).

## Reference workflow: temperature-series study

The first study this library was built around, and how each step maps to code.

**Question:** how do LIBS line intensities of Ce and Gd samples change with sample
temperature (300 → 350 → 400 °C), both overall and line by line?

| # | Step | Code | Status |
|---|---|---|---|
| 1 | Put every spectrum on a per-shot scale (accumulated or single shots) | `per_shot_spectrum` | Done |
| 2 | Estimate and subtract the plasma continuum (no background spectra exist per temperature) | `global_baseline` (SNIP / airPLS) | Done |
| 3 | Total integrated area per temperature, ratio to 300 °C: overall intensity change | `total_area` → `ratio_tables(...)['R_direct'].loc['Total']` | Done |
| 4 | Pick 3-4 strong, clean lines per element (e.g. Ce II 394.20 nm) | `select_lines` | Done |
| 5 | Area of each line above a local straight baseline | `integrate_local_peak` | Done |
| 6 | Line area at T ÷ same line at 300 °C: absolute change | `R_direct` | Done |
| 7 | (Line ÷ total at T) ÷ (line ÷ total at 300 °C): which lines change *relative to the whole spectrum* | `R_rel` | Done |
| 8 | One table per sample: rows = lines + total, columns = temperatures | `analyze_sample` + `ratio_tables` | Done |
| 9 | Map files to sample / element / temperature from a manifest or file-name pattern | `study_plan` ([loading contract](#loading-contract)) | Done |
| 10 | Grouped bar chart of key ratios across samples (one for Ce, one for Gd) | `plot_study` (line plots per sample) | Partial: bar chart planned |
| 11 | Export tables and figures sized for slides | `StudyResult.save` (CSV + `settings.json` + `summary.txt`) | Partial: XLSX and slide-size figures planned |
| 12 | One call that runs the whole study for a folder and records provenance | `run_study`, `libs-viewer analyze` | Done (provenance partial) |

## Concept of operations (CONOPS)

### Purpose

Turn a folder of raw Applied Spectra `.tdms` files into defensible, reproducible numbers and
figures (continuum-corrected spectra, line areas, area ratios across conditions) with as little
hand work as possible, and let an LLM assistant run the same analysis through the same code,
so results don't depend on who (or what) pushed the buttons.

### Scope

- **In scope:** Applied Spectra LIBS `.tdms` files (one file = one acquisition, 31-row
  parameter block, one stored spectrum per channel `Grid Location # L-S`: either the sum of
  N shots at location L with Accumulate = 1, or single shot S at location L with Accumulate = 0;
  files mixing both are handled). Spectra comparison across conditions (temperature,
  delay, energy, sample).
- **Not in scope:** other LIBS vendors' formats. The loader is deliberately format-specific
  and validates the layout instead of guessing. Other formats could be
  supported later by a loader that produces the same in-memory structure.
- **Later:** ICP-MS (Agilent 7000), then electrochemistry / corrosion tools, built on the same
  shared core (results + provenance, plotting style, tool registry).

### Who uses it

| Actor | Interface | Can do |
|---|---|---|
| **Researcher** (lab user) | Native desktop app (`libs-viewer app` / `.exe`), CLI (`libs-viewer`), Python / notebook | Everything, including the user-only tools below |
| **LLM assistant** (Claude, Gemini, ChatGPT, or any MCP client) | MCP server *(planned)* | Read data, look up lines, run analyses, make figures and tables, inside the data folder it is given |
| **Reader** (colleague, advisor, reviewer) | Exported tables / figures / slides | Read results and their recorded settings |

### Operating principles

1. **Raw data is read-only.** Nothing ever writes to, moves or deletes a `.tdms` file.
2. **One code path.** The notebook, the UI and the MCP server all call the same library
   functions. MCP tools and UI pages are thin wrappers with no analysis logic of their own.
3. **Functions return data, not side effects.** Analysis returns arrays / DataFrames; plotting
   returns a figure object. Nothing calls `plt.show()` or prints as its only output.
4. **Every result carries its provenance:** source files and columns, shot scaling, baseline
   method and parameters, line windows (pixels and nm), saturation mask, code version. A number
   produced by an LLM must be reproducible by a person from that record.
5. **Defaults are physical, not magic.** Every default (SNIP window, saturation level, peak
   search tolerance) is documented with the reasoning and units, and can be overridden.
6. **Inputs are explicit.** A study never guesses which file is which sample or condition (see
   [Loading contract](#loading-contract)).

### Loading contract

A study needs to know, for every file, its **element**, **sample** and **temperature** (the
condition being compared). `study_plan` / `run_study` take that mapping one of two ways; if
neither is given (or both are), they raise an error instead of falling back to guesses.

| Mode | Input | Use when |
|---|---|---|
| **Manifest** (`manifest=`) | CSV, XLSX (first sheet) or DataFrame, one row per file (header case and spacing don't matter): `file` (relative to the folder), `element`, `sample`, `temperature`, optional `use_columns` (stored-spectrum names such as `Grid Location # 1-1`, separated by `;`, empty = choose automatically). Example: [examples/end_to_end_manifest.csv](examples/end_to_end_manifest.csv) | Names are inconsistent, or you want the grouping written down next to the data |
| **Pattern** (`pattern=`) | Template matched against every `.tdms` path under the folder: `{element}` and `{temperature}` required, `{sample}` optional, `*` = any text within one folder or file name, e.g. `{element}/{sample}/*{temperature}*`. Pass `temperatures=[300, 350, 400]` when a temperature is glued to other digits (`Ce1400.tdms`) | Names follow a fixed convention |

Rules for both modes:
- A file listed in the manifest that doesn't exist, or a `.tdms` file in the folder that
  doesn't match the pattern, is an **error** listing the offending files. Nothing is skipped
  silently. *(Planned: an explicit `ignore=` list for files you mean to leave out.)*
- Two files for the same sample and temperature, a file name containing two candidate
  temperatures, or a sample with more than one element is an error.
- Every sample needs a file at the reference temperature (default 300 °C) or the study fails.
- The resolved plan (file → element, sample, temperature, stored spectra used) is saved with
  the results (`plan.csv`, `settings.json`).
- Stored spectra acquired with a different gate delay or laser energy than the rest of their
  sample are dropped automatically (unless `use_columns` is given) and listed in `notes`.
  Samples whose temperatures were acquired differently (accumulated vs single shots, number of
  locations) are also listed: their per-shot averages compare, their scatter values don't.

Loading for inspection doesn't need the study columns. `LoadLIBSData` loads one `.tdms` file,
a folder (optionally `recursive=True`), or `manifest=`: the same CSV / XLSX, of which only
`file` is required. Every other column (sample, temperature, operator, notes, ...) is kept as a
label in `.labels` and shown first in `.overview()`. Both kinds of loading read manifests
through the one `read_manifest`, so a manifest that loads for inspection fails a study only on
the study's own requirements (e.g. "temperature missing for file(s) ..."). In manifest mode a
listed file that is missing or unreadable is an error; folder loading skips unreadable files
with a warning. Passing a manifest (or any non-`.tdms` file) as `path` is an error that points
to `manifest=`. `LIBSFile.from_tdms` reads a single file directly.

### Tool access tiers

Tools are grouped by what they are allowed to change. The MCP server only registers tiers 0-2;
tier 3 tools don't exist from the LLM's point of view (they are not hidden behind a flag, they
are simply not served).

| Tier | Who | What | Examples |
|---|---|---|---|
| 0: Look | User, LLM | Read-only queries, no computation of note | list files, file parameters, NIST line lookup, element lines in a window |
| 1: Analyse | User, LLM | Compute and return results; no files written | per-shot spectrum, baseline correction, line areas, ratio tables, line selection |
| 2: Report | User, LLM | Write new files to the output folder only | export tables (CSV/XLSX), save figures (PNG/SVG), session report |
| 3: User only | User (UI / CLI) | Change shared state, use the network, or run long / costly jobs | **build / rebuild the NIST database and manage its page cache**, change project defaults, baseline benchmark sweeps, anything outside the data/output folders |

The NIST database and its raw-page cache live in a per-user data folder (see
[NIST line database](#nist-line-database)) and are managed from the UI. The LLM only ever
opens the database read-only.

### How a session runs (target state)

```
 researcher (UI) / LLM (MCP)
       │  "compare Ce lines across temperatures for samples 1-4"
       ▼
 ┌──────────────┐ manifest or ┌──────────────┐  per-shot,   ┌──────────────┐
 │ data folder  │ ──pattern──▶│  LIBSFile(s) │ ──baseline──▶│   metrics    │
 │ (.tdms, RO)  │  (else err) │ + sample map │  saturation  │ areas, ratios│
 └──────────────┘             └──────────────┘              └──────┬───────┘
                                     ▲  NIST lines (RO)            │
                              ┌──────┴───────┐               ┌──────▼───────┐
                              │ nist_handbook│               │ tables, figs │──▶ output/
                              │   .sqlite    │               │ + provenance │
                              └──────────────┘               └──────────────┘
                               built/managed by user only
```

## API reference

Everything below except plotting is importable from `libs_viewer.libs`
(e.g. `from libs_viewer.libs import LoadLIBSData, analyze_sample`).

<details>
<summary>Show all functions and classes</summary>

| Area | Function / class | Module | Notes |
|---|---|---|---|
| Load a file, folder or manifest | `LoadLIBSData(path, recursive=False, manifest=None)`, `.overview()`, `.labels` | [loading.py](src/libs_viewer/libs/loading.py) | Dict-like `{relative path: LIBSFile}`; `overview()` = manifest labels + one row of key settings per file; folder mode skips unreadable files with a warning, manifest mode raises (see [Loading contract](#loading-contract)) |
| One file | `LIBSFile` (`spectra`, `acquisitions`, `params`, `positions`, `wavelengths`, `n_locations`, `storage`, `shots_per_location()`, `describe()`, `subset(columns=, locations=)`, `accumulate()`, `param_table()`, `varying_params()`) | [loading.py](src/libs_viewer/libs/loading.py) | `acquisitions` = one row per stored spectrum: `location`, `shot`, `shots_summed`, X/Y/Z and every instrument parameter. Locations come from the channel names (checked against the stage position, else grouped by position). `accumulate()` sums each location's spectra into one (as if Accumulate = 1). `SettingsWarning` when settings differ between stored spectra; `LayoutWarning` when one location's spectra sit at different positions, two locations share a position, a location holds repeated accumulated spectra, or `accumulate()` has nothing to do (`run_study` puts layout warnings in `notes`) |
| File names | `temperature_from_name` | [plan.py](src/libs_viewer/libs/plan.py) | `..._300C.tdms`, `..._300_3.5delay.tdms` |
| Read a manifest | `read_manifest(manifest, folder=None)` | [plan.py](src/libs_viewer/libs/plan.py) | CSV / XLSX / DataFrame → table with `file` + label columns; only `file` required; raises on missing / duplicate / non-`.tdms` files |
| Which file is which | `study_plan(folder, pattern=... \| manifest=..., temperatures=None)` | [plan.py](src/libs_viewer/libs/plan.py) | Pattern placeholders `{element}` `{sample}` `{temperature}` `*`; manifest CSV / XLSX `file, element, sample, temperature[, use_columns]`; raises if neither, on unmatched files, duplicates or ambiguous temperatures |
| Whole study in one call | `run_study(folder, elements, baseline, baseline_params, pattern \| manifest, ...)` → `StudyResult`; CLI `libs-viewer analyze` | [study.py](src/libs_viewer/libs/study.py) | Plan → drop stored spectra with other gate/energy → per-shot spectra + saturation → NIST lines → areas, R_direct, R_rel, location and shot scatter. `notes` lists every automatic decision; `save()` writes CSVs + `settings.json` (provenance) + `summary.txt` |
| Baseline check / study figure | `plot_baseline`, `plot_study` | [plotting.py](src/libs_viewer/libs/plotting.py) | Spectrum with fitted continuum + corrected spectrum; R_rel / R_total vs temperature per sample |
| Shot scaling | `per_shot_spectrum`, `per_shot_columns`, `location_spectra` | [processing.py](src/libs_viewer/libs/processing.py) | All counts ÷ all shots (every shot weighs the same, accumulated or not); per stored spectrum; per location |
| Continuum removal | `global_baseline(wl, y, method, **params)`; methods in `BASELINES` (`'snip'`, `'airpls'`), add more with `@register_baseline` | [processing.py](src/libs_viewer/libs/processing.py) | via `pybaselines`. Every function that takes a baseline (`areas_table`, `analyze_sample`, `run_study`, `plot_baseline`) takes `method` + a `baseline_params` dict |
| Saturation | `saturated_mask`, `exclusion_mask` | [processing.py](src/libs_viewer/libs/processing.py) | Flags clipped pixels across all files of a sample (single shots at full scale; accumulated spectra from ~80% of it, to catch shots that clipped only some of the time) |
| Total area | `total_area` | [metrics.py](src/libs_viewer/libs/metrics.py) | Optional exclusion of saturated pixels / nm ranges |
| Line area | `peak_bounds`, `line_window`, `integrate_local_peak` | [metrics.py](src/libs_viewer/libs/metrics.py) | Valley-to-valley (or fixed) window, straight local baseline through the mean of 2 edge pixels each side |
| Line choice | `select_lines` | [lines.py](src/libs_viewer/libs/lines.py) | NIST candidates filtered by detection, blending, saturation, interferents |
| Sample tables | `analyze_sample`, `areas_table`, `ratio_tables` | [analysis.py](src/libs_viewer/libs/analysis.py) | Same pixel windows at every temperature; `areas_table` measures any set of spectra (e.g. per location); `R_direct` and `R_rel` tables. R_rel, R_total and the Total scatter use `Total (excl. sat.)` (clipped pixels left out); the plain `Total` is kept for reference. `RatioWarning` when a line window holds saturated pixels, when `Total` is chosen but largely saturated (`saturated_share`), or when a reference area is ≤ 0 (ratios NaN) |
| Spectrum plot | `plot_spectrum` | [plotting.py](src/libs_viewer/libs/plotting.py) | Log-y, zoom, peak labels, reference lines; returns a matplotlib `Figure` |
| Line lookups | `strong_lines`, `lines_near(peaks, tol, elements)`, `elements`, `database_info` | [query.py](src/libs_viewer/nist/query.py) | Read-only; air wavelengths in nm (the Handbook's vacuum values below 200 nm are converted, ~0.06 nm) |
| Peaks in a spectrum | `detect_peaks(wl, y, min_prominence, exclude)` | [metrics.py](src/libs_viewer/libs/metrics.py) | One row per peak; the same test `select_lines` uses |
| Line database | `libs-viewer nist build` | [build.py](src/libs_viewer/nist/build.py) | User only. See [NIST line database](#nist-line-database) |

</details>

## Package layout

One installable package. Nothing in `core`, `nist`, or the analysis modules of `libs` imports
`matplotlib`, `streamlit`, `fastapi`, `webview`, or `mcp` (enforced by tests). Entries marked
*(planned)* don't exist yet.

<details>
<summary>Show the directory tree</summary>

```
pyproject.toml          package metadata, extras [api] [desktop] [dev] [ui] [mcp] [all], `libs-viewer` CLI
src/libs_viewer/
  core/                 shared by LIBS, ICP-MS, ...
    paths.py            per-user data folder (NIST database + page cache)
    session.py          bounded in-memory SessionStore for API & desktop sessions
    jobs.py             background JobRunner with progress streaming & cancellation
    tools.py            typed tool registry (tiers 0-2 for MCP/API; tier 3 stays UI/CLI only)
  nist/
    build.py            NIST Handbook database builder (tier 3)
    query.py            read-only line & atomic-data lookups, database status
  libs/
    loading.py          LIBSFile (spectra + acquisitions), LoadLIBSData, overview
    plan.py             read_manifest, study_plan (manifest / pattern), file-name parsing
    processing.py       per-shot scaling, location spectra, saturation mask, baseline correction
    metrics.py          total area, peak bounds, local-baseline line area, peak detection
    lines.py            line selection and interferent checks (uses nist.query)
    analysis.py         analyze_sample, ratio tables
    recipe.py           versioned Pydantic LIBSRecipe schema (shared by UI, API, and settings.json)
    inspect.py          library spectrum selection, peak-preserving minmax thinning, file summary
    study.py            run_study / StudyResult: the whole temperature study in one call
    plotting.py         plot_spectrum, plot_baseline, plot_study (matplotlib)
    benchmarks.py       (planned) baseline-method comparison, tier 3
  api/                  local-only FastAPI app (strict Host guard, X-Session-Token, binary Float32 frames)
  app/                  native pywebview desktop launcher, bundled icons/splash, staged frontend static/
  icpms/                (planned) Agilent 7000 loader & analysis on the same core
  mcp/                  (planned) MCP server over core/tools.py (tiers 0-2 only)
  cli.py                `libs-viewer analyze | app | paths | nist build | nist status`
frontend/               Vite + React + TypeScript + Plotly.js (scattergl) desktop UI source
packaging/              PyInstaller entrypoint (`desktop_entry.py`) & spec (`libs_viewer.spec`)
scripts/                build_frontend.py, build_exe.py, dev_api.py, export_openapi.py, profile_pipeline.py
src/ui/                 legacy Streamlit prototype (`streamlit run src/ui/app.py`, retiring in Chunk 3.5)
docs/plan/              architecture plans and work-chunk roadmap (API, TypeScript UI, NIST ASD, MCP, ICP-MS)
tests/                  pytest; synthetic .tdms files, real NIST pages in tests/fixtures/nist, API & app tests
examples/               notebooks: quick_study, loading_data, end_to_end_temp_study (data/ is not in git);
                        end_to_end_manifest.csv, an example manifest for data/end_to_end
```

</details>

## Development

Install from a clone in editable mode with the extras you need:

| Command | Adds |
|---|---|
| `pip install -e .` | Core library and `libs-viewer` CLI |
| `pip install -e ".[api]"` | Local FastAPI server (`libs_viewer.api`) |
| `pip install -e ".[desktop]"` | Native desktop window (`libs-viewer app`); includes `api` |
| `pip install -e ".[dev]"` | pytest, httpx2, py-spy |
| `pip install -e ".[ui]"` | Legacy Streamlit UI (`streamlit run src/ui/app.py`), to be retired |
| `pip install -e ".[mcp]"` | Dependencies for the planned MCP server |
| `pip install -e ".[all]"` | Everything above |

Run the tests:

```powershell
python -m pytest              # library, API, NIST and desktop tests (no network)
cd frontend
npm test                      # frontend unit tests
```

## Roadmap

Planned work includes a Windows installer (targeted for `v0.3.0`), LIBS and ICP-MS user guides
(also shown as in-app help), the NIST Atomic Spectra Database (ASD), the MCP server, and ICP-MS
support. Details are in [docs/plan/](docs/plan/):

- [PLAN_API_TS_ASD.md](docs/plan/PLAN_API_TS_ASD.md): architecture plan.
- [WORK_CHUNKS.md](docs/plan/WORK_CHUNKS.md): ordered implementation checklist.

Released changes are listed in the [changelog](CHANGELOG.md).

## Contributing and contact

Bug reports and feature requests are welcome through
[GitHub Issues](https://github.com/smithjt6/LIBS_Viewer/issues), and code contributions through
pull requests.

**Author:** John Smith, University of Utah

## License

Released under the [MIT License](LICENSE).
