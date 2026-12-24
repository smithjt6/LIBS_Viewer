'''Tier 0-3 tool registry shared by the local FastAPI API and future MCP server (Chunk 2.2).

Every tool declares a Pydantic input model, a Pydantic output model, a namespace
('core' | 'nist' | 'libs' | 'icpms'), and an access tier from the CONOPS in README.md:

    0  LOOK       Read-only queries, no heavy computation
    1  ANALYSE    Compute and return results; no files written
    2  REPORT     Write new files to the output folder only
    3  USER_ONLY  User only (UI / CLI): NIST DB builds, cache/defaults, benchmarks

Tier 3 tools are never served to MCP: `mcp_tools()` and any lookup with
`max_tier=MCP_MAX_TIER` treat Tier 3 tools as non-existent (raising KeyError).
Lookups fail closed: `max_tier` defaults to `MCP_MAX_TIER`, so a caller that forgets it
cannot reach Tier 3. UI / CLI code must ask for `max_tier=ToolTier.USER_ONLY` explicitly.

Nothing in this module imports FastAPI, MCP, Streamlit, or matplotlib.
'''

from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import IntEnum
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

ToolNamespace = Literal['core', 'nist', 'libs', 'icpms']
VALID_NAMESPACES: tuple[ToolNamespace, ...] = ('core', 'nist', 'libs', 'icpms')


class ToolTier(IntEnum):
    '''Access tier controlling who may invoke a tool (see README.md CONOPS).'''
    LOOK = 0
    ANALYSE = 1
    REPORT = 2
    USER_ONLY = 3


# Highest tier exposed to an LLM / MCP client. Tier 3 (USER_ONLY) is strictly UI / CLI only.
MCP_MAX_TIER: ToolTier = ToolTier.REPORT


@lru_cache(maxsize=None)
def _model_schema(model: type[BaseModel]) -> dict[str, Any]:
    '''Pydantic builds a JSON schema from scratch on every call; models never change, so cache.'''
    return model.model_json_schema()


def _reject_unknown_fields(model: type[BaseModel], params: Mapping[str, Any]) -> None:
    '''Raise a pydantic ValidationError for keys the model doesn't define.

    Pydantic ignores extra keys by default, which silently swallows typos such as
    `temprature=350`. Tool inputs come from users and LLMs, so unknown keys are an error.
    '''
    known = set(model.model_fields)
    known.update(f.alias for f in model.model_fields.values() if f.alias)
    extras = [k for k in params if k not in known]
    if extras:
        raise ValidationError.from_exception_data(
            model.__name__,
            [{'type': 'extra_forbidden', 'loc': (k,), 'input': params[k]} for k in extras],
        )


@dataclass(frozen=True)
class ToolSpec:
    '''One registered tool: metadata, Pydantic I/O contracts, and Python handler.'''
    name: str
    tier: ToolTier
    namespace: ToolNamespace
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    handler: Callable[[Any], Any]

    def json_schema(self) -> dict[str, Any]:
        '''JSON-serializable description (for API introspection and MCP tool definitions).'''
        return {
            'name': self.name,
            'tier': int(self.tier),
            'tier_name': self.tier.name.lower(),
            'namespace': self.namespace,
            'description': self.description,
            # deep copies: callers may mutate what they get without touching the cache
            'input_schema': copy.deepcopy(_model_schema(self.input_model)),
            'output_schema': copy.deepcopy(_model_schema(self.output_model)),
        }


def _coerce_tier(tier: ToolTier | int) -> ToolTier:
    if isinstance(tier, bool):
        raise ValueError(f'tier must be a ToolTier (0-3), got {tier!r}')
    try:
        return ToolTier(tier)
    except ValueError as exc:
        raise ValueError(f'tier must be 0..3 (ToolTier), got {tier!r}') from exc


def _check_model_type(cls: Any, label: str) -> None:
    if not (isinstance(cls, type) and issubclass(cls, BaseModel)):
        raise TypeError(f'{label} must be a Pydantic BaseModel subclass, got {cls!r}')


