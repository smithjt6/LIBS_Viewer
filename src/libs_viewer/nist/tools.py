'''NIST tool bindings for `core.tools.ToolRegistry` (Chunk 2.5).

Registers:
  * Tier 0 (LOOK)      nist.status, nist.elements, nist.strong_lines, nist.lines_near
  * Tier 3 (USER_ONLY) nist.build  — NEVER exposed to MCP (`mcp_tools()` hides Tier 3)

Nothing here imports FastAPI, MCP, Streamlit, or matplotlib.
'''

from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core.paths import data_dir, nist_cache_dir, nist_db_path
from ..core.tools import ToolRegistry, ToolTier
from . import build as nist_build
from . import query as nist_query

NISTSource = Literal['handbook', 'asd']


# --------------------------------------------------------------------------- #
# Pydantic I/O models
# --------------------------------------------------------------------------- #
class EmptyInput(BaseModel):
    model_config = ConfigDict(extra='forbid')


class NISTDbInfoOut(BaseModel):
    path: str
    exists: bool
    size_bytes: int | None = None
    elements: int | None = None
    rows: dict[str, int] | None = None
    error: str | None = None


class NISTStatusOut(BaseModel):
    handbook: NISTDbInfoOut
    asd: NISTDbInfoOut


class NISTElementsOut(BaseModel):
    elements: list[str]


class NISTStrongLinesIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    element: str = Field(min_length=1, description='Chemical symbol, e.g. Ce')
    species: list[str] = Field(default_factory=lambda: ['I', 'II'], description='Ion stages')
    wl_min: float = Field(default=186.0, allow_inf_nan=False, description='Minimum air wavelength (nm)')
    wl_max: float = Field(default=1050.0, allow_inf_nan=False, description='Maximum air wavelength (nm)')
    limit: int | None = Field(default=50, ge=1, description='Max lines returned (strongest first)')


class NISTLineOut(BaseModel):
    species: str
    wavelength_nm: float
    intensity: float | None


class NISTStrongLinesOut(BaseModel):
    element: str
    lines: list[NISTLineOut]


class NISTLinesNearIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    wavelengths: list[float] = Field(min_length=1, description='Observed peak wavelengths (nm)')
    tol: float = Field(default=0.1, gt=0, allow_inf_nan=False, description='Search half-window around each peak (nm)')
    elements: list[str] | None = Field(default=None, description='Restrict to these elements')
    species: list[str] = Field(default_factory=lambda: ['I', 'II'], description='Ion stages')


class NISTLineMatchOut(BaseModel):
    peak_nm: float
    element: str
    species: str
    wavelength_nm: float
    intensity: float | None
    delta_nm: float


class NISTLinesNearOut(BaseModel):
    matches: list[NISTLineMatchOut]


class NISTBuildIn(BaseModel):
    model_config = ConfigDict(extra='forbid')

    source: NISTSource = 'handbook'
    elements: list[str] | None = None
    force_refresh: bool = False
    use_cache: bool = True


class NISTBuildOut(BaseModel):
    source: NISTSource
    status: NISTDbInfoOut


# --------------------------------------------------------------------------- #
# Helper
# --------------------------------------------------------------------------- #
def _safe_float(value: float | None) -> float | None:
    '''A number as a finite float; None for NULL / NaN / inf.'''
    if value is None or not math.isfinite(value):
        return None
    return float(value)


