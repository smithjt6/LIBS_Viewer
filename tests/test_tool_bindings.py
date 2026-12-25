'''Tests for Chunk 2.5: bound NIST & LIBS tools in `core/tools.py` and `/api/core/tools`.

Tip while filling in the `# TODO:` handlers in `nist/tools.py` and `libs/tools.py`:
  * Tests in `TestRegistryStructure` and `TestWorkedExamples` pass right away.
  * Run one test class at a time as you implement each handler, e.g.:
        python -m pytest tests/test_tool_bindings.py -k "TestNISTTools" -v
        python -m pytest tests/test_tool_bindings.py -k "TestLIBSTools" -v
'''

import ast
import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from conftest import NIST_FIXTURES, gaussian, write_tdms
from libs_viewer.api import SESSION_TOKEN_HEADER, create_app
from libs_viewer.core import MCP_MAX_TIER, SessionStore, ToolTier, cell_value, dataframe_to_table
from libs_viewer.nist import build as nist_build
from libs_viewer.nist.query import NISTDatabaseMissing
from libs_viewer.tools import build_tool_registry

WL = np.round(np.arange(390.0, 420.0, 0.02), 4)
CE_LINES = [395.2545, 399.9237, 418.6596]
PATTERN = '{element}/{sample}/*{temperature}*'
KEY = 'Ce/1_wt%/Ce_1_300C.tdms'

EXPECTED_NIST_TOOLS = {'nist.status', 'nist.elements', 'nist.strong_lines', 'nist.lines_near', 'nist.build'}
EXPECTED_LIBS_TOOLS = {
    'libs.list_baselines', 'libs.load_dataset', 'libs.list_datasets', 'libs.unload_dataset',
    'libs.file_summary', 'libs.fill_draft_manifest', 'libs.detect_peaks',
    'libs.run_study', 'libs.list_studies', 'libs.get_study', 'libs.unload_study', 'libs.save_study',
}
FORBIDDEN_IMPORTS = {'fastapi', 'starlette', 'mcp', 'streamlit', 'matplotlib', 'plotly'}


@pytest.fixture
def study_folder(tmp_path):
    '''Small synthetic Ce temperature study (2 samples x 3 temperatures).'''
    folder = tmp_path / 'data'
    for name, scales in {'1': (1, 2, 3), '2': (1, 1, 1)}.items():
        for t, k in zip((300, 350, 400), scales):
            y = 100.0 + sum(gaussian(WL, c, 20.0 * k, sigma=0.03) for c in CE_LINES)
            write_tdms(folder / 'Ce' / f'{name}_wt%' / f'Ce_{name}_{t}C.tdms', y, wl=WL)
    return folder


@pytest.fixture
def store():
    return SessionStore()


@pytest.fixture
def reg(store, nist_db, tmp_path):
    return build_tool_registry(store=store, db_path=nist_db, cache_dir=tmp_path / 'cache')


