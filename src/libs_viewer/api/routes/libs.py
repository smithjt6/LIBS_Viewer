'''LIBS /api/libs/... routes: datasets, inspection, baselines and studies (Chunk 2.4).

Every route is a plain `def`, so FastAPI runs it in its thread pool and loading or fitting never
blocks the event loop. File keys contain '/' (`Ce/1_wt%/Ce1_300C.tdms`), hence `{file_key:path}`.

Status codes: 404 unknown dataset / study / file key / sample / temperature, 400 a request the
library rejects (bad path, pattern, baseline method, incomplete manifest), 422 schema validation.
'''

from __future__ import annotations

import math
import warnings
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException, Query, Request, Response, status

from ...core.jobs import JobRunner
from ...core.manifest import draft_manifest, labelled_rows, missing_labels
from ...libs import (
    LIBSFile,
    LoadLIBSData,
    SpectrumView,
    StudyResult,
    baseline_methods_info,
    baseline_settings,
    describe_file,
    global_baseline,
    guess_labels,
    mask_ranges,
    run_study,
    saturated_pixels,
    select_spectra,
)
from ...libs.plan import MANIFEST_SUFFIXES
from ..binary import FRAME_MEDIA_TYPE, encode_float32_frame, thin_series
from ..cache import BaselineKey
from ..schemas import (
    BaselineFitRequest,
    BaselineMethodsResponse,
    DatasetListResponse,
    DatasetLoadRequest,
    DatasetResponse,
    DraftManifestFillRequest,
    DraftManifestResponse,
    FileSummaryResponse,
    JobSubmittedResponse,
    ManifestRow,
    SessionEntryInfo,
    StudyListResponse,
    StudyResponse,
    StudySubmitRequest,
    StudyTables,
    TableResponse,
    UnloadResponse,
)

router = APIRouter(prefix='/libs', tags=['libs'])

# Binary responses have no Pydantic model; this puts their media type into the OpenAPI schema.
_FRAME_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {'description': 'Float32 frame, see api/binary.py',
          'content': {FRAME_MEDIA_TYPE: {'schema': {'type': 'string', 'format': 'binary'}}}}}

_ZIP_RESPONSE: dict[int | str, dict[str, Any]] = {
    200: {'description': 'Everything StudyResult.save() writes',
          'content': {'application/zip': {'schema': {'type': 'string', 'format': 'binary'}}}}}


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _dataset(request: Request, dataset_id: str) -> LoadLIBSData:
    '''The loaded LIBS dataset, or 404 (also for another instrument's dataset).'''
    try:
        data = request.app.state.store.get_dataset(dataset_id)
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Unknown dataset {dataset_id}') from None
    if not isinstance(data, LoadLIBSData):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Dataset {dataset_id} is not a LIBS dataset')
    return data


def _file(data: LoadLIBSData, file_key: str) -> LIBSFile:
    '''One file of a dataset, or 404.'''
    try:
        return data[file_key]
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Unknown file {file_key}') from None


def _study(request: Request, study_id: str) -> StudyResult:
    '''The finished LIBS study, or 404.'''
    try:
        result = request.app.state.store.get_study(study_id)
    except KeyError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Unknown study {study_id}') from None
    if not isinstance(result, StudyResult):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Study {study_id} is not a LIBS study')
    return result


def _table(df: pd.DataFrame) -> TableResponse:
    '''A DataFrame as JSON-safe cells: numpy scalars -> Python, NaN / inf -> None, lists -> '; ' text.'''
    index_names = [None if n is None else str(n) for n in df.index.names]
    if isinstance(df.index, pd.MultiIndex):
        index = [[_cell(v) for v in row] for row in df.index]
    else:
        index = [[_cell(v)] for v in df.index]

    columns = [_cell(c) for c in df.columns]
    data = [[_cell(v) for v in row] for row in df.itertuples(index=False, name=None)]

    return TableResponse(
        index_names=index_names,
        index=index,
        columns=columns,
        data=data,
    )


