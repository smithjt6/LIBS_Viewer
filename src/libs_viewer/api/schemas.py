'''Pydantic v2 request/response schemas for the local FastAPI API (Chunks 2.3-2.4).

Used both for runtime validation and to generate clean OpenAPI / TypeScript types.
'''

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core.jobs import JobState
from ..core.tables import Cell, TableResponse
from ..libs import LIBSRecipe, SpectrumView


# --------------------------------------------------------------------------- #
# Core (/api/core/...)
# --------------------------------------------------------------------------- #
class PathsInfo(BaseModel):
    data_dir: str
    nist_db: str
    nist_cache: str


class SessionBucketCounts(BaseModel):
    datasets: int
    studies: int


class SessionLimits(BaseModel):
    max_datasets: int
    max_studies: int
    max_bytes: int | None


class SessionStatsResponse(BaseModel):
    counts_by_bucket: SessionBucketCounts
    counts_by_kind: dict[str, int]
    total_estimated_bytes: int
    over_budget: bool
    limits: SessionLimits


class CoreStatusResponse(BaseModel):
    version: str
    paths: PathsInfo
    session: SessionStatsResponse


class JobStatusResponse(BaseModel):
    job_id: str
    kind: str
    state: JobState
    done: int
    total: int
    message: str
    error: str | None
    created: float
    started: float | None
    finished: float | None
    seq: int
    result: Any = None
    result_error: str | None = None   # set (and result None) when the job's value is not JSON


class JobListResponse(BaseModel):
    jobs: list[JobStatusResponse]


class JobSubmittedResponse(BaseModel):
    job_id: str
    kind: str
    state: JobState


class ToolSchemaInfo(BaseModel):
    name: str
    tier: int
    tier_name: str
    namespace: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]


class ToolListResponse(BaseModel):
    tools: list[ToolSchemaInfo]


# --------------------------------------------------------------------------- #
# NIST (/api/nist/...)
# --------------------------------------------------------------------------- #
NISTSource = Literal['handbook', 'asd']


class NISTDatabaseStatus(BaseModel):
    path: str
    exists: bool
    size_bytes: int | None = None
    elements: int | None = None
    rows: dict[str, int] | None = None
    error: str | None = None        # file exists but is not a usable database


class NISTStatusResponse(BaseModel):
    handbook: NISTDatabaseStatus
    asd: NISTDatabaseStatus


class NISTElementsResponse(BaseModel):
    elements: list[str]


class NISTLineRecord(BaseModel):
    species: str
    wavelength_nm: float
    intensity: float | None


class NISTLinesResponse(BaseModel):
    element: str
    source: NISTSource
    lines: list[NISTLineRecord]


class NISTAtomicRecord(BaseModel):
    species: str
    element: str
    ion_stage: str | None = None
    atomic_number: int | None = None
    atomic_weight: float | None = None
    ground_config: str | None = None
    ground_term: str | None = None
    ground_j: str | None = None
    ground_g: int | None = None
    ionization_energy_eV: float | None = None
    ionization_energy_cm1: float | None = None


class NISTAtomicDataResponse(BaseModel):
    records: list[NISTAtomicRecord]


class NISTBuildRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    source: NISTSource = 'handbook'
    elements: list[str] | None = None
    force_refresh: bool = False
    use_cache: bool = True


# --------------------------------------------------------------------------- #
# LIBS (/api/libs/...)
# --------------------------------------------------------------------------- #
# Cell and TableResponse live in core/tables.py so tool bindings and FastAPI share them.


class DatasetLoadRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    path: str = Field(min_length=1, description='A .tdms file, a folder, or a .csv/.xlsx/.xlsm manifest')
    folder: str | None = Field(default=None, description='Manifests only: the folder its file paths '
                                                         "are relative to (default: the manifest's)")
    recursive: bool = Field(default=False, description='Folders only: include subfolders')
    label: str | None = None


