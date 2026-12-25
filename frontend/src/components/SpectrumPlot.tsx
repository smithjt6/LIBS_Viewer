/**
 * Interactive WebGL spectrum chart powered by Plotly.js (`scattergl`).
 *
 * All visual changes — zooming, panning, linear/log y-axis toggle, wavelength cropping,
 * and NIST line overlays — update the WebGL canvas in-place via `Plotly.react()` with
 * zero Python round-trips.
 */

import { useEffect, useRef } from 'react';
import Plotly from 'plotly.js-gl2d-dist-min';
import type { Config, Data, Layout, Shape } from 'plotly.js';
import type { Float32Frame } from '../api/binary';
import type { NISTLineRecord } from '../api/client';

const SPECTRUM_COLOR = '#4DA3FF';
const BASELINE_COLOR = '#FF3B6B';
const CORRECTED_COLOR = '#3DDC84';
const LINE_COLORS = ['#FFB000', '#C77DFF', '#00D1D1', '#FF7F50', '#A0E426', '#F5F5F5'];
const SERIES_COLORS = ['#4DA3FF', '#3DDC84', '#B388FF', '#FFD23F', '#2EC4B6', '#F78FB3'];

interface SpectrumPlotProps {
  spectrumFrame: Float32Frame | null;
  baselineFrame: Float32Frame | null;
  showBaseline: boolean;
  logScale: boolean;
  wlBounds: [number, number] | null;
  markedLines: Record<string, NISTLineRecord[]>;
  /** Keeps user zoom/pan across control tweaks until this key changes (new file or bounds). */
  uirevision: string;
}

function sliceBounds(wl: Float32Array, bounds: [number, number] | null): [number, number] {
  if (!bounds || wl.length === 0) return [0, wl.length];
  let lo = 0;
  let hi = wl.length;
  while (lo < wl.length && wl[lo] < bounds[0]) lo++;
  while (hi > lo && wl[hi - 1] > bounds[1]) hi--;
  return [lo, hi];
}

function computeYRange(arrays: Float32Array[], log: boolean): [number, number] | undefined {
  let min = Infinity;
  let max = -Infinity;
  for (const arr of arrays) {
    for (let i = 0; i < arr.length; i++) {
      const v = arr[i];
      if (!Number.isFinite(v)) continue;
      if (log && v <= 0) continue;
      if (v < min) min = v;
      if (v > max) max = v;
    }
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) return undefined;
  if (log) {
    const lo = Math.log10(min);
    const hi = Math.log10(max);
    const pad = 0.05 * Math.max(hi - lo, 0.1);
    return [lo - pad, hi + pad];
  }
  const pad = 0.05 * (max - min || 1.0);
  return [min - pad, max + pad];
}

