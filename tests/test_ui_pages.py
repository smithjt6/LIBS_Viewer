'''The Inspect and Study pages run end to end on synthetic files (skipped without Streamlit).'''

import sys
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip('streamlit')
pytest.importorskip('plotly')
UI = Path(__file__).parents[1] / 'src' / 'ui'
sys.path.insert(0, str(UI))

import streamlit as st  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from conftest import gaussian, write_tdms  # noqa: E402
from libs_viewer.core import paths  # noqa: E402
from libs_viewer.libs import LIBSRecipe, LoadLIBSData  # noqa: E402

WL = np.round(np.arange(390.0, 420.0, 0.02), 4)
CE_LINES = [395.2545, 399.9237, 418.6596]


@pytest.fixture
def source(tmp_path, nist_db, monkeypatch):
    monkeypatch.setattr(paths, 'nist_db_path', lambda: nist_db)
    monkeypatch.setattr('libs_viewer.nist.query.nist_db_path', lambda: nist_db, raising=False)
    st.cache_data.clear()
    rows = ['file,element,sample,temperature']
    for t, k in ((300, 1), (350, 2)):
        y = 100.0 + sum(gaussian(WL, c, 20.0 * k, sigma=0.03) for c in CE_LINES)
        write_tdms(tmp_path / f'Ce_{t}.tdms', y, wl=WL)
        rows.append(f'Ce_{t}.tdms,Ce,s1,{t}')
    manifest = tmp_path / 'manifest.csv'
    manifest.write_text('\n'.join(rows), encoding='utf-8')
    yield LoadLIBSData(manifest=manifest)
    st.cache_data.clear()


def _page(name: str, **state) -> AppTest:
    at = AppTest.from_file(str(UI / 'app_pages' / name), default_timeout=60)
    for key, value in state.items():
        at.session_state[key] = value
    at.run()
    assert not at.exception, at.exception
    return at


def test_inspect_recipe_drives_the_study(source):
    at = _page('inspect.py', source=source, inspect_baseline_method='asls',
               inspect_line_elements=['Ce'], show_baseline=True)
    recipe = at.session_state['recipe']
    assert isinstance(recipe, LIBSRecipe)
    assert recipe.baseline == 'asls' and recipe.baseline_params == {'lam': 1e6, 'p': 0.01}
    assert recipe.lines is not None and recipe.lines['Ce']

    for view in ('Locations', 'Single shot'):
        _page('inspect.py', source=source, inspect_view=view)

    at = _page('study.py', source=source, recipe=recipe, study_use_marked=True, study_ref=350.0)
    at.button[0].click().run()
    assert not at.exception and not at.error, (at.exception, at.error)
    settings = at.session_state['study_result'].settings
    assert settings['baseline'] == 'asls' and settings['ref'] == 350.0
    assert list(settings['chosen_lines']) == ['Ce']


def test_study_page_accepts_a_plain_dict_recipe(source):
    old = {'baseline': 'snip', 'baseline_params': {'max_half_window': 30}, 'lines': {}}
    at = _page('study.py', source=source, recipe=old)
    at.button[0].click().run()
    assert not at.exception and not at.error, (at.exception, at.error)
    assert at.session_state['study_result'].settings['baseline_params'] == {'max_half_window': 30}
