'''JSON-safe DataFrame serialization shared by tool bindings and FastAPI routes.

Pure pandas / numpy / Pydantic — zero FastAPI, MCP, Streamlit, or matplotlib imports.
'''

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel

Cell = str | int | float | bool | None      # one JSON-safe table cell (NaN / inf -> None)


class TableResponse(BaseModel):
    '''A DataFrame as JSON. `index` has one list per row, so a MultiIndex needs no special case.'''
    index_names: list[str | None]
    index: list[list[Cell]]
    columns: list[Cell]                     # temperatures stay numbers
    data: list[list[Cell]]                  # one list per row


def cell_value(value: Any) -> Cell:
    '''Convert one DataFrame cell value to a strict JSON-safe Python scalar.'''
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, (list, tuple)):
        return '; '.join(str(x) for x in value)
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value if isinstance(value, (bool, int, float, str)) else str(value)


def dataframe_to_table(df: pd.DataFrame) -> TableResponse:
    '''Convert a DataFrame into a JSON-safe `TableResponse`.'''
    index_names = [None if n is None else str(n) for n in df.index.names]
    if isinstance(df.index, pd.MultiIndex):
        index = [[cell_value(v) for v in row] for row in df.index]
    else:
        index = [[cell_value(v)] for v in df.index]

    columns = [cell_value(c) for c in df.columns]
    data = [[cell_value(v) for v in row] for row in df.itertuples(index=False, name=None)]

    return TableResponse(
        index_names=index_names,
        index=index,
        columns=columns,
        data=data,
    )