class ToolRegistry:
    '''Central registry of typed tools with strict Tier 0-3 access filtering.'''

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(
        self,
        name: str,
        *,
        tier: ToolTier | int,
        description: str,
        input_model: type[BaseModel],
        output_model: type[BaseModel],
        namespace: ToolNamespace = 'core',
        handler: Callable[[Any], Any] | None = None,
    ) -> Any:
        '''
        Register a tool directly (passing `handler=`) or as a decorator.

        Returns the `ToolSpec` when `handler=` is given; otherwise a decorator that registers
        the function and returns it unchanged (so it stays callable as a plain function).

        Raises:
            ValueError: empty/duplicate tool name, invalid tier, unknown namespace, or a
                dotted name whose prefix is not the namespace (`'nist.build'` needs
                `namespace='nist'`).
            TypeError: input_model / output_model is not a Pydantic BaseModel subclass,
                or handler is not callable.
        '''
        clean_name = name.strip()
        if not clean_name:
            raise ValueError('tool name must be non-empty')
        coerced_tier = _coerce_tier(tier)
        if namespace not in VALID_NAMESPACES:
            raise ValueError(f'namespace must be one of {VALID_NAMESPACES}, got {namespace!r}')
        prefix, dot, _ = clean_name.partition('.')
        if dot and prefix != namespace:
            raise ValueError(f'tool {clean_name!r} must be registered in namespace {prefix!r}, '
                             f'not {namespace!r}')
        _check_model_type(input_model, 'input_model')
        _check_model_type(output_model, 'output_model')

        def _attach(fn: Callable[[Any], Any]) -> Callable[[Any], Any]:
            if not callable(fn):
                raise TypeError(f'handler must be callable, got {fn!r}')
            if clean_name in self._tools:
                raise ValueError(f'tool {clean_name!r} is already registered')
            self._tools[clean_name] = ToolSpec(
                name=clean_name,
                tier=coerced_tier,
                namespace=namespace,
                description=description.strip(),
                input_model=input_model,
                output_model=output_model,
                handler=fn,
            )
            return fn

        if handler is not None:
            _attach(handler)
            return self._tools[clean_name]
        return _attach

    def get(self, name: str, *, max_tier: ToolTier | int = MCP_MAX_TIER) -> ToolSpec:
        '''
        Look up a tool by name, enforcing `max_tier` (default `MCP_MAX_TIER`: fail closed).

        Tools above `max_tier` (e.g. Tier 3 when queried for MCP with `max_tier=MCP_MAX_TIER`)
        raise `KeyError` — they do not exist from that caller's perspective.
        '''
        limit = _coerce_tier(max_tier)
        spec = self._tools.get(name)
        if spec is None or spec.tier > limit:
            raise KeyError(name)
        return spec

    def list(
        self,
        *,
        max_tier: ToolTier | int = MCP_MAX_TIER,
        namespace: ToolNamespace | None = None,
    ) -> list[ToolSpec]:
        '''Return registered tools with `tier <= max_tier` (optionally filtered by namespace).'''
        limit = _coerce_tier(max_tier)
        if namespace is not None and namespace not in VALID_NAMESPACES:
            raise ValueError(f'namespace must be one of {VALID_NAMESPACES}, got {namespace!r}')
        return [
            spec for spec in self._tools.values()
            if spec.tier <= limit and (namespace is None or spec.namespace == namespace)
        ]

    def mcp_tools(self, *, namespace: ToolNamespace | None = None) -> list[ToolSpec]:
        '''Return only Tiers 0-2 tools eligible for the MCP server (never Tier 3).'''
        return self.list(max_tier=MCP_MAX_TIER, namespace=namespace)

    def schemas(
        self,
        *,
        max_tier: ToolTier | int = MCP_MAX_TIER,
        namespace: ToolNamespace | None = None,
    ) -> list[dict[str, Any]]:
        '''JSON-serializable schemas for every tool matching the filter.'''
        return [spec.json_schema() for spec in self.list(max_tier=max_tier, namespace=namespace)]

    def invoke(
        self,
        name: str,
        params: BaseModel | Mapping[str, Any] | None = None,
        *,
        max_tier: ToolTier | int = MCP_MAX_TIER,
    ) -> BaseModel:
        '''
        Validate input against `input_model`, call the handler, and validate output
        against `output_model`.
        '''
        spec = self.get(name, max_tier=max_tier)
        if isinstance(params, spec.input_model):
            validated_in = params
        elif isinstance(params, BaseModel):
            validated_in = spec.input_model.model_validate(params.model_dump())
        else:
            data = {} if params is None else dict(params)
            _reject_unknown_fields(spec.input_model, data)
            validated_in = spec.input_model.model_validate(data)

        raw_out = spec.handler(validated_in)
        if isinstance(raw_out, spec.output_model):
            return raw_out
        if isinstance(raw_out, BaseModel):
            return spec.output_model.model_validate(raw_out.model_dump())
        return spec.output_model.model_validate(raw_out)

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self._tools


# Shared process-wide registry (concrete tools register here in Chunks 2.3 / 2.4).
registry = ToolRegistry()