class DatasetResponse(BaseModel):
    dataset_id: str
    label: str | None
    source: str | None
    files: list[str]                    # keys for .../files/{file_key}/...; URL-encode them
    overview: TableResponse
    warnings: list[str]
    has_manifest: bool


class SessionEntryInfo(BaseModel):
    '''One stored dataset or study (`SessionStore` Entry.info() without the recency counter).'''
    id: str
    kind: str
    label: str | None
    source: str | None
    nbytes: int
    created: float


class DatasetListResponse(BaseModel):
    datasets: list[SessionEntryInfo]


class StudyListResponse(BaseModel):
    studies: list[SessionEntryInfo]


class UnloadResponse(BaseModel):
    id: str
    unloaded: bool                      # False if it was not loaded (already unloaded or evicted)


class ManifestRow(BaseModel):
    '''One file of a draft manifest; labels are None until filled in.'''
    model_config = ConfigDict(extra='forbid')

    file: str
    element: str | None = None
    sample: str | None = None
    temperature: int | float | None = None
    use_columns: list[str] | None = None    # None = choose automatically


class DraftManifestFillRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    pattern: str = Field(min_length=1, description="e.g. '{element}/{sample}/*{temperature}*'")
    temperatures: list[float] | None = None


class DraftManifestResponse(BaseModel):
    rows: list[ManifestRow]             # one per loaded file, in load order
    missing: dict[str, list[str]]       # core.manifest.missing_labels: {} = ready to run


class BaselineParamInfo(BaseModel):
    '''One parameter of a baseline method, with hints for the UI control.'''
    model_config = ConfigDict(extra='allow')    # future hints from baseline_methods_info()

    name: str
    type: Literal['int', 'float']
    default: int | float
    min: int | float | None = None
    max: int | float | None = None
    step: int | float | None = None
    scale: str | None = None
    options: list[int | float] | None = None


class BaselineMethodInfo(BaseModel):
    name: str
    description: str
    defaults: dict[str, int | float]
    params: list[BaselineParamInfo]


class BaselineMethodsResponse(BaseModel):
    methods: list[BaselineMethodInfo]


class FileSummaryResponse(BaseModel):
    '''`libs.describe_file` output.'''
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


class BaselineFitRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    method: str = 'snip'
    params: dict[str, int | float] = Field(default_factory=dict)
    view: SpectrumView = 'mean'
    max_shots: int | None = Field(default=None, ge=1, description='single_shot only')
    thin_minmax: int | None = Field(default=None, ge=1, description='Buckets; the response keeps '
                                                                    'min and max of each')


class StudySubmitRequest(BaseModel):
    '''
    Start a study on a loaded dataset. File labels come from `manifest_rows` or `pattern`, or,
    with neither, from the manifest the dataset was loaded with.
    '''
    model_config = ConfigDict(extra='forbid')

    dataset_id: str
    recipe: LIBSRecipe = Field(default_factory=LIBSRecipe)
    manifest_rows: list[ManifestRow] | None = None
    pattern: str | None = None
    temperatures: list[float] | None = None
    elements: list[str] | None = None
    label: str | None = None

    @model_validator(mode='after')
    def _one_label_source(self) -> 'StudySubmitRequest':
        if self.manifest_rows is not None and self.pattern is not None:
            raise ValueError('give manifest_rows or pattern, not both')
        return self


class StudyTables(BaseModel):
    plan: TableResponse
    overview: TableResponse
    areas: TableResponse
    r_direct: TableResponse
    r_rel: TableResponse
    scatter: TableResponse              # no rows when the recipe has scatter=False


class StudyResponse(BaseModel):
    study_id: str
    settings: dict[str, Any]
    notes: list[str]
    samples: list[str]
    temperatures: dict[str, list[float]]        # {sample: sorted}; choices for .../spectrum
    lines: dict[str, dict[str, float]]          # {sample: {label: nm}}
    skipped_lines: dict[str, list[str]]
    line_tables: dict[str, TableResponse]       # {element: table}
    tables: StudyTables