# --------------------------------------------------------------------------- #
# Structure, schemas, Tier 0-2 vs Tier 3 isolation, and import boundaries
# (These pass immediately with the scaffolding.)
# --------------------------------------------------------------------------- #
class TestRegistryStructure:
    def test_expected_tools_registered_with_valid_json_schemas(self, reg):
        all_specs = reg.list(max_tier=ToolTier.USER_ONLY)
        names = {s.name for s in all_specs}
        assert names == EXPECTED_NIST_TOOLS | EXPECTED_LIBS_TOOLS

        schemas = reg.schemas(max_tier=ToolTier.USER_ONLY)
        # Every schema must be strictly JSON-serializable and carry input/output schemas
        encoded = json.dumps(schemas, allow_nan=False)
        assert len(json.loads(encoded)) == len(all_specs)
        for s in schemas:
            assert s['description']
            assert 'properties' in s['input_schema']
            assert 'properties' in s['output_schema']

    def test_tier3_isolated_from_mcp_tools(self, reg):
        mcp_names = {s.name for s in reg.mcp_tools()}
        assert 'nist.build' not in mcp_names
        assert mcp_names == (EXPECTED_NIST_TOOLS | EXPECTED_LIBS_TOOLS) - {'nist.build'}

        # Default lookup fails closed (MCP_MAX_TIER)
        with pytest.raises(KeyError):
            reg.get('nist.build')
        with pytest.raises(KeyError):
            reg.invoke('nist.build', {})

        # Explicit USER_ONLY lookup finds it
        assert reg.get('nist.build', max_tier=ToolTier.USER_ONLY).tier == ToolTier.USER_ONLY

    def test_tier_assignments_match_conops(self, reg):
        assert reg.get('nist.status').tier == ToolTier.LOOK
        assert reg.get('libs.file_summary').tier == ToolTier.LOOK
        assert reg.get('libs.detect_peaks').tier == ToolTier.ANALYSE
        assert reg.get('libs.run_study').tier == ToolTier.ANALYSE
        assert reg.get('libs.save_study').tier == ToolTier.REPORT
        assert reg.get('nist.build', max_tier=ToolTier.USER_ONLY).tier == ToolTier.USER_ONLY

    def test_core_and_tool_bindings_obey_import_rule(self):
        root = Path(__file__).parents[1] / 'src' / 'libs_viewer'
        for rel in ('core/tables.py', 'nist/tools.py', 'libs/tools.py', 'tools.py'):
            tree = ast.parse((root / rel).read_text(encoding='utf-8'))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(a.name.split('.')[0] for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split('.')[0])
            assert not (imported & FORBIDDEN_IMPORTS), f'{rel} imported forbidden {imported & FORBIDDEN_IMPORTS}'

    def test_api_core_tools_endpoint_respects_mcp_only_flag(self, nist_db):
        app = create_app(session_token='tok', port=8765, store=SessionStore(), db_path=nist_db)
        with TestClient(app, base_url='http://127.0.0.1:8765',
                        headers={SESSION_TOKEN_HEADER: 'tok'}) as client:
            all_tools = client.get('/api/core/tools').json()['tools']
            mcp_tools = client.get('/api/core/tools', params={'mcp_only': True}).json()['tools']
            nist_only = client.get('/api/core/tools', params={'namespace': 'nist'}).json()['tools']

            assert 'nist.build' in {t['name'] for t in all_tools}
            assert 'nist.build' not in {t['name'] for t in mcp_tools}
            assert {t['name'] for t in nist_only} == EXPECTED_NIST_TOOLS


# --------------------------------------------------------------------------- #
# Worked examples (pass immediately as your reference patterns)
# --------------------------------------------------------------------------- #
class TestWorkedExamples:
    def test_nist_status_and_elements(self, reg):
        st = reg.invoke('nist.status')
        assert st.handbook.exists is True
        assert st.handbook.elements == 2
        assert st.asd.exists is False

        els = reg.invoke('nist.elements')
        assert set(els.elements) == {'Ce', 'Gd'}

    def test_libs_list_baselines_and_empty_datasets(self, reg, store):
        baselines = reg.invoke('libs.list_baselines')
        assert 'snip' in [m['name'] for m in baselines.methods]

        # Non-LIBS datasets stay invisible
        store.put_dataset(np.zeros(4), kind='icpms')
        assert reg.invoke('libs.list_datasets').datasets == []