def _cell(value: Any) -> Any:
    '''Convert one DataFrame cell value to a JSON-safe scalar.'''
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        return '; '.join(str(x) for x in value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value if isinstance(value, (bool, int, float, str)) else str(value)


def _frame(wl: np.ndarray, series: Mapping[str, np.ndarray],
           saturated_ranges_nm: Iterable[tuple[float, float]], max_buckets: int | None) -> Response:
    '''A Float32 frame response, thinned first if `max_buckets` is given.'''
    thinned = False
    if max_buckets is not None:
        wl, series, thinned = thin_series(wl, series, max_buckets)
    return Response(
        content=encode_float32_frame(wl, series, saturated_ranges_nm=saturated_ranges_nm, thinned=thinned),
        media_type=FRAME_MEDIA_TYPE,
    )


def _saturated_ranges(f: LIBSFile) -> list[tuple[float, float]]:
    '''Ranges clipped in any stored spectrum, on the full axis (as in the file summary).'''
    return mask_ranges(f.wavelengths, saturated_pixels(f).to_numpy().any(axis=1))


# --------------------------------------------------------------------------- #
# Datasets
# --------------------------------------------------------------------------- #
@router.post('/datasets', response_model=DatasetResponse, status_code=status.HTTP_201_CREATED)
def load_dataset(body: DatasetLoadRequest, request: Request) -> DatasetResponse:
    '''Load a `.tdms` file, folder, or manifest into the session store.'''
    path = Path(body.path)
    try:
        # load_lock serializes warnings.catch_warnings(), which mutates global warning filters.
        with request.app.state.load_lock, warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter('always')
            if path.suffix.lower() in MANIFEST_SUFFIXES:
                data = LoadLIBSData(body.folder, manifest=path)
            else:
                data = LoadLIBSData(path, recursive=body.recursive)
    except (OSError, ValueError) as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from None

    if not data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail=f'No .tdms files loaded from {path}')

    dataset_id = request.app.state.store.put_dataset(
        data, kind='libs', label=body.label, source=body.path,
    )

    return DatasetResponse(
        dataset_id=dataset_id,
        label=body.label,
        source=body.path,
        files=list(data),
        overview=_table(data.overview()),
        warnings=[str(warning.message) for warning in caught_warnings],
        has_manifest=data.manifest is not None,
    )


@router.get('/datasets', response_model=DatasetListResponse)
def list_datasets(request: Request) -> DatasetListResponse:
    '''List loaded LIBS datasets, least recently used first.'''
    datasets = [
        SessionEntryInfo(**entry)
        for entry in request.app.state.store.list_datasets()
        if entry['kind'] == 'libs'
    ]
    return DatasetListResponse(datasets=datasets)


@router.delete('/datasets/{dataset_id}', response_model=UnloadResponse)
def unload_dataset(dataset_id: str, request: Request) -> UnloadResponse:
    '''Free a LIBS dataset and its cached baselines. Idempotent (`unloaded=False` if absent).'''
    store = request.app.state.store
    # Only touch LIBS entries so another instrument's dataset cannot be unloaded from /api/libs.
    is_libs = any(
        entry['id'] == dataset_id and entry['kind'] == 'libs'
        for entry in store.list_datasets()
    )
    unloaded = store.unload_dataset(dataset_id) if is_libs else False
    # Always evict cached fits too, in case the dataset was already LRU-evicted from `store`.
    request.app.state.baseline_cache.evict_dataset(dataset_id)
    return UnloadResponse(id=dataset_id, unloaded=unloaded)


@router.post('/datasets/{dataset_id}/draft-manifest/fill', response_model=DraftManifestResponse)
def fill_draft_manifest(dataset_id: str, body: DraftManifestFillRequest,
                        request: Request) -> DraftManifestResponse:
    '''Suggest element / sample / temperature labels from the file names, for the user to check.'''
    data = _dataset(request, dataset_id)
    try:
        guess = guess_labels(data, body.pattern, body.temperatures)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from None
    draft = draft_manifest(data, prefill=guess)
    # _cell: pandas stores the temperature of an unmatched file as NaN, which JSON cannot hold
    rows = [ManifestRow(**{str(name): _cell(value) for name, value in row.items()})
            for row in draft.to_dict('records')]
    return DraftManifestResponse(rows=rows, missing=missing_labels(draft))


# --------------------------------------------------------------------------- #
# Inspection and baselines
# --------------------------------------------------------------------------- #
@router.get('/baselines', response_model=BaselineMethodsResponse, response_model_exclude_unset=True)
def list_baselines() -> BaselineMethodsResponse:
    '''Every registered baseline method with its parameters and UI hints.'''
    return BaselineMethodsResponse.model_validate({'methods': baseline_methods_info()})


