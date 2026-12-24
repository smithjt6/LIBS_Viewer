'''Pydantic v2 request/response schemas for the local FastAPI API (Chunk 2.3).

Used both for runtime validation and to generate clean OpenAPI / TypeScript types.
'''

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ..core.jobs import JobState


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


class NISTBuildRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    source: NISTSource = 'handbook'
    elements: list[str] | None = None
    force_refresh: bool = False
    use_cache: bool = True