# --------------------------------------------------------------------------- #
# NIST tools (implement the TODOs in src/libs_viewer/nist/tools.py)
# --------------------------------------------------------------------------- #
class TestNISTTools:
    def test_nist_strong_lines(self, reg):
        out = reg.invoke('nist.strong_lines', {'element': 'Ce', 'wl_min': 390.0, 'wl_max': 420.0, 'limit': 5})
        assert out.element == 'Ce'
        assert 1 <= len(out.lines) <= 5
        assert all(390.0 <= line.wavelength_nm <= 420.0 for line in out.lines)

        with pytest.raises(ValueError):
            reg.invoke('nist.strong_lines', {'element': 'Ce', 'wl_min': 500.0, 'wl_max': 400.0})
        with pytest.raises(ValueError):
            reg.invoke('nist.strong_lines', {'element': 'Ce', 'species': []})

    def test_nist_lines_near(self, reg):
        out = reg.invoke('nist.lines_near', {'wavelengths': [418.66], 'tol': 0.1, 'elements': ['Ce']})
        assert len(out.matches) >= 1
        assert out.matches[0].element == 'Ce'
        assert abs(out.matches[0].wavelength_nm - 418.66) <= 0.1

        with pytest.raises(ValueError):
            reg.invoke('nist.lines_near', {'wavelengths': [418.66], 'species': []})

    def test_nist_build_tier3_offline(self, tmp_path, monkeypatch):
        cache = tmp_path / 'cache'
        shutil.copytree(NIST_FIXTURES, cache)
        db = tmp_path / 'built.sqlite'

        def no_network(self, url):
            raise AssertionError(f'tried to hit network: {url}')

        monkeypatch.setattr(nist_build.PoliteNISTFetcher, '_fetch', no_network)
        local_reg = build_tool_registry(store=SessionStore(), db_path=db, cache_dir=cache)

        # Must still be invisible to MCP
        with pytest.raises(KeyError):
            local_reg.invoke('nist.build', {'elements': ['Ce']}, max_tier=MCP_MAX_TIER)

        # Succeeds when invoked as USER_ONLY
        out = local_reg.invoke('nist.build', {'elements': ['Ce']}, max_tier=ToolTier.USER_ONLY)
        assert out.source == 'handbook'
        assert out.status.exists is True and out.status.elements == 1

        # Rejects bad inputs and ASD placeholder
        with pytest.raises(ValueError):
            local_reg.invoke('nist.build', {'elements': ['NotAnElement']}, max_tier=ToolTier.USER_ONLY)
        with pytest.raises(NotImplementedError):
            local_reg.invoke('nist.build', {'source': 'asd'}, max_tier=ToolTier.USER_ONLY)


# --------------------------------------------------------------------------- #
# LIBS tools (implement the TODOs in src/libs_viewer/libs/tools.py)
# --------------------------------------------------------------------------- #
class TestLIBSTools:
    def test_load_list_summary_peaks_and_unload(self, reg, study_folder, store):
        loaded = reg.invoke('libs.load_dataset', {'path': str(study_folder), 'recursive': True, 'label': 'ce'})
        did = loaded.dataset_id
        assert len(loaded.files) == 6 and KEY in loaded.files
        assert loaded.has_manifest is False

        assert [d.id for d in reg.invoke('libs.list_datasets').datasets] == [did]

        summary = reg.invoke('libs.file_summary', {'dataset_id': did, 'file_key': KEY})
        assert summary.key == KEY and summary.n_pixels == len(WL)

        peaks = reg.invoke('libs.detect_peaks', {'dataset_id': did, 'file_key': KEY, 'min_prominence': 0.25})
        assert peaks.n_peaks_total >= 3
        found_wl = [p.wavelength_nm for p in peaks.peaks]
        for expected in CE_LINES:
            assert any(abs(w - expected) <= 0.05 for w in found_wl)

        # Unloading LIBS dataset works & is idempotent; does not touch ICP-MS datasets
        icpms_id = store.put_dataset(np.zeros(4), kind='icpms')
        assert reg.invoke('libs.unload_dataset', {'dataset_id': icpms_id}).unloaded is False
        assert reg.invoke('libs.unload_dataset', {'dataset_id': did}).unloaded is True
        assert reg.invoke('libs.unload_dataset', {'dataset_id': did}).unloaded is False

    def test_fill_draft_manifest(self, reg, study_folder):
        did = reg.invoke('libs.load_dataset', {'path': str(study_folder), 'recursive': True}).dataset_id
        draft = reg.invoke('libs.fill_draft_manifest', {'dataset_id': did, 'pattern': PATTERN})
        assert len(draft.rows) == 6 and draft.missing == {}

    def test_run_get_save_and_unload_study(self, reg, study_folder, tmp_path):
        did = reg.invoke('libs.load_dataset', {'path': str(study_folder), 'recursive': True}).dataset_id

        study = reg.invoke('libs.run_study', {
            'dataset_id': did,
            'pattern': PATTERN,
            'recipe': {'n_lines': 3, 'scatter': False},
        })
        sid = study.study_id
        assert len(study.samples) == 2
        assert len(study.tables.r_rel.data) > 0

        # List and fetch back
        assert [s.id for s in reg.invoke('libs.list_studies').studies] == [sid]
        fetched = reg.invoke('libs.get_study', {'study_id': sid})
        assert fetched.study_id == sid and fetched.samples == study.samples

        # Tier 2 REPORT: save to output folder; refuse saving inside raw data folder
        out_dir = tmp_path / 'exports'
        saved = reg.invoke('libs.save_study', {'study_id': sid, 'out_dir': str(out_dir)})
        assert 'settings.json' in saved.files and (out_dir / 'settings.json').is_file()
        with pytest.raises(ValueError):
            reg.invoke('libs.save_study', {'study_id': sid, 'out_dir': str(study_folder / 'bad')})

        # Unload study (idempotent)
        assert reg.invoke('libs.unload_study', {'study_id': sid}).unloaded is True
        assert reg.invoke('libs.unload_study', {'study_id': sid}).unloaded is False

    def test_unknown_input_field_rejected(self, reg):
        with pytest.raises(ValidationError):
            reg.invoke('libs.list_baselines', {'typo': 123})


