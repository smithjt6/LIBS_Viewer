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
    global_baseline,
    normalize_view,
    register_baseline,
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


def test_from_settings_versions_and_nulls():
    # version 0 (or none, or null) is migrated; a newer schema is refused, not half understood
    for old in ({}, {'schema_version': 0}, {'schema_version': None, 'ref': None}):
        r = LIBSRecipe.from_settings(old)
        assert r.schema_version == SCHEMA_VERSION and r.ref == 300.0
    with pytest.raises(ValidationError):
        LIBSRecipe.from_settings({'schema_version': SCHEMA_VERSION + 1})
    with pytest.raises(ValidationError):
        LIBSRecipe.from_settings({'instrument': 'icpms'})
    with pytest.raises(ValidationError):
        LIBSRecipe.from_settings({'n_lines': 4.7})           # not silently truncated to 4
    with pytest.raises(ValidationError):
        LIBSRecipe(ref=float('nan'))


def test_from_settings_never_reads_per_sample_lines_as_the_choice():
    measured = {'Ce 1 wt%': {'Ce II 418.66': 418.6596}}
    assert LIBSRecipe.from_settings({'libs_viewer': '0.2.0', 'lines': measured}).lines is None
    assert LIBSRecipe.from_settings({'chosen_lines': None, 'lines': measured}).lines is None
    # a bare recipe dict has no provenance keys: its lines are per element
    assert LIBSRecipe.from_settings({'lines': {'Ce': [418.66]}}).lines == {'Ce': [418.66]}


def _write_study(folder):
    for t, scale in ((300, 1.0), (350, 2.0)):
        y = 100.0 + sum(gaussian(WL, c, 20.0 * scale, sigma=0.03) for c in CE_LINES)
        write_tdms(folder / 'Ce' / 's1' / f'Ce_s1_{t}C.tdms', y, wl=WL)
    return folder


def test_recipe_and_kwargs_give_the_same_study(tmp_path, nist_db):
    recipe = LIBSRecipe(baseline='airpls', baseline_params={'lam': 1e5}, ref=350.0, n_lines=2,
                        min_prominence=0, interferents=['Gd'], total_row=TOTAL, scatter=False)
    common = {'pattern': '{element}/{sample}/*{temperature}*', 'db_path': nist_db}
    folder = _write_study(tmp_path)
    a = run_study(folder, recipe=recipe, **common)
    b = run_study(folder, **recipe.to_run_study_kwargs(), **common)
    np.testing.assert_allclose(a.r_rel.to_numpy(), b.r_rel.to_numpy())
    assert {**a.settings, 'created': ''} == {**b.settings, 'created': ''}
    # every recipe field survives settings (automatic line selection stays automatic)
    assert LIBSRecipe.from_settings(a.settings) == recipe


@pytest.mark.parametrize('extra', [
    {'ref': 350}, {'baseline': 'airpls'}, {'baseline_params': {'max_half_window': 60}},
    {'lines': {'Ce': [418.66]}}, {'scatter': False},
])
def test_run_study_refuses_arguments_the_recipe_already_sets(tmp_path, nist_db, extra):
    with pytest.raises(ValueError, match=f'{next(iter(extra))} given alongside recipe='):
        run_study(tmp_path, pattern='{element}/{sample}/*{temperature}*', recipe=LIBSRecipe(),
                  db_path=nist_db, **extra)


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


def test_select_spectra_scales_accumulated_files_to_counts_per_shot(tmp_path):
    y = np.full(len(WL), 100.0)
    f = LIBSFile.from_tdms(write_tdms(tmp_path / 'acc.tdms', y, n_cols=3, shots=10, wl=WL))
    for view in ('mean', 'locations', 'single_shot'):
        for spectrum in select_spectra(f, view).values():
            np.testing.assert_allclose(spectrum, 100.0, rtol=0.02)    # not 1000


def test_thin_minmax_keeps_peaks_next_to_nan_pixels():
    x, y = np.arange(100.0), np.ones(100)
    y[10], y[12], y[40:60] = np.nan, 99.0, np.nan       # buckets of 20: one mixed, one all NaN
    xt, yt = thin_minmax(x, y, max_buckets=5)
    assert np.nanmax(yt) == 99.0 and xt[np.nanargmax(yt)] == 12.0
    assert np.isnan(yt).sum() == 2                      # the all-NaN bucket stays a gap


def test_describe_file_has_no_nan_or_infinity(tmp_path):
    f = _make_multi_shot_file(tmp_path)
    f.acquisitions['Energy'] = np.inf
    f.acquisitions['Param 10'] = np.nan
    info = describe_file(f)
    json.dumps(info, allow_nan=False)                   # strict JSON, as an HTTP API sends
    assert info['params']['Energy'] is None and info['params']['Param 10'] is None
    assert info['key'] == 'multi.tdms'


def test_baseline_hints_stay_usable(monkeypatch):
    # custom methods: the suggested range must hold the default (a slider raises otherwise)
    monkeypatch.setitem(BASELINES, 'custom', None)      # restores the registry afterwards
    del BASELINES['custom']
    register_baseline('custom', 'Test.', lam=5e5, p=0.001, shift=-2.0, big=5_000_000)(
        lambda wl, y, **params: 0 * y)
    methods = {m['name']: m for m in baseline_methods_info()}
    for m in methods.values():
        for p in m['params']:
            if 'options' in p:
                assert p['default'] in p['options'] and p['options'] == sorted(p['options'])
            else:
                assert p['min'] <= p['default'] <= p['max'] and p['step'] > 0

    # both ends of the asls slider must fit (p = 0 or 1 raises)
    p = next(p for p in methods['asls']['params'] if p['name'] == 'p')
    y = 100.0 + gaussian(WL, 400.0, 50.0)
    for end in (p['min'], p['max']):
        assert np.isfinite(global_baseline(WL, y, 'asls', p=end)[1]).all()
