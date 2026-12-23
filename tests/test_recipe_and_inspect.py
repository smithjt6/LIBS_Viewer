'''Tests for LIBSRecipe (schema versioning, settings.json round-trip) and libs.inspect helpers.'''

import json

import numpy as np
import pytest
from pydantic import ValidationError

from conftest import gaussian, write_tdms
from libs_viewer.libs import (
    BASELINES,
    LIBSFile,
    LIBSRecipe,
    SCHEMA_VERSION,
    TOTAL,
    TOTAL_EXCL,
    baseline_methods_info,
    describe_file,
    normalize_view,
    run_study,
    select_spectra,
    thin_minmax,
)

WL = np.round(np.arange(390.0, 420.0, 0.02), 4)
CE_LINES = [395.2545, 399.9237, 418.6596]


# ------------------------------------------------------------------ LIBSRecipe
def test_recipe_defaults_and_baseline_validation():
    r = LIBSRecipe()
    assert r.schema_version == SCHEMA_VERSION
    assert r.instrument == 'libs'
    assert r.baseline == 'snip'
    assert r.baseline_params == {'max_half_window': 40}
    assert r.lines is None
    assert r.total_row == TOTAL_EXCL

    # Empty dicts normalize to None
    r_empty = LIBSRecipe(baseline='airpls', lines={}, interferents=[])
    assert r_empty.baseline_params == {'lam': 1e6}
    assert r_empty.lines is None and r_empty.interferents is None

    # Unknown baseline method / parameter / extra field fail validation
    with pytest.raises(ValidationError):
        LIBSRecipe(baseline='nonexistent')
    with pytest.raises(ValidationError):
        LIBSRecipe(baseline='snip', baseline_params={'not_a_param': 5})
    with pytest.raises(ValidationError):
        LIBSRecipe(extra_field=123)  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        LIBSRecipe(n_lines=0)


def test_recipe_from_legacy_v020_settings():
    legacy = {
        'libs_viewer': '0.2.0',
        'folder': '/data',
        'baseline': 'asls',
        'baseline_params': {'lam': 1e7, 'p': 0.02},
        'chosen_lines': {'Ce': {'Ce II 418.66': 418.6596}},
        'ref': 350.0,
        'n_lines': 3,
        'min_prominence': 0.5,
        'interferents': ['Gd'],
        'total_row': TOTAL,
        'lines': {'Ce s1': {'Ce II 418.66': 418.6596}},
        'notes': [],
    }
    r = LIBSRecipe.from_settings(legacy)
    assert r.schema_version == SCHEMA_VERSION
    assert r.instrument == 'libs'
    assert r.baseline == 'asls'
    assert r.baseline_params == {'lam': 1e7, 'p': 0.02}
    assert r.lines == {'Ce': {'Ce II 418.66': 418.6596}}
    assert r.ref == 350.0 and r.n_lines == 3 and r.min_prominence == 0.5
    assert r.interferents == ['Gd'] and r.total_row == TOTAL and r.scatter is True


def test_run_study_accepts_recipe_and_roundtrips_settings_json(tmp_path, nist_db):
    data_dir = tmp_path / 'data'
    out_dir = tmp_path / 'out'
    for t, scale in ((300, 1.0), (350, 2.0)):
        y = 100.0 + sum(gaussian(WL, c, 20.0 * scale, sigma=0.03) for c in CE_LINES)
        write_tdms(data_dir / 'Ce' / 's1' / f'Ce_s1_{t}C.tdms', y, wl=WL)

    recipe = LIBSRecipe(
        baseline='snip',
        baseline_params={'max_half_window': 30},
        lines={'Ce': [399.9237, 418.6596]},
        ref=300.0,
        scatter=False,
    )
    result = run_study(
        data_dir, pattern='{element}/{sample}/*{temperature}*',
        recipe=recipe, db_path=nist_db,
    )
    assert result.settings['schema_version'] == SCHEMA_VERSION
    assert result.settings['instrument'] == 'libs'
    assert result.settings['baseline_params'] == {'max_half_window': 30}
    assert result.settings['scatter'] is False

    result.save(out_dir)
    saved = json.loads((out_dir / 'settings.json').read_text(encoding='utf-8'))
    reloaded = LIBSRecipe.from_settings(saved)
    assert reloaded.baseline == 'snip'
    assert reloaded.baseline_params == {'max_half_window': 30}
    assert reloaded.ref == 300.0 and reloaded.scatter is False
    assert reloaded.lines is not None and 'Ce' in reloaded.lines

    # Re-running with the reloaded recipe produces identical R_rel
    result2 = run_study(
        data_dir, pattern='{element}/{sample}/*{temperature}*',
        recipe=reloaded, db_path=nist_db,
    )
    np.testing.assert_allclose(result.r_rel.to_numpy(), result2.r_rel.to_numpy())


