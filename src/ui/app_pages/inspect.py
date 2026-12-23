# ui/app_pages/inspect.py

'''
The Inspect page: pick one loaded file and look at its spectra, settings and saturation.
Reads st.session_state["source"] (set on the Load page).
'''

import numpy as np
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from libs_viewer.core.manifest import (
    clean_manifest,
    draft_manifest,
    labelled_rows,
    manifest_csv,
    missing_labels,
)
from libs_viewer.libs import (
    BASELINES,
    baseline_settings,
    guess_labels,
    location_spectra,
    per_shot_columns,
    per_shot_spectrum,
)
from ui_cache import (
    cached_baseline,
    cached_nist_elements,
    cached_saturated_ranges,
    cached_strong_lines,
)


# Fixed colours for the single-spectrum (Mean) view: each role reads at a glance.
SPECTRUM_COLOR = "#4DA3FF"    # blue: the measured spectrum
BASELINE_COLOR = "#FF3B6B"    # red/pink: the fitted baseline, drawn thick and dashed
CORRECTED_COLOR = "#3DDC84"   # green: spectrum minus baseline
LINE_COLORS = ["#FFB000", "#C77DFF", "#00D1D1", "#FF7F50", "#A0E426", "#F5F5F5"]
SERIES_COLORS = ["#4DA3FF", "#3DDC84", "#B388FF", "#FFD23F", "#2EC4B6", "#F78FB3"]


def _y_range(arrays: list, log: bool) -> list[float] | None:
    '''Axis range (in plotly's units: log10 for a log axis) that fits `arrays` with a margin.'''
    if not arrays:
        return None
    y = np.concatenate([np.asarray(a, dtype=float) for a in arrays])
    y = y[np.isfinite(y)]
    if log:
        y = y[y > 0]
    if y.size == 0:
        return None
    if log:
        lo, hi = np.log10(y.min()), np.log10(y.max())
        pad = 0.05 * max(hi - lo, 0.1)
    else:
        lo, hi = float(y.min()), float(y.max())
        pad = 0.05 * (hi - lo or 1.0)
    return [lo - pad, hi + pad]


# Peak-preserving decimation threshold: Mean view (12k pts) stays full-res; dense
# multi-shot views thin to ~2,000 min/max buckets per trace so sharp peaks survive.
MAX_UNTHINNED_POINTS = 40_000
THIN_BUCKETS = 2_000
DEFAULT_MAX_SHOTS = 20


def _thin_minmax(x: np.ndarray, y: np.ndarray,
                 max_buckets: int = THIN_BUCKETS) -> tuple[np.ndarray, np.ndarray]:
    '''
    Reduce a dense spectrum to at most `2 * max_buckets` points by keeping each bucket's
    minimum and maximum in wavelength order, so narrow emission peaks never disappear.
    '''
    n = len(x)
    if n <= 2 * max_buckets:
        return x, y
    edges = np.linspace(0, n, max_buckets + 1, dtype=int)
    idx = np.empty(2 * max_buckets, dtype=int)
    pos = 0
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            continue
        seg = y[a:b]
        i_min = a + int(np.argmin(seg))
        i_max = a + int(np.argmax(seg))
        if i_min <= i_max:
            idx[pos], idx[pos + 1] = i_min, i_max
        else:
            idx[pos], idx[pos + 1] = i_max, i_min
        pos += 2
    idx = idx[:pos]
    return x[idx], y[idx]


