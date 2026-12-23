'''
Provides a LIBSRecipe inheriting from BaseModel class with Schema version.

This is used to validate baseline and baseline params via baseline settings automatically.
LIBSRecipe.from_settings(dict) handles both the new and legacy v0.2.0 settings.json files.
run_study(..., recipe=...) accepts it optionally (100% backward-compatible with existing kwargs)
and writes schema_version + instrument into settings.json.
'''

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .analysis import TOTAL, TOTAL_EXCL
from .processing import baseline_settings

SCHEMA_VERSION = 1


class LIBSRecipe(BaseModel):
    '''
    Typed, versioned description of how a LIBS temperature study is analysed.

    One schema drives the Inspect -> Study handoff in the UI, saved `settings.json`
    provenance files, the internal FastAPI backend, and future MCP tools.
    '''
    model_config = ConfigDict(extra='forbid')

    schema_version: int = Field(default=SCHEMA_VERSION, ge=1, le=SCHEMA_VERSION)
    instrument: Literal['libs'] = 'libs'
    baseline: str = 'snip'
    baseline_params: dict[str, int | float] = Field(default_factory=dict)
    lines: dict[str, list[float] | dict[str, float]] | None = None
    ref: float = Field(default=300.0, allow_inf_nan=False)
    n_lines: int = Field(default=4, ge=1)
    min_prominence: float = Field(default=0.25, ge=0, allow_inf_nan=False)
    interferents: list[str] | None = None
    total_row: Literal['Total', 'Total (excl. sat.)'] = TOTAL_EXCL
    scatter: bool = True

    @model_validator(mode='after')
    def _validate_and_fill_defaults(self) -> 'LIBSRecipe':
        # Validate baseline method & parameter names, and populate omitted defaults.
        self.baseline_params = baseline_settings(self.baseline, self.baseline_params)
        # Treat an empty lines mapping the same as None (automatic NIST selection).
        if self.lines is not None and len(self.lines) == 0:
            self.lines = None
        if self.interferents is not None and len(self.interferents) == 0:
            self.interferents = None
        return self

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any]) -> 'LIBSRecipe':
        '''
        Build a `LIBSRecipe` from a `StudyResult.settings` dict or loaded `settings.json`.
        Handles both current files (`schema_version` + `instrument`) and legacy files without a
        `schema_version` (version 0). Keys that are missing or null take the model's defaults;
        a file written by a newer schema raises instead of being half understood.
        '''
        values = {name: settings[name] for name in cls.model_fields
                  if name != 'lines' and settings.get(name) is not None}
        if values.get('schema_version') == 0:
            values['schema_version'] = SCHEMA_VERSION
        # In a saved settings.json 'lines' is what each *sample* measured; the per-element choice
        # is 'chosen_lines'. Only a bare recipe dict (no provenance keys) has per-element 'lines'.
        saved = 'chosen_lines' in settings or 'libs_viewer' in settings
        values['lines'] = settings.get('chosen_lines' if saved else 'lines')
        return cls(**values)

    def to_run_study_kwargs(self) -> dict[str, Any]:
        '''Keyword arguments matching `run_study(...)`.'''
        return {
            'baseline': self.baseline,
            'baseline_params': dict(self.baseline_params),
            'lines': self.lines,
            'ref': self.ref,
            'n_lines': self.n_lines,
            'min_prominence': self.min_prominence,
            'interferents': list(self.interferents) if self.interferents is not None else None,
            'total_row': self.total_row,
            'scatter': self.scatter,
        }