# ------------------------------------------------------------------ libs.inspect
def _make_multi_shot_file(tmp_path) -> LIBSFile:
    base = 100.0 + gaussian(WL, 400.0, 50.0, sigma=0.05)
    # 2 locations x 3 single shots = 6 stored spectra; saturate one pixel in the brightest shots
    base[500] = 65000.0
    p = write_tdms(
        tmp_path / 'multi.tdms',
        base,
        n_cols=6,
        shots=3,
        accumulate=0,
        wl=WL,
        locations=[1, 1, 1, 2, 2, 2],
    )
    return LIBSFile.from_tdms(p)


def test_select_spectra_views_and_max_shots(tmp_path):
    f = _make_multi_shot_file(tmp_path)
    assert normalize_view('Single shot') == 'single_shot'
    assert normalize_view('Locations') == 'locations'
    assert normalize_view('MEAN') == 'mean'

    mean_s = select_spectra(f, 'mean')
    assert list(mean_s) == ['Mean']
    assert len(mean_s['Mean']) == len(WL)

    loc_s = select_spectra(f, 'Locations')
    assert list(loc_s) == ['Location 1', 'Location 2']

    all_shots = select_spectra(f, 'Single shot')
    assert len(all_shots) == 6

    capped = select_spectra(f, 'single_shot', max_shots=2)
    assert list(capped) == ['Grid Location # 1-1', 'Grid Location # 1-2']

    with pytest.raises(ValueError):
        select_spectra(f, 'invalid')
    with pytest.raises(ValueError):
        select_spectra(f, 'single_shot', max_shots=0)


def test_thin_minmax_preserves_sharp_peaks_and_order():
    x = np.linspace(200.0, 900.0, 12288)
    y = np.full_like(x, 100.0)
    y[3141] = 50000.0     # single-pixel sharp emission spike
    y[7777] = 5.0         # single-pixel dip

    xt, yt = thin_minmax(x, y, max_buckets=500)
    assert len(xt) == 1000 and len(yt) == 1000
    assert np.all(np.diff(xt) >= 0)
    assert yt.max() == 50000.0
    assert yt.min() == 5.0

    # Short arrays are returned unchanged
    xs, ys = thin_minmax(x[:100], y[:100], max_buckets=500)
    assert len(xs) == 100

    with pytest.raises(ValueError):
        thin_minmax(x[:10], y[:9])
    with pytest.raises(ValueError):
        thin_minmax(x, y, max_buckets=0)


def test_describe_file_is_json_serializable(tmp_path):
    f = _make_multi_shot_file(tmp_path)
    info = describe_file(f, key='Ce/multi.tdms')
    encoded = json.dumps(info)
    decoded = json.loads(encoded)
    assert decoded['key'] == 'Ce/multi.tdms'
    assert decoded['n_locations'] == 2
    assert decoded['n_spectra'] == 6
    assert decoded['n_pixels'] == len(WL)
    assert decoded['storage'] == 'single shots'
    assert decoded['n_saturated_spectra'] >= 1
    assert len(decoded['saturated_ranges_nm']) == 1


def test_baseline_methods_info_matches_registry():
    methods = baseline_methods_info()
    decoded = json.loads(json.dumps(methods))
    names = [m['name'] for m in decoded]
    assert names == list(BASELINES)
    by_name = {m['name']: m for m in decoded}
    assert by_name['snip']['params'][0]['name'] == 'max_half_window'
    assert by_name['airpls']['params'][0]['scale'] == 'log'
    assert 'options' in by_name['airpls']['params'][0]
