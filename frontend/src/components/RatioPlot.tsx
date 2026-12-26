/**
 * Multi-panel Plotly.js ratio figure mirroring `src/ui/study_figures.py::ratio_figure`:
 * one subplot per sample showing each line's R_rel and the total's R_direct (grey dashed)
 * against temperature, relative to the study's reference temperature.
 */

import { useEffect, useRef } from 'react';
import Plotly from 'plotly.js-gl2d-dist-min';
import type { Annotations, Config, Data, Layout, Shape } from 'plotly.js';
import type { StudyResponse } from '../api/libs';

const TOTAL = 'Total';
const TOTAL_EXCL = 'Total (excl. sat.)';
const TOTAL_COLOR = '#8C8C8C';
const LINE_PALETTE = ['#4DA3FF', '#3DDC84', '#FFB000', '#C77DFF', '#2EC4B6', '#FF7F50'];

interface RatioPlotProps {
  study: StudyResponse;
  logY: boolean;
}

export function RatioPlot({ study, logY }: RatioPlotProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const samples = study.samples;
    if (samples.length === 0) return;

    const totalRow =
      typeof study.settings['total_row'] === 'string' ? study.settings['total_row'] : TOTAL_EXCL;
    const refTemp = Number(study.settings['ref'] ?? 300);

    const rRel = study.tables.r_rel;
    const rDirect = study.tables.r_direct;
    const colTemps = rRel.columns.map((c) => Number(c));

    // Index rows by (sample, rowLabel)
    const relBySample: Record<string, Record<string, (number | null)[]>> = {};
    rRel.index.forEach((idx, i) => {
      const sample = String(idx[0] ?? '');
      const rowName = String(idx[1] ?? '');
      if (!relBySample[sample]) relBySample[sample] = {};
      relBySample[sample][rowName] = rRel.data[i].map((v) => (typeof v === 'number' ? v : null));
    });

    const directBySample: Record<string, Record<string, (number | null)[]>> = {};
    rDirect.index.forEach((idx, i) => {
      const sample = String(idx[0] ?? '');
      const rowName = String(idx[1] ?? '');
      if (!directBySample[sample]) directBySample[sample] = {};
      directBySample[sample][rowName] = rDirect.data[i].map((v) =>
        typeof v === 'number' ? v : null,
      );
    });

    const nCols = samples.length;
    const gap = nCols > 1 ? 0.06 : 0;
    const width = (1 - gap * (nCols - 1)) / nCols;

    const traces: Data[] = [];
    const shapes: Partial<Shape>[] = [];
    const annotations: Partial<Annotations>[] = [];
    const layoutAxes: Record<string, unknown> = {};

    samples.forEach((sample, idx) => {
      const axisNum = idx === 0 ? '' : String(idx + 1);
      const xRef = `x${axisNum}` as 'x';
      const yRef = 'y'; // shared y-axis across all sample panels
      const x0 = idx * (width + gap);
      const x1 = x0 + width;

      const sampleRel = relBySample[sample] ?? {};
      const sampleDirect = directBySample[sample] ?? {};
      const validCols = colTemps
        .map((t, cIdx) => ({ t, cIdx }))
        .filter(({ cIdx }) =>
          Object.values(sampleRel).some((vals) => vals[cIdx] !== null && vals[cIdx] !== undefined),
        );

      const xVals = validCols.map((c) => c.t);
      const lineLabels = Object.keys(sampleRel).filter((k) => k !== TOTAL && k !== TOTAL_EXCL);

      lineLabels.forEach((label, lIdx) => {
        const yVals = validCols.map(({ cIdx }) => sampleRel[label][cIdx]);
        traces.push({
          type: 'scatter',
          mode: 'lines+markers',
          name: label,
          x: xVals,
          y: yVals,
          line: { color: LINE_PALETTE[lIdx % LINE_PALETTE.length], width: 2 },
          legendgroup: `${sample}/${label}`,
          xaxis: xRef,
          yaxis: yRef,
          hovertemplate: `${label}<br>%{x:g} °C: %{y:.3f}<extra></extra>`,
        });
      });

      const totalVals = sampleDirect[totalRow];
      if (totalVals) {
        traces.push({
          type: 'scatter',
          mode: 'lines+markers',
          name: totalRow === TOTAL_EXCL ? 'R_total (excl. sat.)' : 'R_total',
          x: xVals,
          y: validCols.map(({ cIdx }) => totalVals[cIdx]),
          line: { color: TOTAL_COLOR, dash: 'dash', width: 2 },
          marker: { symbol: 'square', color: TOTAL_COLOR },
          xaxis: xRef,
          yaxis: yRef,
          hovertemplate: 'R_total<br>%{x:g} °C: %{y:.3f}<extra></extra>',
        });
      }

      shapes.push({
        type: 'line',
        xref: `${xRef} domain` as 'x domain',
        yref: 'y',
        x0: 0,
        x1: 1,
        y0: 1,
        y1: 1,
        line: { color: TOTAL_COLOR, width: 0.7 },
      });

      annotations.push({
        text: sample,
        xref: 'paper',
        yref: 'paper',
        x: (x0 + x1) / 2,
        y: 1.06,
        xanchor: 'center',
        yanchor: 'bottom',
        showarrow: false,
        font: { color: '#e6edf5', size: 13 },
      });

      layoutAxes[`xaxis${axisNum}`] = {
        domain: [x0, x1],
        title: { text: 'Temperature (°C)' },
        tickvals: xVals,
        gridcolor: '#222c3a',
      };
    });

    const layout: Partial<Layout> = {
      height: 430,
      paper_bgcolor: '#171e29',
      plot_bgcolor: '#0f141b',
      font: { color: '#e6edf5', size: 12 },
      margin: { l: 60, r: 20, t: 50, b: 85 },
      legend: { orientation: 'h', y: -0.24 },
      uirevision: samples.join('|'),
      shapes,
      annotations,
      yaxis: {
        title: { text: `ratio to ${refTemp} °C` },
        type: logY ? 'log' : 'linear',
        autorange: true,
        // A zoomed linear range is meaningless on a log axis (and vice versa), so drop it on toggle.
        uirevision: `${samples.join('|')}|${logY}`,
        gridcolor: '#222c3a',
      },
      ...layoutAxes,
    };

    const config: Partial<Config> = {
      scrollZoom: true,
      doubleClick: 'reset+autosize',
      responsive: true,
      displaylogo: false,
      modeBarButtonsToRemove: ['lasso2d', 'select2d'],
    };

    void Plotly.react(el, traces, layout, config);
  }, [study, logY]);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      if (el.offsetWidth > 0) void Plotly.Plots.resize(el);
    });
    ro.observe(el);
    return () => {
      ro.disconnect();
      Plotly.purge(el);
    };
  }, []);

  return <div ref={containerRef} className="plot-container plot-container-ratio" />;
}