def spectrum_figure(f, view: str, method: str, params: dict,
                    show_baseline: bool, log_scale: bool = True,
                    wl_bounds: tuple[float, float] | None = None,
                    marked: dict[str, pd.DataFrame] | None = None,
                    file_key: str = "",
                    max_shots: int | None = None,
                    uirevision: str | None = None) -> go.Figure:
    wl = f.wavelengths
    # Baselines are always fitted on the full spectrum; the bounds only crop what is drawn.
    keep = np.ones(len(wl), dtype=bool) if wl_bounds is None else (
        (wl >= wl_bounds[0]) & (wl <= wl_bounds[1]))

    if view == "Mean":
        series = {"Mean": per_shot_spectrum(f)}
    elif view == "Locations":
        table = location_spectra(f)
        series = {f"Location {column}": table[column].to_numpy(dtype=float)
                  for column in table.columns}
    else:
        table = per_shot_columns(f)
        cols = list(table.columns[:max_shots]) if max_shots is not None else list(table.columns)
        series = {column: table[column].to_numpy(dtype=float) for column in cols}

    cache_id = file_key or str(f.path or id(f))
    shaded_ranges = cached_saturated_ranges(cache_id, f)
    param_items = tuple(sorted(params.items()))

    if show_baseline:
        fig = make_subplots(
            rows=2,
            cols=1,
            shared_xaxes=True,
            row_heights=[2, 1],
            vertical_spacing=0.1,
            subplot_titles=("Spectrum and baseline", "Baseline-corrected"),
        )
    else:
        fig = go.Figure()

    single = len(series) == 1
    top_vals, bottom_vals = [], []     # visible data, used to fit the y axes to the crop
    wl_vis = wl[keep]
    thin = len(series) * len(wl_vis) > MAX_UNTHINNED_POINTS

    for i, (name, intensities) in enumerate(series.items()):
        color = SPECTRUM_COLOR if single else SERIES_COLORS[i % len(SERIES_COLORS)]
        if show_baseline:
            corrected, baseline = cached_baseline(
                f"{cache_id}|{view}|{name}", wl, intensities, method, param_items
            )
            corrected_vis, baseline_vis = corrected[keep], baseline[keep]
            intensities_vis = np.asarray(intensities, dtype=float)[keep]
            top_vals += [intensities_vis, baseline_vis]
            bottom_vals.append(corrected_vis)
            x_s, y_s = _thin_minmax(wl_vis, intensities_vis) if thin else (wl_vis, intensities_vis)
            x_b, y_b = _thin_minmax(wl_vis, baseline_vis) if thin else (wl_vis, baseline_vis)
            x_c, y_c = _thin_minmax(wl_vis, corrected_vis) if thin else (wl_vis, corrected_vis)
            fig.add_trace(go.Scattergl(
                x=x_s,
                y=y_s,
                mode="lines",
                name=f"{name} spectrum",
                line={"color": color, "width": 1},
                hovertemplate="%{x:.3f} nm<br>%{y:.3g} counts<extra></extra>",
            ), row=1, col=1)
            fig.add_trace(go.Scattergl(
                x=x_b,
                y=y_b,
                mode="lines",
                name=f"{name} baseline",
                line={"color": BASELINE_COLOR if single else "#FFFFFF",
                      "width": 2.5, "dash": "dash"},
                hovertemplate="%{x:.3f} nm<br>%{y:.3g} counts<extra></extra>",
            ), row=1, col=1)
            fig.add_trace(go.Scattergl(
                x=x_c,
                y=y_c,
                mode="lines",
                name=f"{name} corrected",
                line={"color": CORRECTED_COLOR if single else color, "width": 1},
                hovertemplate="%{x:.3f} nm<br>%{y:.3g} counts<extra></extra>",
                showlegend=False,
            ), row=2, col=1)
        else:
            intensities_vis = np.asarray(intensities, dtype=float)[keep]
            top_vals.append(intensities_vis)
            x_s, y_s = _thin_minmax(wl_vis, intensities_vis) if thin else (wl_vis, intensities_vis)
            fig.add_trace(go.Scattergl(
                x=x_s,
                y=y_s,
                mode="lines",
                name=name,
                line={"color": color, "width": 1},
                hovertemplate="%{x:.3f} nm<br>%{y:.3g} counts<extra></extra>",
            ))

    top_range = _y_range(top_vals, log_scale)
    bottom_range = _y_range(bottom_vals, False)

    # Saturated intervals: draw once across paper height (shared x-axes align both panels),
    # skipping intervals outside the current wavelength crop.
    for lo, hi in shaded_ranges:
        if wl_bounds is not None and (hi < wl_bounds[0] or lo > wl_bounds[1]):
            continue
        fig.add_shape(
            type="rect",
            x0=lo,
            x1=hi,
            fillcolor="rgba(255, 165, 0, 0.18)",
            line_width=0,
            xref="x",
            yref="paper",
            y0=0,
            y1=1,
            layer="below",
        )

    # NIST line markers: one vertical-segment trace + one label/hover trace per element
    # (avoids hundreds of slow Plotly shapes and annotations).
    if marked and top_range is not None:
        y_lo = float(10 ** top_range[0]) if log_scale else float(top_range[0])
        y_hi = float(10 ** top_range[1]) if log_scale else float(top_range[1])
        total_lines = sum(len(t) for t in marked.values())
        show_text = total_lines <= 20
        trace_kwargs = {"row": 1, "col": 1} if show_baseline else {}
        for k, (element, table) in enumerate(marked.items()):
            if table.empty:
                continue
            color = LINE_COLORS[k % len(LINE_COLORS)]
            species_list: list[str] = table["species"].astype(str).tolist()
            wavelengths: list[float] = table["wavelength_nm"].astype(float).tolist()
            labels = [f"{element} {sp.split()[-1]} {nm:.2f}"
                      for sp, nm in zip(species_list, wavelengths)]
            seg_x: list[float | None] = []
            seg_y: list[float | None] = []
            for nm in wavelengths:
                seg_x.extend([nm, nm, None])
                seg_y.extend([y_lo, y_hi, None])
            fig.add_trace(go.Scattergl(
                x=seg_x,
                y=seg_y,
                mode="lines",
                name=f"{element} lines",
                line={"color": color, "width": 1, "dash": "dot"},
                opacity=0.7,
                hoverinfo="skip",
                legendgroup=f"nist_{element}",
            ), **trace_kwargs)
            fig.add_trace(go.Scatter(
                x=wavelengths,
                y=[y_hi] * len(wavelengths),
                mode="markers+text" if show_text else "markers",
                text=labels if show_text else None,
                textposition="bottom center",
                textfont={"size": 9, "color": color},
                marker={"color": color, "size": 5, "symbol": "triangle-down"},
                customdata=labels,
                hovertemplate="%{customdata} nm<extra></extra>",
                showlegend=False,
                legendgroup=f"nist_{element}",
            ), **trace_kwargs)

    fig.update_layout(
        height=650,
        hovermode="x unified",
        margin={"l": 55, "r": 20, "t": 50, "b": 50},
        legend={"orientation": "h", "y": 1.02, "x": 1, "xanchor": "right"},
        uirevision=uirevision or cache_id,
    )
    # Shared x-axis: label only the bottom axis so the top one does not collide
    # with the lower subplot's title.
    fig.update_xaxes(title_text="Wavelength (nm)", row=2 if show_baseline else None,
                     col=1 if show_baseline else None)
    axis_type = "log" if log_scale else "linear"
    if wl_bounds is not None:
        fig.update_xaxes(range=list(wl_bounds))
    if show_baseline:
        fig.update_yaxes(title_text="Intensity (counts)", type=axis_type,
                         range=top_range, row=1, col=1)
        fig.update_yaxes(title_text="Corrected", range=bottom_range, row=2, col=1)
    else:
        fig.update_yaxes(title_text="Intensity (counts)", type=axis_type, range=top_range)

    fig.update_layout(
        dragmode="zoom",
        modebar_remove=["lasso2d", "select2d"],
    )
    return fig

