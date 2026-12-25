'''LIBS tool bindings for `core.tools.ToolRegistry` (Chunk 2.5).

Registers compact, JSON-safe tools shared by the future MCP server (Tiers 0-2) and local
tooling. Raw 12,288-point spectrum/baseline arrays stay on the FastAPI binary UI endpoints;
LLM tools work with session handles (`dataset_id`, `study_id`), summaries, peaks, and tables.

Tiers:
  * 0 (LOOK)    libs.load_dataset, libs.list_datasets, libs.unload_dataset, libs.file_summary,
                libs.list_baselines, libs.fill_draft_manifest, libs.list_studies,
                libs.get_study, libs.unload_study
  * 1 (ANALYSE) libs.detect_peaks, libs.run_study
  * 2 (REPORT)  libs.save_study

Nothing here imports FastAPI, MCP, Streamlit, or matplotlib.
'''

from __future__ import annotations

import threading
import warnings
from pathlib import Path
from typing import Any

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core.manifest import draft_manifest, labelled_rows, missing_labels
from ..core.session import SessionStore
from ..core.session import store as default_store
from ..core.tables import Cell, TableResponse, cell_value, dataframe_to_table
from ..core.tools import ToolRegistry, ToolTier
from . import (
    LIBSFile,
    LIBSRecipe,
    LoadLIBSData,
    StudyResult,
    baseline_methods_info,
    describe_file,
    detect_peaks,
    guess_labels,
    per_shot_spectrum,
    run_study,
    saturated_pixels,
)
from .plan import MANIFEST_SUFFIXES


# --------------------------------------------------------------------------- #
# Pydantic I/O models
# --------------------------------------------------------------------------- #
class EmptyInput(BaseModel):
    model_config = ConfigDict(extra='forbid')


class SessionEntryOut(BaseModel):
    id: str
    kind: str
    label: str | None
    source: str | None
    nbytes: int
    created: float


class LoadDatasetIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    path: str = Field(min_length=1, description='A .tdms file, folder, or .csv/.xlsx/.xlsm manifest')
    folder: str | None = Field(default=None, description='Manifests only: data folder for relative paths')
    recursive: bool = False
    label: str | None = None


class LoadDatasetOut(BaseModel):
    dataset_id: str
    label: str | None
    source: str | None
    files: list[str]
    overview: TableResponse
    warnings: list[str]
    has_manifest: bool


class ListDatasetsOut(BaseModel):
    datasets: list[SessionEntryOut]


class DatasetIdIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    dataset_id: str = Field(min_length=1)


class UnloadOut(BaseModel):
    id: str
    unloaded: bool


class FileSummaryIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    dataset_id: str = Field(min_length=1)
    file_key: str = Field(min_length=1)


class FileSummaryOut(BaseModel):
    key: str | None
    path: str | None
    summary: str
    storage: str
    n_locations: int
    n_spectra: int
    n_pixels: int
    wavelength_range_nm: list[float]
    shots_per_location: dict[str, float]
    params: dict[str, Cell]
    varying_params: list[str]
    saturated_ranges_nm: list[list[float]]
    n_saturated_spectra: int
    max_peak_counts: float | None


class BaselineMethodsOut(BaseModel):
    methods: list[dict[str, Any]]


class ManifestRowIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    file: str
    element: str | None = None
    sample: str | None = None
    temperature: int | float | None = None
    use_columns: list[str] | None = None


class FillDraftManifestIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    dataset_id: str = Field(min_length=1)
    pattern: str = Field(min_length=1, description="e.g. '{element}/{sample}/*{temperature}*'")
    temperatures: list[float] | None = None


class FillDraftManifestOut(BaseModel):
    rows: list[ManifestRowIn]
    missing: dict[str, list[str]]


class DetectPeaksIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    dataset_id: str = Field(min_length=1)
    file_key: str = Field(min_length=1)
    min_prominence: float = Field(default=1.0, gt=0, description='Threshold as multiple of spectrum median')
    limit: int | None = Field(default=50, ge=1, description='Return at most N strongest peaks')


class PeakOut(BaseModel):
    wavelength_nm: float
    intensity: float
    prominence: float
    pixel: int
    excluded: bool


class DetectPeaksOut(BaseModel):
    file_key: str
    n_peaks_total: int
    peaks: list[PeakOut]


class RunStudyIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    dataset_id: str = Field(min_length=1)
    recipe: LIBSRecipe = Field(default_factory=LIBSRecipe)
    manifest_rows: list[ManifestRowIn] | None = None
    pattern: str | None = None
    temperatures: list[float] | None = None
    elements: list[str] | None = None
    label: str | None = None

    @model_validator(mode='after')
    def _one_label_source(self) -> 'RunStudyIn':
        if self.manifest_rows is not None and self.pattern is not None:
            raise ValueError('give manifest_rows or pattern, not both')
        return self


class StudyTablesOut(BaseModel):
    plan: TableResponse
    overview: TableResponse
    areas: TableResponse
    r_direct: TableResponse
    r_rel: TableResponse
    scatter: TableResponse


class StudyOut(BaseModel):
    study_id: str
    settings: dict[str, Any]
    notes: list[str]
    samples: list[str]
    temperatures: dict[str, list[float]]
    lines: dict[str, dict[str, float]]
    skipped_lines: dict[str, list[str]]
    line_tables: dict[str, TableResponse]
    tables: StudyTablesOut


class ListStudiesOut(BaseModel):
    studies: list[SessionEntryOut]


class StudyIdIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    study_id: str = Field(min_length=1)


class SaveStudyIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    study_id: str = Field(min_length=1)
    out_dir: str = Field(min_length=1, description='Output folder (must not be inside raw data folder)')


class SaveStudyOut(BaseModel):
    study_id: str
    out_dir: str
    files: list[str]


# warnings.catch_warnings mutates process-global warning filters; serialize concurrent loads.
_LOAD_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# Small lookup helpers (shared by the handlers below)
# --------------------------------------------------------------------------- #
def _get_libs_dataset(store: SessionStore, dataset_id: str) -> LoadLIBSData:
    data = store.get_dataset(dataset_id)            # KeyError if missing
    if not isinstance(data, LoadLIBSData):
        raise KeyError(f'Dataset {dataset_id!r} is not a LIBS dataset')
    return data


def _get_libs_file(store: SessionStore, dataset_id: str, file_key: str) -> LIBSFile:
    return _get_libs_dataset(store, dataset_id)[file_key]


def _get_libs_study(store: SessionStore, study_id: str) -> StudyResult:
    result = store.get_study(study_id)              # KeyError if missing
    if not isinstance(result, StudyResult):
        raise KeyError(f'Study {study_id!r} is not a LIBS study')
    return result