# --------------------------------------------------------------------------- #
# Registration
# --------------------------------------------------------------------------- #
def register_nist_tools(
    registry: ToolRegistry,
    *,
    db_path: str | Path | None = None,
    cache_dir: str | Path | None = None,
) -> None:
    '''Bind all NIST tools onto `registry`, using `db_path` / `cache_dir` (or user defaults).'''
    hb_path = Path(db_path) if db_path is not None else nist_db_path()
    asd_path = (Path(db_path).parent if db_path is not None else data_dir()) / 'nist_asd.sqlite'
    cache_path = Path(cache_dir) if cache_dir is not None else nist_cache_dir()

    # ---- Worked example 1 (Tier 0: LOOK) ---------------------------------- #
    @registry.register(
        'nist.status',
        tier=ToolTier.LOOK,
        namespace='nist',
        description='Check whether local NIST Handbook and ASD databases exist, with row counts.',
        input_model=EmptyInput,
        output_model=NISTStatusOut,
    )
    def nist_status(_inp: EmptyInput) -> NISTStatusOut:
        hb = nist_query.database_info(hb_path)
        asd: dict = {'path': str(asd_path), 'exists': asd_path.is_file()}
        if asd['exists']:
            asd['size_bytes'] = asd_path.stat().st_size
        return NISTStatusOut(handbook=NISTDbInfoOut(**hb), asd=NISTDbInfoOut(**asd))

    # ---- Worked example 2 (Tier 0: LOOK) ---------------------------------- #
    @registry.register(
        'nist.elements',
        tier=ToolTier.LOOK,
        namespace='nist',
        description='List all element symbols available in the local NIST Handbook database.',
        input_model=EmptyInput,
        output_model=NISTElementsOut,
    )
    def nist_elements(_inp: EmptyInput) -> NISTElementsOut:
        return NISTElementsOut(elements=nist_query.elements(hb_path))

    # ---- Line queries & Tier-3 builder ------------------------------------ #
    @registry.register(
        'nist.strong_lines',
        tier=ToolTier.LOOK,
        namespace='nist',
        description='Return the strongest NIST Handbook lines (air nm) for one element.',
        input_model=NISTStrongLinesIn,
        output_model=NISTStrongLinesOut,
    )
    def nist_strong_lines(inp: NISTStrongLinesIn) -> NISTStrongLinesOut:
        '''Return the strongest NIST Handbook lines (air nm) for one element.'''
        wl_min, wl_max = inp.wl_min, inp.wl_max
        if wl_min > wl_max:
            raise ValueError(f'wl_min ({wl_min}) must be <= wl_max ({wl_max})')
        if not inp.species:
            raise ValueError('species list cannot be empty')

        strong_lines_df = nist_query.strong_lines(
            inp.element,
            species=tuple(inp.species),
            wl_range=(wl_min, wl_max),
            db_path=hb_path,
        )
        if inp.limit is not None:
            strong_lines_df = strong_lines_df.head(inp.limit)

        rows = strong_lines_df[['species', 'wavelength_nm', 'intensity']]
        lines = [
            NISTLineOut(species=species, wavelength_nm=wl, intensity=_safe_float(intensity))
            for species, wl, intensity in rows.itertuples(index=False, name=None)
        ]
        return NISTStrongLinesOut(element=inp.element, lines=lines)

    @registry.register(
        'nist.lines_near',
        tier=ToolTier.LOOK,
        namespace='nist',
        description='Find candidate NIST strong lines within `tol` nm of observed peak wavelengths.',
        input_model=NISTLinesNearIn,
        output_model=NISTLinesNearOut,
    )
    def nist_lines_near(inp: NISTLinesNearIn) -> NISTLinesNearOut:
        '''Find candidate NIST strong lines within `tol` nm of observed peak wavelengths.'''
        if not all(math.isfinite(w) for w in inp.wavelengths):
            raise ValueError('wavelengths must all be finite numbers')
        if not inp.species:
            raise ValueError('species list cannot be empty')
        if inp.elements is not None and not inp.elements:
            raise ValueError('elements must be omitted or non-empty')
        lines_near_df = nist_query.lines_near(
            inp.wavelengths,
            tol=inp.tol,
            elements=inp.elements,
            species=tuple(inp.species),
            db_path=hb_path,
        )
        rows = lines_near_df[
            ['peak_nm', 'element', 'species', 'wavelength_nm', 'intensity', 'delta_nm']]
        matches = [
            NISTLineMatchOut(peak_nm=peak, element=element, species=species, wavelength_nm=wl,
                             intensity=_safe_float(intensity), delta_nm=delta)
            for peak, element, species, wl, intensity, delta
            in rows.itertuples(index=False, name=None)
        ]
        return NISTLinesNearOut(matches=matches)

    @registry.register(
        'nist.build',
        tier=ToolTier.USER_ONLY,
        namespace='nist',
        description='User-only (Tier 3): build or refresh the local NIST database from NIST pages.',
        input_model=NISTBuildIn,
        output_model=NISTBuildOut,
    )
    def nist_build_tool(inp: NISTBuildIn) -> NISTBuildOut:
        '''Build or refresh the local NIST database from NIST pages.'''
        if inp.source == 'asd':
            raise NotImplementedError('NIST ASD builder not implemented yet')

        if inp.elements is not None:
            if not inp.elements:
                raise ValueError('elements list cannot be empty')
            unknown_elements = set(inp.elements) - nist_build.NIST_ELEMENTS.keys()
            if unknown_elements:
                raise ValueError(f'Unknown elements: {sorted(unknown_elements)}')

        nist_build.build_database(
            db_path=hb_path,
            elements=inp.elements,
            force_refresh=inp.force_refresh,
            cache_dir=cache_path,
            use_cache=inp.use_cache,
        )
        return NISTBuildOut(
            source=inp.source,
            status=NISTDbInfoOut(**nist_query.database_info(hb_path)),
        )