@router.get('/datasets/{dataset_id}/files/{file_key:path}/summary', response_model=FileSummaryResponse)
def file_summary(dataset_id: str, file_key: str, request: Request) -> FileSummaryResponse:
    '''Return layout, acquisition parameters, and saturation summary for one file.'''
    f = _file(_dataset(request, dataset_id), file_key)
    return FileSummaryResponse(**describe_file(f, key=file_key))


@router.get('/datasets/{dataset_id}/files/{file_key:path}/spectrum',
            response_class=Response, responses=_FRAME_RESPONSE)
def file_spectrum(
    dataset_id: str,
    file_key: str,
    request: Request,
    view: SpectrumView = Query(default='mean'),
    max_shots: int | None = Query(default=None, ge=1, description='single_shot only'),
    max_buckets: int | None = Query(default=None, ge=1, alias='thin_minmax',
                                    description='Thin to the min and max of this many buckets'),
) -> Response:
    '''Per-shot spectra of one file as a Float32 frame, series named as in `select_spectra`.'''
    f = _file(_dataset(request, dataset_id), file_key)
    series = select_spectra(f, view, max_shots=max_shots)
    return _frame(f.wavelengths, series, _saturated_ranges(f), max_buckets)


@router.post('/datasets/{dataset_id}/files/{file_key:path}/baseline',
             response_class=Response, responses=_FRAME_RESPONSE)
def fit_file_baseline(dataset_id: str, file_key: str, body: BaselineFitRequest,
                      request: Request) -> Response:
    '''
    Fit (or fetch from the cache) the continuum of each selected series, as a Float32 frame with
    two series per spectrum: `baseline:<name>` and `corrected:<name>`, in that order.
    '''
    f = _file(_dataset(request, dataset_id), file_key)
    cache = request.app.state.baseline_cache
    wl = f.wavelengths
    series: dict[str, np.ndarray] = {}
    try:
        # The full settings, so {} and the spelled-out defaults share a cache entry.
        settings = baseline_settings(body.method, body.params)
        for name, y in select_spectra(f, body.view, max_shots=body.max_shots).items():
            key = BaselineKey(dataset_id, file_key, body.view, name, body.method,
                              tuple(sorted(settings.items())))
            # Bind `y` by default arg so the closure never depends on loop timing.
            corrected, baseline = cache.get_or_fit(
                key, lambda y=y: global_baseline(wl, y, method=body.method, **settings),
            )
            series[f'baseline:{name}'] = baseline
            series[f'corrected:{name}'] = corrected
    except ValueError as e:         # unknown method / parameter, or a value the fit rejects
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from None
    return _frame(wl, series, _saturated_ranges(f), body.thin_minmax)


# --------------------------------------------------------------------------- #
# Studies
# --------------------------------------------------------------------------- #
@router.post('/studies', response_model=JobSubmittedResponse, status_code=status.HTTP_202_ACCEPTED)
def submit_study(body: StudySubmitRequest, request: Request) -> JobSubmittedResponse:
    '''
    Run a study in the background. Follow `/api/core/jobs/{job_id}/events`; the finished job's
    result is `{"study_id": ...}`.
    '''
    data = _dataset(request, body.dataset_id)

    # 1. Labels: the request's rows, else a pattern, else the manifest the dataset came with.
    manifest: pd.DataFrame | None = None
    if body.manifest_rows is not None:
        manifest = pd.DataFrame([row.model_dump() for row in body.manifest_rows],
                                columns=list(ManifestRow.model_fields))
    elif body.pattern is None:
        if data.labels is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail='No labels: give manifest_rows or a pattern, or load a manifest')
        manifest = data.labels.reset_index()
    if manifest is not None:
        gaps = missing_labels(manifest)
        if gaps:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                                detail=f'Labels missing (column: files): {gaps}')
        manifest = labelled_rows(manifest)      # files left blank are not part of the study

    # 2. The worker runs after this request is over, so take what it needs from `request` now.
    store = request.app.state.store
    db_path = request.app.state.db_path
    runner: JobRunner = request.app.state.runner

    def _study_job(progress, cancel_event):
        result = run_study(data.root, elements=body.elements, pattern=body.pattern, manifest=manifest,
                           temperatures=body.temperatures, recipe=body.recipe, db_path=db_path,
                           progress=progress, cancel_event=cancel_event)
        # Only the id: the StudyResult itself belongs to the store's memory budget.
        return {'study_id': store.put_study(result, kind='libs', label=body.label, source=data.root)}

    # 3. Queue it.
    job_id = runner.submit(_study_job, kind='libs.study')
    snap = runner.status(job_id)
    return JobSubmittedResponse(job_id=job_id, kind=snap.kind, state=snap.state)