# --------------------------------------------------------------------------- #
# Edge cases & strict JSON serialization audits
# --------------------------------------------------------------------------- #
class TestEdgeCases:
    def test_core_tables_handles_nullable_pandas_na_inf_multiindex_and_lists(self):
        assert cell_value(None) is None
        assert cell_value(pd.NA) is None
        assert cell_value(pd.NaT) is None
        assert cell_value(float('nan')) is None
        assert cell_value(float('inf')) is None
        assert cell_value(float('-inf')) is None
        assert cell_value(['a', 'b']) == 'a; b'
        assert cell_value(np.int64(7)) == 7 and type(cell_value(np.int64(7))) is int
        assert cell_value(np.bool_(True)) is True and type(cell_value(np.bool_(True))) is bool

        idx = pd.MultiIndex.from_tuples([('s1', 'Ce II'), ('s1', 'Total')], names=['sample', None])
        df = pd.DataFrame({
            'int_col': pd.Series([1, pd.NA], index=idx, dtype='Int64'),
            'flt_col': [float('nan'), float('inf')],
            'list_col': [['x', 'y'], []],
        })
        tbl = dataframe_to_table(df)
        encoded = json.dumps(tbl.model_dump(), allow_nan=False)
        decoded = json.loads(encoded)
        assert decoded['index_names'] == ['sample', None]
        assert decoded['data'][0] == [1, None, 'x; y']
        assert decoded['data'][1] == [None, None, '']

    def test_nist_edge_cases_and_missing_db(self, reg, tmp_path):
        # Missing DB: status reports exists=False; elements raises NISTDatabaseMissing
        missing_reg = build_tool_registry(store=SessionStore(), db_path=tmp_path / 'absent.sqlite')
        st = missing_reg.invoke('nist.status')
        assert st.handbook.exists is False and st.asd.exists is False
        with pytest.raises(NISTDatabaseMissing):
            missing_reg.invoke('nist.elements')

        # NaN / inf rejected by schema or handler
        with pytest.raises(ValidationError):
            reg.invoke('nist.strong_lines', {'element': 'Ce', 'wl_min': float('nan')})
        with pytest.raises(ValidationError):
            reg.invoke('nist.strong_lines', {'element': 'Ce', 'wl_max': float('inf')})
        with pytest.raises(ValidationError):
            reg.invoke('nist.lines_near', {'wavelengths': [418.66], 'tol': float('inf')})
        with pytest.raises(ValueError):
            reg.invoke('nist.lines_near', {'wavelengths': [float('nan')]})
        with pytest.raises(ValueError):
            reg.invoke('nist.lines_near', {'wavelengths': [418.66], 'elements': []})

        # limit=None returns all lines; far wavelength returns empty matches; strict JSON holds
        all_ce = reg.invoke('nist.strong_lines', {'element': 'Ce', 'limit': None})
        assert len(all_ce.lines) > 5
        json.dumps(all_ce.model_dump(), allow_nan=False)

        no_match = reg.invoke('nist.lines_near', {'wavelengths': [9999.0], 'tol': 0.05})
        assert no_match.matches == []

        # Empty elements list rejected on nist.build
        with pytest.raises(ValueError):
            reg.invoke('nist.build', {'elements': []}, max_tier=ToolTier.USER_ONLY)

    def test_libs_load_manifest_empty_folder_and_instrument_isolation(self, reg, study_folder, store, tmp_path):
        # Empty folder raises ValueError
        empty = tmp_path / 'empty'
        empty.mkdir()
        with pytest.raises(ValueError):
            reg.invoke('libs.load_dataset', {'path': str(empty)})

        # Single file load
        single = reg.invoke('libs.load_dataset', {'path': str(study_folder / KEY)})
        assert single.files == [Path(KEY).name]

        # Manifest CSV load + run_study using the dataset's own manifest (no pattern/manifest_rows)
        csv = tmp_path / 'manifest.csv'
        pd.DataFrame([
            {'file': 'Ce/1_wt%/Ce_1_300C.tdms', 'element': 'Ce', 'sample': 'Ce 1', 'temperature': 300},
            {'file': 'Ce/1_wt%/Ce_1_350C.tdms', 'element': 'Ce', 'sample': 'Ce 1', 'temperature': 350},
        ]).to_csv(csv, index=False)
        loaded = reg.invoke('libs.load_dataset', {'path': str(csv), 'folder': str(study_folder)})
        assert loaded.has_manifest is True
        study = reg.invoke('libs.run_study', {
            'dataset_id': loaded.dataset_id,
            'recipe': {'n_lines': 2, 'scatter': False},
        })
        assert study.samples == ['Ce 1']
        json.dumps(study.model_dump(), allow_nan=False)

        # ICP-MS entries are invisible to LIBS get/unload/summary tools
        icpms_d = store.put_dataset(np.zeros(4), kind='icpms')
        icpms_s = store.put_study(np.zeros(4), kind='icpms')
        with pytest.raises(KeyError):
            reg.invoke('libs.file_summary', {'dataset_id': icpms_d, 'file_key': 'x'})
        with pytest.raises(KeyError):
            reg.invoke('libs.get_study', {'study_id': icpms_s})
        assert reg.invoke('libs.unload_study', {'study_id': icpms_s}).unloaded is False

    def test_libs_detect_peaks_limit_saturation_and_draft_manifest_unmatched(self, reg, study_folder):
        # Add an extra file with a saturated peak and an unmatched name
        y = 100.0 + sum(gaussian(WL, c, 30.0, sigma=0.03) for c in CE_LINES)
        y[250] = 65000.0
        write_tdms(study_folder / 'extra.tdms', y, wl=WL)

        did = reg.invoke('libs.load_dataset', {'path': str(study_folder), 'recursive': True}).dataset_id

        # detect_peaks marks saturated pixel and respects `limit` (keeping wavelength order)
        limited = reg.invoke('libs.detect_peaks', {
            'dataset_id': did, 'file_key': 'extra.tdms', 'min_prominence': 0.25, 'limit': 2,
        })
        assert limited.n_peaks_total >= 4 and len(limited.peaks) == 2
        assert limited.peaks[0].wavelength_nm <= limited.peaks[1].wavelength_nm
        assert any(p.excluded for p in limited.peaks)

        # Unmatched extra file stays all-None (strict JSON, no NaN) and ignored by run_study
        draft = reg.invoke('libs.fill_draft_manifest', {'dataset_id': did, 'pattern': PATTERN})
        json.dumps(draft.model_dump(), allow_nan=False)
        extra_row = next(r for r in draft.rows if r.file == 'extra.tdms')
        assert extra_row.element is None and extra_row.temperature is None
        assert draft.missing == {}

        # Passing draft.rows directly into libs.run_study works (blank row skipped)
        study = reg.invoke('libs.run_study', {
            'dataset_id': did,
            'manifest_rows': [r.model_dump() for r in draft.rows],
            'recipe': {'n_lines': 2, 'scatter': False},
        })
        assert len(study.samples) == 2

        # Missing labels / no labels / both manifest_rows + pattern all rejected
        with pytest.raises(ValueError):
            reg.invoke('libs.run_study', {'dataset_id': did})
        with pytest.raises(ValueError):
            reg.invoke('libs.run_study', {
                'dataset_id': did,
                'manifest_rows': [{'file': KEY, 'element': 'Ce'}],
            })
        with pytest.raises(ValidationError):
            reg.invoke('libs.run_study', {
                'dataset_id': did,
                'pattern': PATTERN,
                'manifest_rows': [r.model_dump() for r in draft.rows],
            })
