'''Optical spectroscopy /api/nist/... routes (Handbook now, ASD placeholder ready).'''

from __future__ import annotations

import math
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, status

from ...core.jobs import TERMINAL_STATES, JobRunner
from ...core.paths import data_dir, nist_cache_dir, nist_db_path
from ...nist import build as nist_build
from ...nist import query as nist_query
from ..schemas import (
    JobSubmittedResponse,
    NISTAtomicDataResponse,
    NISTAtomicRecord,
    NISTBuildRequest,
    NISTDatabaseStatus,
    NISTElementsResponse,
    NISTLineRecord,
    NISTLinesResponse,
    NISTSource,
    NISTStatusResponse,
)

router = APIRouter(prefix='/nist', tags=['nist'])


def _handbook_path(request: Request) -> Path:
    override = request.app.state.db_path
    return Path(override) if override is not None else nist_db_path()


def _asd_path(request: Request) -> Path:
    override = request.app.state.db_path
    base = Path(override).parent if override is not None else data_dir()
    return base / 'nist_asd.sqlite'


def _cache_path(request: Request) -> Path:
    override = request.app.state.cache_dir
    return Path(override) if override is not None else nist_cache_dir()


@router.get('/status', response_model=NISTStatusResponse)
def nist_status(request: Request) -> NISTStatusResponse:
    '''Status and row counts for local NIST databases (never raises if missing).'''
    hb_info = nist_query.database_info(_handbook_path(request))
    asd_file = _asd_path(request)
    asd_info: dict = {'path': str(asd_file), 'exists': asd_file.is_file()}
    if asd_info['exists']:
        asd_info['size_bytes'] = asd_file.stat().st_size
    return NISTStatusResponse(
        handbook=NISTDatabaseStatus(**hb_info),
        asd=NISTDatabaseStatus(**asd_info),
    )


@router.get('/elements', response_model=NISTElementsResponse)
def nist_elements(request: Request) -> NISTElementsResponse:
    '''Symbols of every element present in the local NIST Handbook database.'''
    return NISTElementsResponse(elements=nist_query.elements(_handbook_path(request)))


def _finite_float(value: object) -> float | None:
    if value is None:
        return None
    f = float(value)
    return f if math.isfinite(f) else None


def _clean_int(value: object) -> int | None:
    f = _finite_float(value)
    return int(f) if f is not None else None


@router.get('/atomic-data', response_model=NISTAtomicDataResponse)
def nist_atomic_data(
    request: Request,
    element: str | None = Query(default=None, min_length=1, description='Optional element symbol'),
) -> NISTAtomicDataResponse:
    '''Handbook Table 1 atomic weights, ground states, and ionization energies (I and II).'''
    df = nist_query.atomic_data(element=element, db_path=_handbook_path(request))
    records = [
        NISTAtomicRecord(
            species=str(row.species),
            element=str(row.element),
            ion_stage=None if row.ion_stage is None else str(row.ion_stage),
            atomic_number=_clean_int(row.atomic_number),
            atomic_weight=_finite_float(row.atomic_weight),
            ground_config=None if row.ground_config is None else str(row.ground_config),
            ground_term=None if row.ground_term is None else str(row.ground_term),
            ground_j=None if row.ground_j is None else str(row.ground_j),
            ground_g=_clean_int(row.ground_g),
            ionization_energy_eV=_finite_float(row.ionization_energy_eV),
            ionization_energy_cm1=_finite_float(row.ionization_energy_cm1),
        )
        for row in df.itertuples(index=False)
    ]
    return NISTAtomicDataResponse(records=records)


@router.get('/lines', response_model=NISTLinesResponse)
def nist_lines(
    request: Request,
    element: str = Query(..., min_length=1, description='Element symbol, e.g. Ce'),
    source: NISTSource = Query(default='handbook', description='Line database source'),
    species: list[str] = Query(default=['I', 'II'], description='Ion stages to include'),
    wl_min: float = Query(default=186.0, description='Minimum wavelength (nm)'),
    wl_max: float = Query(default=1050.0, description='Maximum wavelength (nm)'),
) -> NISTLinesResponse:
    '''Strong lines of one element (air wavelengths in nm) for client-side filtering.'''
    if source == 'asd':
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail='NIST ASD database queries are not implemented yet',
        )
    if wl_min > wl_max:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f'wl_min ({wl_min}) must be <= wl_max ({wl_max})')
    if not species:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            'species must contain at least one ion stage')

    df = nist_query.strong_lines(
        element,
        species=tuple(species),
        wl_range=(wl_min, wl_max),
        db_path=_handbook_path(request),
    )
    records = []
    for sp, inten, wl in df[['species', 'intensity', 'wavelength_nm']].itertuples(index=False):
        inten_val = None if (inten is None or not math.isfinite(float(inten))) else float(inten)
        records.append(NISTLineRecord(
            species=str(sp),
            wavelength_nm=float(wl),
            intensity=inten_val,
        ))
    return NISTLinesResponse(element=element, source=source, lines=records)


@router.post('/build', response_model=JobSubmittedResponse, status_code=status.HTTP_202_ACCEPTED)
def start_nist_build(body: NISTBuildRequest, request: Request) -> JobSubmittedResponse:
    '''
    Tier 3 (user-only, UI/CLI only): start a background job building or refreshing the
    local NIST database. Returns `job_id`; monitor progress via `/api/core/jobs/{job_id}/events`.
    '''
    if body.source == 'asd':
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail='NIST ASD database builder is not implemented yet',
        )
    if body.elements is not None:
        if len(body.elements) == 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                'elements must be omitted or non-empty')
        unknown = [el for el in body.elements if el not in nist_build.NIST_ELEMENTS]
        if unknown:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f'unknown NIST element symbol(s): {unknown}')

    db_path = _handbook_path(request)
    cache_dir = _cache_path(request)
    runner: JobRunner = request.app.state.runner

    def _build_job(progress, cancel_event):
        nist_build.build_database(
            db_path=db_path,
            elements=body.elements,
            force_refresh=body.force_refresh,
            cache_dir=cache_dir,
            use_cache=body.use_cache,
            progress=progress,
            cancel_event=cancel_event,
        )
        # Return only lightweight status metadata so JobRunner stays out of the RAM budget.
        return nist_query.database_info(db_path)

    # One build at a time: two would write the same SQLite file and refetch the same pages.
    # The lock makes "is one active?" and "submit" a single step.
    with request.app.state.nist_build_lock:
        active = [j for j in runner.list_jobs()
                  if j.kind == 'nist.build' and j.state not in TERMINAL_STATES]
        if active:
            raise HTTPException(status.HTTP_409_CONFLICT,
                                f'A NIST build is already {active[0].state} (job {active[0].job_id})')
        job_id = runner.submit(_build_job, kind='nist.build')
    snap = runner.status(job_id)
    return JobSubmittedResponse(job_id=job_id, kind=snap.kind, state=snap.state)