@router.get('/studies', response_model=StudyListResponse)
def list_studies(request: Request) -> StudyListResponse:
    '''List finished LIBS studies, least recently used first.'''
    studies = [
        SessionEntryInfo(**entry)
        for entry in request.app.state.store.list_studies()
        if entry['kind'] == 'libs'
    ]
    return StudyListResponse(studies=studies)


@router.get('/studies/{study_id}', response_model=StudyResponse)
def get_study(study_id: str, request: Request) -> StudyResponse:
    '''Settings, notes, lines and every table of a finished study.'''
    result = _study(request, study_id)
    return StudyResponse(
        study_id=study_id,
        settings=result.settings,
        notes=result.notes,
        samples=result.samples,
        temperatures={sample: sorted(spectra) for sample, spectra in result.spectra.items()},
        lines=result.lines,
        skipped_lines=result.skipped_lines,
        line_tables={element: _table(table) for element, table in result.line_tables.items()},
        tables=StudyTables(
            plan=_table(result.plan),
            overview=_table(result.overview),
            areas=_table(result.areas),
            r_direct=_table(result.r_direct),
            r_rel=_table(result.r_rel),
            scatter=_table(result.scatter),
        ),
    )


@router.delete('/studies/{study_id}', response_model=UnloadResponse)
def unload_study(study_id: str, request: Request) -> UnloadResponse:
    '''Free a finished LIBS study. Idempotent (`unloaded=False` if absent).'''
    store = request.app.state.store
    # Only touch LIBS entries so another instrument's study cannot be unloaded from /api/libs.
    is_libs = any(
        entry['id'] == study_id and entry['kind'] == 'libs'
        for entry in store.list_studies()
    )
    unloaded = store.unload_study(study_id) if is_libs else False
    return UnloadResponse(id=study_id, unloaded=unloaded)


@router.get('/studies/{study_id}/spectrum', response_class=Response, responses=_FRAME_RESPONSE)
def study_spectrum(
    study_id: str,
    request: Request,
    sample: str = Query(...),
    temperature: float | None = Query(default=None, description='Default: every temperature'),
    baseline: bool = Query(default=False, description="Add the study's own baseline fits"),
    max_buckets: int | None = Query(default=None, ge=1, alias='thin_minmax'),
) -> Response:
    '''
    Mean per-shot spectra of one sample, one series per temperature named `f'{t:g}'` in rising
    order. With `baseline`, all `baseline:<t>` / `corrected:<t>` pairs follow. Saturated ranges
    are the sample's mask (`result.masks`).
    '''
    result = _study(request, study_id)
    spectra = result.spectra.get(sample)
    if spectra is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'Unknown sample {sample}')
    if temperature is not None and temperature not in spectra:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail=f'{sample} has no spectrum at {temperature:g}')
    temperatures = sorted(spectra) if temperature is None else [temperature]

    series = {f'{t:g}': spectra[t] for t in temperatures}
    if baseline:
        method, params = result.settings['baseline'], result.settings['baseline_params']
        for t in temperatures:
            corrected, fitted = global_baseline(result.wl, spectra[t], method=method, **params)
            series[f'baseline:{t:g}'] = fitted
            series[f'corrected:{t:g}'] = corrected
    return _frame(result.wl, series, mask_ranges(result.wl, result.masks[sample]), max_buckets)


@router.get('/studies/{study_id}/export.zip', response_class=Response, responses=_ZIP_RESPONSE)
def export_study(study_id: str, request: Request) -> Response:
    '''The study's CSV tables, settings.json and summary.txt as a zip attachment.'''
    content = _study(request, study_id).to_zip()
    return Response(
        content=content,
        media_type='application/zip',
        headers={'Content-Disposition': f'attachment; filename="libs_study_{study_id[:8]}.zip"'},
    )