st.title("Inspect")

source = st.session_state.get("source")

if source is None:
    st.info("No data loaded yet.", icon=":material/info:")
    st.page_link("app_pages/load.py", label="Go to the Load page", icon=":material/upload_file:")
    st.stop()

# -----------------------------------------------------------------
# File picking logic

files = list(source)                                   # keys like "Ce/1_wt%/Ce1_300C.tdms"
if st.session_state.get("inspect_file") not in files:  # nothing picked yet, or new data loaded
    st.session_state.pop("inspect_file", None)
choice = st.selectbox(f"File ({len(files)} loaded)", files, key="inspect_file",
                      persist_state="session")

f = source[choice]                                     # the LIBSFile
st.caption(f"{f.describe()} · {f.path}")

# ------------------------------------------------------------------
# Draft manifest: label the loaded files here so the Study page needs no manifest file.
# Paths come from the loaded files, so nobody types them.

def _fill_from_names() -> None:
    '''Button callback: guess element / sample / temperature from the pattern.'''
    try:
        guess = guess_labels(files, st.session_state["draft_pattern"])
    except ValueError as e:
        st.session_state["draft_error"] = str(e)
        return
    st.session_state.pop("draft_error", None)
    st.session_state["draft"] = clean_manifest(draft_manifest(files, prefill=guess))
    st.session_state.pop("draft_editor", None)         # drop edits made to the old table