def _study_to_out(study_id: str, result: StudyResult) -> StudyOut:
    return StudyOut(
        study_id=study_id,
        settings=result.settings,
        notes=result.notes,
        samples=result.samples,
        temperatures={sample: sorted(spectra) for sample, spectra in result.spectra.items()},
        lines=result.lines,
        skipped_lines=result.skipped_lines,
        line_tables={el: dataframe_to_table(tbl) for el, tbl in result.line_tables.items()},
        tables=StudyTablesOut(
            plan=dataframe_to_table(result.plan),
            overview=dataframe_to_table(result.overview),
            areas=dataframe_to_table(result.areas),
            r_direct=dataframe_to_table(result.r_direct),
            r_rel=dataframe_to_table(result.r_rel),
            scatter=dataframe_to_table(result.scatter),
        ),
    )


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #
def register_libs_tools(
    registry: ToolRegistry,
    *,
    store: SessionStore | None = None,
    db_path: str | Path | None = None,
) -> None:
    '''Bind all LIBS tools onto `registry`, using `store` and `db_path` (or defaults).'''
    active_store = default_store if store is None else store
    nist_path = Path(db_path) if db_path is not None else None

    # ---- Worked example 1: stateless Tier 0 tool -------------------------- #
    @registry.register(
        'libs.list_baselines',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='List registered continuum-removal methods, defaults, and parameter ranges.',
        input_model=EmptyInput,
        output_model=BaselineMethodsOut,
    )
    def libs_list_baselines(_inp: EmptyInput) -> BaselineMethodsOut:
        return BaselineMethodsOut(methods=baseline_methods_info())

    # ---- Worked example 2: stateful SessionStore Tier 0 tool -------------- #
    @registry.register(
        'libs.list_datasets',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='List LIBS datasets currently loaded in the session store (oldest first).',
        input_model=EmptyInput,
        output_model=ListDatasetsOut,
    )
    def libs_list_datasets(_inp: EmptyInput) -> ListDatasetsOut:
        entries = [
            SessionEntryOut(**entry)
            for entry in active_store.list_datasets()
            if entry['kind'] == 'libs'
        ]
        return ListDatasetsOut(datasets=entries)

    # ---- Dataset, inspection, analysis, and export tools ------------------ #
    @registry.register(
        'libs.load_dataset',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='Load a .tdms file, folder, or manifest into the session store; returns dataset_id.',
        input_model=LoadDatasetIn,
        output_model=LoadDatasetOut,
    )
    def libs_load_dataset(inp: LoadDatasetIn) -> LoadDatasetOut:
        '''Load a LIBS dataset from a .tdms file, folder, or manifest into the session store.'''
        path = Path(inp.path)
        with _LOAD_LOCK, warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter('always')
            if path.suffix.lower() in MANIFEST_SUFFIXES:
                data = LoadLIBSData(inp.folder, manifest=path)
            else:
                data = LoadLIBSData(path, recursive=inp.recursive)

        if not data:
            raise ValueError(f'No .tdms files found in {inp.path!r}')

        dataset_id = active_store.put_dataset(data, kind='libs', label=inp.label, source=inp.path)

        return LoadDatasetOut(
            dataset_id=dataset_id,
            label=inp.label,
            source=inp.path,
            files=list(data),
            overview=dataframe_to_table(data.overview()),
            warnings=[str(w.message) for w in caught_warnings],
            has_manifest=data.manifest is not None,
        )

    @registry.register(
        'libs.unload_dataset',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='Free a loaded LIBS dataset from the session store (idempotent).',
        input_model=DatasetIdIn,
        output_model=UnloadOut,
    )
    def libs_unload_dataset(inp: DatasetIdIn) -> UnloadOut:
        '''Unload a loaded LIBS dataset from the session store (idempotent).'''
        dataset_id = inp.dataset_id
        store = active_store
        is_libs = any(
                entry['id'] == dataset_id and entry['kind'] == 'libs'
                for entry in store.list_datasets()
            )
        unloaded = store.unload_dataset(dataset_id) if is_libs else False
        return UnloadOut(id=dataset_id, unloaded=unloaded)

    @registry.register(
        'libs.file_summary',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='Inspect one loaded file: layout, acquisition settings, and saturated wavelength ranges.',
        input_model=FileSummaryIn,
        output_model=FileSummaryOut,
    )
    def libs_file_summary(inp: FileSummaryIn) -> FileSummaryOut:
        '''Return a summary of one loaded LIBS file (layout, acquisition settings, saturated ranges).'''
        dataset_id, file_key = inp.dataset_id, inp.file_key
        f = _get_libs_file(active_store, dataset_id, file_key)
        summary = describe_file(f, key=file_key)
        return FileSummaryOut(**summary)
    
    @registry.register(
        'libs.fill_draft_manifest',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='Suggest element, sample, and temperature labels from loaded file names using a pattern.',
        input_model=FillDraftManifestIn,
        output_model=FillDraftManifestOut,
    )
    def libs_fill_draft_manifest(inp: FillDraftManifestIn) -> FillDraftManifestOut:
        '''Suggest element, sample, and temperature labels from loaded file names using a pattern.'''
        data = _get_libs_dataset(active_store, inp.dataset_id)
        guess = guess_labels(data, inp.pattern, inp.temperatures)
        draft = draft_manifest(data, prefill=guess)
        rows = [
            ManifestRowIn.model_validate({str(name): cell_value(value) for name, value in row.items()})
            for row in draft.to_dict('records')
        ]
        return FillDraftManifestOut(rows=rows, missing=missing_labels(draft))

    @registry.register(
        'libs.detect_peaks',
        tier=ToolTier.ANALYSE,
        namespace='libs',
        description='Detect emission peaks in a loaded file per-shot mean spectrum (marking saturated pixels).',
        input_model=DetectPeaksIn,
        output_model=DetectPeaksOut,
    )
    def libs_detect_peaks(inp: DetectPeaksIn) -> DetectPeaksOut:
        '''Detect emission peaks in a loaded file per-shot mean spectrum (marking saturated pixels).'''
        f = _get_libs_file(active_store, inp.dataset_id, inp.file_key)
        y = per_shot_spectrum(f)
        sat = saturated_pixels(f).to_numpy().any(axis=1)
        df = detect_peaks(f.wavelengths, y, min_prominence=inp.min_prominence, exclude=sat)
        n_peaks_total = len(df)
        if inp.limit is not None:
            df = df.sort_values('prominence', ascending=False).head(inp.limit).sort_values('wavelength_nm')
        peaks = [PeakOut.model_validate(row) for row in df.to_dict('records')]
        return DetectPeaksOut(file_key=inp.file_key, n_peaks_total=n_peaks_total, peaks=peaks)

    @registry.register(
        'libs.run_study',
        tier=ToolTier.ANALYSE,
        namespace='libs',
        description='Run a LIBS temperature study with a LIBSRecipe, store StudyResult, and return tables.',
        input_model=RunStudyIn,
        output_model=StudyOut,
    )
    def libs_run_study(inp: RunStudyIn) -> StudyOut:
        '''Run a LIBS temperature study with a LIBSRecipe, store StudyResult, and return tables.'''
        data = _get_libs_dataset(active_store, inp.dataset_id)

        manifest: pd.DataFrame | None = None
        if inp.manifest_rows is not None:
            manifest = pd.DataFrame(
                [row.model_dump() for row in inp.manifest_rows],
                columns=list(ManifestRowIn.model_fields),
            )
        elif inp.pattern is None:
            if data.labels is None:
                raise ValueError('No labels: give manifest_rows or a pattern, or load a manifest')
            manifest = data.labels.reset_index()

        if manifest is not None:
            gaps = missing_labels(manifest)
            if gaps:
                raise ValueError(f'Labels missing (column: files): {gaps}')
            manifest = labelled_rows(manifest)

        result = run_study(
            data.root,
            elements=inp.elements,
            pattern=inp.pattern,
            manifest=manifest,
            temperatures=inp.temperatures,
            recipe=inp.recipe,
            db_path=nist_path,
        )
        study_id = active_store.put_study(result, kind='libs', label=inp.label, source=data.root)
        return _study_to_out(study_id, result)

    @registry.register(
        'libs.list_studies',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='List finished LIBS studies stored in the session store (oldest first).',
        input_model=EmptyInput,
        output_model=ListStudiesOut,
    )
    def libs_list_studies(_inp: EmptyInput) -> ListStudiesOut:
        entries = [
            SessionEntryOut(**entry)
            for entry in active_store.list_studies()
            if entry['kind'] == 'libs'
        ]
        return ListStudiesOut(studies=entries)

    @registry.register(
        'libs.get_study',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='Return settings, notes, selected lines, and ratio/area tables for a finished study.',
        input_model=StudyIdIn,
        output_model=StudyOut,
    )
    def libs_get_study(inp: StudyIdIn) -> StudyOut:
        result = _get_libs_study(active_store, inp.study_id)
        return _study_to_out(inp.study_id, result)

    @registry.register(
        'libs.unload_study',
        tier=ToolTier.LOOK,
        namespace='libs',
        description='Free a finished LIBS study from the session store (idempotent).',
        input_model=StudyIdIn,
        output_model=UnloadOut,
    )
    def libs_unload_study(inp: StudyIdIn) -> UnloadOut:
        study_id = inp.study_id
        is_libs = any(
            entry['id'] == study_id and entry['kind'] == 'libs'
            for entry in active_store.list_studies()
        )
        unloaded = active_store.unload_study(study_id) if is_libs else False
        return UnloadOut(id=study_id, unloaded=unloaded)

    @registry.register(
        'libs.save_study',
        tier=ToolTier.REPORT,
        namespace='libs',
        description='Write a finished study (CSV tables, settings.json, summary.txt) into an output folder.',
        input_model=SaveStudyIn,
        output_model=SaveStudyOut,
    )
    def libs_save_study(inp: SaveStudyIn) -> SaveStudyOut:
        result = _get_libs_study(active_store, inp.study_id)
        written = result.save(inp.out_dir)
        return SaveStudyOut(
            study_id=inp.study_id,
            out_dir=str(written[0].parent),
            files=[path.name for path in written],
        )