export function SpectrumPlot({
  spectrumFrame,
  baselineFrame,
  showBaseline,
  logScale,
  wlBounds,
  markedLines,
  uirevision,
}: SpectrumPlotProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || !spectrumFrame) return;

    const { wl, series, header } = spectrumFrame;
    const [loIdx, hiIdx] = sliceBounds(wl, wlBounds);
    const wlVis = wl.subarray(loIdx, hiIdx);
    const seriesNames = header.series_names;
    const single = seriesNames.length === 1;
    const hasBaselinePanel = showBaseline && baselineFrame !== null;

    const traces: Data[] = [];
    const topVals: Float32Array[] = [];
    const bottomVals: Float32Array[] = [];

    seriesNames.forEach((name, i) => {
      const color = single ? SPECTRUM_COLOR : SERIES_COLORS[i % SERIES_COLORS.length];
      const yVis = series[name].subarray(loIdx, hiIdx);
      topVals.push(yVis);

      traces.push({
        type: 'scattergl',
        mode: 'lines',
        x: wlVis,
        y: yVis,
        name: hasBaselinePanel ? `${name} spectrum` : name,
        line: { color, width: 1 },
        hovertemplate: '%{x:.3f} nm<br>%{y:.3g} counts<extra></extra>',
        xaxis: 'x',
        yaxis: 'y',
      });

      if (hasBaselinePanel && baselineFrame) {
        const bWl = baselineFrame.wl;
        const [bLo, bHi] = sliceBounds(bWl, wlBounds);
        const bWlVis = bWl.subarray(bLo, bHi);
        const bArr = baselineFrame.series[`baseline:${name}`];
        const cArr = baselineFrame.series[`corrected:${name}`];

        if (bArr) {
          const bVis = bArr.subarray(bLo, bHi);
          topVals.push(bVis);
          traces.push({
            type: 'scattergl',
            mode: 'lines',
            x: bWlVis,
            y: bVis,
            name: `${name} baseline`,
            line: { color: single ? BASELINE_COLOR : '#FFFFFF', width: 2.5, dash: 'dash' },
            hovertemplate: '%{x:.3f} nm<br>%{y:.3g} counts<extra></extra>',
            xaxis: 'x',
            yaxis: 'y',
          });
        }
        if (cArr) {
          const cVis = cArr.subarray(bLo, bHi);
          bottomVals.push(cVis);
          traces.push({
            type: 'scattergl',
            mode: 'lines',
            x: bWlVis,
            y: cVis,
            name: `${name} corrected`,
            line: { color: single ? CORRECTED_COLOR : color, width: 1 },
            hovertemplate: '%{x:.3f} nm<br>%{y:.3g} counts<extra></extra>',
            showlegend: false,
            xaxis: 'x2',
            yaxis: 'y2',
          });
        }
      }
    });

    const topRange = computeYRange(topVals, logScale);
    const bottomRange = computeYRange(bottomVals, false);

    // NIST markers: 1 vertical-segment WebGL trace + 1 top-label/hover trace per element.
    if (topRange) {
      const yLo = logScale ? 10 ** topRange[0] : topRange[0];
      const yHi = logScale ? 10 ** topRange[1] : topRange[1];
      const elements = Object.keys(markedLines);
      const totalLines = elements.reduce((acc, k) => acc + markedLines[k].length, 0);
      const showText = totalLines <= 20;

      elements.forEach((element, k) => {
        const lines = markedLines[element];
        if (!lines || lines.length === 0) return;
        const color = LINE_COLORS[k % LINE_COLORS.length];
        const segX: (number | null)[] = [];
        const segY: (number | null)[] = [];
        const labelX: number[] = [];
        const labels: string[] = [];

        for (const line of lines) {
          const stage = line.species.split(' ').at(-1) ?? '';
          segX.push(line.wavelength_nm, line.wavelength_nm, null);
          segY.push(yLo, yHi, null);
          labelX.push(line.wavelength_nm);
          labels.push(`${element} ${stage} ${line.wavelength_nm.toFixed(2)}`);
        }

        traces.push({
          type: 'scattergl',
          mode: 'lines',
          x: segX,
          y: segY,
          name: `${element} lines`,
          line: { color, width: 1, dash: 'dot' },
          opacity: 0.7,
          hoverinfo: 'skip',
          legendgroup: `nist_${element}`,
          xaxis: 'x',
          yaxis: 'y',
        });

        traces.push({
          type: 'scatter',
          mode: showText ? 'text+markers' : 'markers',
          x: labelX,
          y: labelX.map(() => yHi),
          text: showText ? labels : undefined,
          textposition: 'bottom center',
          textfont: { size: 9, color },
          marker: { color, size: 5, symbol: 'triangle-down' },
          customdata: labels,
          hovertemplate: '%{customdata} nm<extra></extra>',
          showlegend: false,
          legendgroup: `nist_${element}`,
          xaxis: 'x',
          yaxis: 'y',
        });
      });
    }

    // Saturated wavelength intervals shaded once across paper height.
    const shapes: Partial<Shape>[] = [];
    for (const [lo, hi] of header.saturated_ranges_nm) {
      if (wlBounds && (hi < wlBounds[0] || lo > wlBounds[1])) continue;
      shapes.push({
        type: 'rect',
        x0: lo,
        x1: hi,
        xref: 'x',
        yref: 'paper',
        y0: 0,
        y1: 1,
        fillcolor: 'rgba(255, 165, 0, 0.18)',
        line: { width: 0 },
        layer: 'below',
      });
    }

    const layout: Partial<Layout> = {
      height: hasBaselinePanel ? 640 : 520,
      paper_bgcolor: '#171e29',
      plot_bgcolor: '#0f141b',
      font: { color: '#e6edf5', size: 12 },
      hovermode: 'x unified',
      dragmode: 'zoom',
      uirevision,
      margin: { l: 60, r: 20, t: 40, b: 50 },
      legend: { orientation: 'h', y: 1.06, x: 1, xanchor: 'right' },
      shapes,
      xaxis: {
        title: hasBaselinePanel ? undefined : { text: 'Wavelength (nm)' },
        showticklabels: !hasBaselinePanel,
        range: wlBounds ? [wlBounds[0], wlBounds[1]] : undefined,
        gridcolor: '#222c3a',
        matches: hasBaselinePanel ? 'x2' : undefined,
      },
      yaxis: {
        title: { text: 'Intensity (counts)' },
        type: logScale ? 'log' : 'linear',
        range: topRange,
        domain: hasBaselinePanel ? [0.38, 1.0] : [0, 1],
        gridcolor: '#222c3a',
      },
      ...(hasBaselinePanel
        ? {
            xaxis2: {
              title: { text: 'Wavelength (nm)' },
              range: wlBounds ? [wlBounds[0], wlBounds[1]] : undefined,
              anchor: 'y2',
              gridcolor: '#222c3a',
            },
            yaxis2: {
              title: { text: 'Corrected' },
              range: bottomRange,
              domain: [0.0, 0.3],
              anchor: 'x2',
              gridcolor: '#222c3a',
            },
          }
        : {}),
    };

    const config: Partial<Config> = {
      scrollZoom: true,
      responsive: true,
      displaylogo: false,
      modeBarButtonsToRemove: ['lasso2d', 'select2d'],
    };

    void Plotly.react(el, traces, layout, config);
  }, [spectrumFrame, baselineFrame, showBaseline, logScale, wlBounds, markedLines, uirevision]);

  // Keep Plotly sized smoothly on container resizes, and clean up WebGL context on unmount.
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      if (el.offsetWidth > 0) {
        void Plotly.Plots.resize(el);
      }
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      Plotly.purge(el);
    };
  }, []);

  if (!spectrumFrame) {
    return (
      <div className="plot-placeholder">
        <p className="muted">Loading spectrum...</p>
      </div>
    );
  }

  return <div ref={containerRef} className="plot-container" />;
}