if source.manifest is None:
    # Which data the labels belong to; the Study page checks the same thing.
    loaded = (str(source.root), files)
    if st.session_state.get("draft_for") != loaded:    # new data loaded: start a fresh draft
        st.session_state["draft"] = clean_manifest(draft_manifest(files))
        st.session_state["draft_for"] = loaded
        st.session_state.pop("draft_editor", None)
        st.session_state.pop("draft_manifest", None)
    with st.expander("Label the files for a Study", icon=":material/label:"):
        c_text, c_info = st.columns([5, 1], vertical_alignment="center")
        c_text.caption("Tell the Study page which file is which. Files left blank are skipped.")
        with c_info.popover("What goes where?", icon=":material/info:", type="tertiary"):
            st.markdown(
                "**One row per file. Fill in three things:**\n"
                "- **element**: the element being measured, as a chemical symbol "
                "(`Ce`, `Gd`).\n"
                "- **sample**: any name that tells your samples apart, e.g. `1 wt%`. "
                "Files of the same sample at different temperatures share the same name.\n"
                "- **temperature**: a number, e.g. `300` (no `C` or units).\n\n"
                "Each sample needs exactly one file per temperature, and one at the "
                "*reference temperature* chosen on the Study page.\n\n"
                "**Shortcut:** if your folders or file names already hold this, type a pattern "
                "in *Fill from file names* and press **Fill**, then fix any gaps by hand. "
                "`{element}`, `{sample}` and `{temperature}` mark where each lives and `*` "
                "matches any other text. The `file` column is read-only; it is filled in for you.")
            st.dataframe(
                {"file": ["Ce/1_wt%/Ce1_300C.tdms", "Ce/1_wt%/Ce1_350C.tdms",
                          "Gd/1_wt%/Gd1_300C.tdms"],
                 "element": ["Ce", "Ce", "Gd"], "sample": ["Ce 1 wt%", "Ce 1 wt%", "Gd 1 wt%"],
                 "temperature": [300, 350, 300]}, hide_index=True)
            st.caption("The pattern `{element}/{sample}/*{temperature}*` would fill this table "
                       "from the file paths (it labels samples '<element> <sample>').")
        p1, p2 = st.columns([5, 1], vertical_alignment="bottom")
        p1.text_input("Fill from file names (optional)", key="draft_pattern",
                      persist_state="session", placeholder="{element}/{sample}/*{temperature}*",
                      help="Describe how your folder and file names are built; {element}, "
                           "{sample} and {temperature} mark where each one sits, and * matches "
                           "any other text. Example: Ce/1_wt%/Ce1_300C.tdms matches "
                           "{element}/{sample}/*{temperature}*")
        p2.button("Fill", on_click=_fill_from_names, width="stretch",
                  disabled=not st.session_state.get("draft_pattern"))
        if st.session_state.get("draft_error"):
            st.error(st.session_state["draft_error"])
        edited = st.data_editor(
            st.session_state["draft"], key="draft_editor", hide_index=True, width="stretch",
            disabled=["file"],
            column_config={
                "file": st.column_config.TextColumn(
                    "file", help="Path of the file, filled in for you."),
                "element": st.column_config.TextColumn(
                    "element", help="Chemical symbol of the element measured, e.g. Ce."),
                "sample": st.column_config.TextColumn(
                    "sample", help="Name of the sample, e.g. '1 wt%'. Use the same name for "
                                   "every temperature of one sample."),
                "temperature": st.column_config.NumberColumn(
                    "temperature", format="%g",
                    help="Number only, e.g. 300. Each sample needs a file at the reference "
                         "temperature.")})
        st.session_state["draft_manifest"] = edited
        gaps = missing_labels(edited)
        if gaps:
            st.caption("Not ready yet: " + "; ".join(
                f"{col} missing for {len(fs)} file(s)" if fs else f"{col} is empty"
                for col, fs in gaps.items()))
        else:
            n = len(labelled_rows(edited))
            st.caption(f":material/check_circle: {n} file(s) labelled and ready for the Study page.")
        st.download_button("Download as manifest.csv", manifest_csv(edited), "manifest.csv",
                           "text/csv", icon=":material/download:",
                           help="Keep it next to your data to load the same labels next time.")

# ------------------------------------------------------------------
# Raw spectra table: collapsed by default so 12k+ rows aren't serialized on every rerun.

raw_table = st.expander("Raw spectra table", icon=":material/table_view:", on_change="rerun")
if raw_table.open:
    with raw_table:
        st.dataframe(f.spectra, key="spectra_table",
                     alt="The spectra data of the selected file")


@st.fragment
def _spectrum_explorer(f, choice: str, file_key: str) -> None:
    '''Interactive spectrum controls and plot, isolated so tweaks don't rerun the whole page.'''
    method = st.segmented_control("Baseline", list(BASELINES), default="snip",
                                  key="inspect_baseline_method", required=True,
                                  persist_state="session")

    baseline = BASELINES[method]
    if baseline.description:
        st.caption(baseline.description)

    params: dict[str, int | float] = {}
    for name, default in baseline.defaults.items():
        param_key = f"inspect_baseline_{method}_{name}"
        if name == "lam":
            options = [1e4, 1e5, 1e6, 1e7, 1e8, 1e9]
            value = st.select_slider(
                "lam",
                options=options,
                value=default,
                format_func=lambda v: f"{v:.0e}",
                key=param_key,
                persist_state="session",
            )
            params[name] = value
        elif isinstance(default, int):
            if name == "max_half_window":
                minimum, maximum, step = 1, 100, 1
            else:
                minimum, maximum, step = 0, 1_000_000, 1
            value = st.slider(name, min_value=minimum, max_value=maximum, value=default,
                              step=step, key=param_key, persist_state="session")
            params[name] = value
        elif isinstance(default, float):
            if name == "p":
                minimum, maximum, step = 0.0, 1.0, 0.01
            else:
                minimum, maximum, step = 0.0, 1_000_000.0, default / 100 or 0.01
            value = st.slider(name, min_value=minimum, max_value=maximum, value=default,
                              step=step, key=param_key, persist_state="session")
            params[name] = value
        else:
            params[name] = st.number_input(name, value=float(default), key=param_key,
                                           persist_state="session")

    params = baseline_settings(method, params)

    view = st.segmented_control(
        "View",
        ["Mean", "Locations", "Single shot"],
        default="Mean",
        key="inspect_view",
        required=True,
        persist_state="session",
    )
    max_shots: int | None = None
    n_stored = f.spectra.shape[1]
    if view == "Single shot" and n_stored > DEFAULT_MAX_SHOTS:
        max_shots = st.slider(
            f"Max shots shown (file has {n_stored})",
            min_value=1, max_value=n_stored, value=min(DEFAULT_MAX_SHOTS, n_stored),
            key="inspect_max_shots", persist_state="session",
        )
        st.caption("Dense multi-shot plots use peak-preserving min/max thinning for smooth rendering.")

    show_baseline = st.checkbox("Show baseline", key="show_baseline",
                                persist_state="session")

    wl_all = np.asarray(f.wavelengths, dtype=float)
    wl_min, wl_max = float(wl_all.min()), float(wl_all.max())
    for _key in ("inspect_wl_min", "inspect_wl_max"):   # stale value from another file
        _v = st.session_state.get(_key)
        if _v is not None and not (wl_min <= _v <= wl_max):
            st.session_state.pop(_key)
    lo_col, hi_col = st.columns(2)
    lo = lo_col.number_input("Wavelength min (nm)", min_value=wl_min, max_value=wl_max,
                             value=wl_min, step=1.0, format="%.2f",
                             key="inspect_wl_min", persist_state="session")
    hi = hi_col.number_input("Wavelength max (nm)", min_value=wl_min, max_value=wl_max,
                             value=wl_max, step=1.0, format="%.2f",
                             key="inspect_wl_max", persist_state="session")
    if lo >= hi:
        st.warning("Min must be below max; showing the full range.", icon=":material/warning:")
        wl_bounds = (wl_min, wl_max)
    else:
        wl_bounds = (float(lo), float(hi))

    # NIST line selection is computed over the file's FULL wavelength range so zooming
    # wl_bounds only changes what is drawn, never silently altering the Study recipe.
    recipe_marked: dict[str, pd.DataFrame] = {}
    display_marked: dict[str, pd.DataFrame] = {}
    try:
        available = cached_nist_elements()
    except Exception:                  # database not built yet
        available = []
        st.caption("NIST line markers unavailable: build the database with `libs-viewer nist build`.")
    if available:
        picked = st.multiselect("Mark NIST lines for", available, key="inspect_line_elements",
                                persist_state="session")
        if picked:
            c1, c2 = st.columns(2)
            species = c1.multiselect("Ion stages", ["I", "II"], default=["I", "II"],
                                     key="inspect_line_species", persist_state="session")
            n_lines = c2.slider("Strongest lines per element (full spectrum)", 1, 40, 10,
                                key="inspect_line_count", persist_state="session")
            species_key = tuple(species)
            for element in picked:
                all_lines = cached_strong_lines(element, species_key)
                in_full = all_lines[all_lines["wavelength_nm"].between(wl_min, wl_max)].head(n_lines)
                recipe_marked[element] = in_full
                display_marked[element] = in_full[in_full["wavelength_nm"].between(*wl_bounds)]
            summary = "; ".join(
                f"{el}: {len(display_marked[el])}/{len(recipe_marked[el])} in view"
                for el in picked
            )
            st.caption(f"Study recipe uses the full-spectrum selection ({summary}). "
                       "Zooming does not change the Study recipe.")

    # The recipe the Study page applies: baseline settings plus the full-spectrum lines chosen here.
    st.session_state["recipe"] = {
        "baseline": method,
        "baseline_params": params,
        "lines": {el: [round(float(w), 4) for w in t.wavelength_nm]
                  for el, t in recipe_marked.items()},
    }

    log_scale = st.toggle("Log intensity scale", value=True, key="inspect_log_scale",
                          persist_state="session")

    # Keep interactive Plotly zoom across baseline/NIST/log tweaks; reset on new file or
    # explicit Wavelength min/max input changes.
    uirev = f"{file_key}|{wl_bounds[0]:.2f}-{wl_bounds[1]:.2f}"
    fig = spectrum_figure(
        f, view, method, params, show_baseline, log_scale, wl_bounds, display_marked,
        file_key=file_key, max_shots=max_shots, uirevision=uirev,
    )
    st.plotly_chart(
        fig,
        key="inspect_spectrum_plot",
        width="stretch",
        height=650,
        alt=f"{view} spectrum for {choice}, with saturated regions shaded.",
        config={"scrollZoom": True, "responsive": True},
    )


_spectrum_explorer(f, choice, f"{source.root}|{choice}")

