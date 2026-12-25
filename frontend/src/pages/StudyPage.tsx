/**
 * Study page (Chunk 3.3):
 *   - Applies the typed `LIBSRecipe` carried over from Inspect
 *   - Runs `POST /api/libs/studies` in the background with live streamed NDJSON progress & Cancel
 *   - Displays RatioPlot, per-sample spectrum/baseline/measured-lines inspector, 5 tables, and .zip export
 */

import { useEffect, useMemo, useState } from 'react';
import type { Float32Frame } from '../api/binary';
import { cancelJob } from '../api/core';
import { ApiError, streamJobEvents, type JobStatusResponse } from '../api/http';
import {
  downloadStudyZip,
  getStudy,
  getStudySpectrum,
  submitStudy,
  unloadStudy,
  type DatasetResponse,
  type LIBSRecipe,
  type ManifestRow,
  type StudyResponse,
} from '../api/libs';
import type { NISTLineRecord } from '../api/nist';
import { findMissingManifestLabels } from '../api/nistFilter';
import { DataTable } from '../components/DataTable';
import { RatioPlot } from '../components/RatioPlot';
import { SpectrumPlot } from '../components/SpectrumPlot';

type StudyTab = 'figures' | 'r_rel' | 'r_direct' | 'areas' | 'scatter' | 'lines';

interface StudyPageProps {
  dataset: DatasetResponse | null;
  recipe: LIBSRecipe;
  draftRows: ManifestRow[];
  activeStudy: StudyResponse | null;
  onStudyChange: (study: StudyResponse | null) => void;
  onSessionChanged: () => void;
  onNavigateToLoad: () => void;
  onNavigateToInspect: () => void;
}

export function StudyPage({
  dataset,
  recipe,
  draftRows,
  activeStudy,
  onStudyChange,
  onSessionChanged,
  onNavigateToLoad,
  onNavigateToInspect,
}: StudyPageProps) {
  // Run configuration
  const [useMarkedLines, setUseMarkedLines] = useState<boolean>(false);
  const [refTemp, setRefTemp] = useState<number>(recipe.ref ?? 300);
  const [scatter, setScatter] = useState<boolean>(recipe.scatter ?? true);
  const [patternFallback, setPatternFallback] = useState<string>('');
  const [tempsFallback, setTempsFallback] = useState<string>('');

  // Background job progress
  const [runningJob, setRunningJob] = useState<JobStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [exporting, setExporting] = useState<boolean>(false);

  // Results viewer state
  const [tab, setTab] = useState<StudyTab>('figures');
  const [logY, setLogY] = useState<boolean>(true);
  const [selectedSample, setSelectedSample] = useState<string>('');
  const [selectedTemp, setSelectedTemp] = useState<number | null>(null);
  const [showStudyBaseline, setShowStudyBaseline] = useState<boolean>(true);
  const [studyWlMin, setStudyWlMin] = useState<number | null>(null);
  const [studyWlMax, setStudyWlMax] = useState<number | null>(null);
  const [studyFrame, setStudyFrame] = useState<Float32Frame | null>(null);

  // Keep selected sample/temperature synced when a new study completes
  useEffect(() => {
    if (!activeStudy || activeStudy.samples.length === 0) {
      setSelectedSample('');
      setSelectedTemp(null);
      setStudyFrame(null);
      return;
    }
    const sample = activeStudy.samples.includes(selectedSample)
      ? selectedSample
      : activeStudy.samples[0];
    setSelectedSample(sample);
    const temps = activeStudy.temperatures[sample] ?? [];
    setSelectedTemp((prev) => (prev !== null && temps.includes(prev) ? prev : (temps[0] ?? null)));
  }, [activeStudy, selectedSample]);

  // Fetch the selected study sample's binary Float32 spectrum (+ baseline if toggled)
  useEffect(() => {
    if (!activeStudy || !selectedSample || selectedTemp === null) {
      setStudyFrame(null);
      return;
    }
    const controller = new AbortController();
    void getStudySpectrum(activeStudy.study_id, {
      sample: selectedSample,
      temperature: selectedTemp,
      baseline: showStudyBaseline,
      signal: controller.signal,
    })
      .then((frame) => {
        setStudyFrame(frame);
        if (frame.wl.length > 0) {
          const lo = frame.wl[0];
          const hi = frame.wl[frame.wl.length - 1];
          setStudyWlMin((prev) => (prev !== null && prev >= lo && prev <= hi ? prev : lo));
          setStudyWlMax((prev) => (prev !== null && prev >= lo && prev <= hi ? prev : hi));
        }
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        setError(err instanceof Error ? err.message : String(err));
      });
    return () => controller.abort();
  }, [activeStudy, selectedSample, selectedTemp, showStudyBaseline]);

  const draftGaps = useMemo(() => findMissingManifestLabels(draftRows), [draftRows]);
  const draftReady = Object.keys(draftGaps).length === 0;
  const markedLines = recipe.lines ?? null;
  const hasMarkedLines = markedLines !== null && Object.keys(markedLines).length > 0;

  // Split studyFrame (which holds both `<t>` and `baseline:<t>` / `corrected:<t>`) for SpectrumPlot
  const { rawFrame, baseFrame } = useMemo(() => {
    if (!studyFrame || selectedTemp === null) return { rawFrame: null, baseFrame: null };
    const tKey = `${selectedTemp}`;
    const rawSeries = studyFrame.series[tKey];
    if (!rawSeries) return { rawFrame: null, baseFrame: null };

    const raw: Float32Frame = {
      header: { ...studyFrame.header, series_names: [tKey] },
      wl: studyFrame.wl,
      series: { [tKey]: rawSeries },
    };

    const bArr = studyFrame.series[`baseline:${tKey}`];
    const cArr = studyFrame.series[`corrected:${tKey}`];
    const base: Float32Frame | null =
      bArr && cArr
        ? {
            header: {
              ...studyFrame.header,
              series_names: [`baseline:${tKey}`, `corrected:${tKey}`],
            },
            wl: studyFrame.wl,
            series: { [`baseline:${tKey}`]: bArr, [`corrected:${tKey}`]: cArr },
          }
        : null;
    return { rawFrame: raw, baseFrame: base };
  }, [studyFrame, selectedTemp]);

  const measuredLineMarkers = useMemo<Record<string, NISTLineRecord[]>>(() => {
    const out: Record<string, NISTLineRecord[]> = {};
    if (!activeStudy || !selectedSample) return out;
    const sampleLines = activeStudy.lines[selectedSample] ?? {};
    const records: NISTLineRecord[] = Object.entries(sampleLines).map(([label, nm]) => ({
      species: label.split(' ').slice(0, 2).join(' '),
      wavelength_nm: nm,
      intensity: null,
    }));
    if (records.length > 0) out['Measured'] = records;
    return out;
  }, [activeStudy, selectedSample]);

  if (!dataset) {
    return (
      <div className="page">
        <div className="card">
          <h1>Study</h1>
          <p className="muted">No LIBS dataset is loaded yet.</p>
          <div>
            <button type="button" className="btn-primary" onClick={onNavigateToLoad}>
              Go to Load page
            </button>
          </div>
        </div>
      </div>
    );
  }

  async function handleRunStudy() {
    if (!dataset) return;
    setError(null);

    // Pick label source: loaded manifest, Inspect draft rows, or optional inline pattern.
    let manifest_rows: ManifestRow[] | null = null;
    let pattern: string | null = null;
    let temperatures: number[] | null = null;

    if (!dataset.has_manifest) {
      if (draftReady) {
        manifest_rows = draftRows;
      } else if (patternFallback.trim()) {
        pattern = patternFallback.trim();
        if (tempsFallback.trim()) {
          temperatures = tempsFallback
            .split(/[\s,]+/)
            .filter(Boolean)
            .map(Number);
          if (temperatures.some((t) => !Number.isFinite(t))) {
            setError('Temperatures must be numbers, e.g. 300, 350, 400.');
            return;
          }
        }
      } else {
        setError(
          'Label the files on the Inspect page, enter a file-name pattern below, or load a manifest.',
        );
        return;
      }
    }

    // Filter marked lines to elements present in draft rows if using draft rows
    let linesToUse = useMarkedLines && hasMarkedLines ? markedLines : null;
    if (linesToUse && manifest_rows) {
      const studyEls = new Set(
        manifest_rows.map((r) => r.element?.trim()).filter((e): e is string => Boolean(e)),
      );
      const filtered: Record<string, number[] | Record<string, number>> = {};
      for (const [el, vals] of Object.entries(linesToUse)) {
        if (studyEls.has(el)) filtered[el] = vals;
      }
      linesToUse = Object.keys(filtered).length > 0 ? filtered : null;
    }

    try {
      const submitted = await submitStudy({
        dataset_id: dataset.dataset_id,
        recipe: {
          ...recipe,
          ref: refTemp,
          scatter,
          lines: linesToUse,
        },
        manifest_rows,
        pattern,
        temperatures,
      });

      const finalJob = await streamJobEvents(submitted.job_id, (ev) => setRunningJob(ev));
      setRunningJob(null);

      if (finalJob.state === 'cancelled') {
        setError('Study was cancelled.');
        return;
      }
      if (finalJob.state === 'failed') {
        setError(finalJob.error ?? 'Study failed.');
        return;
      }

      const resultObj = finalJob.result as { study_id?: string } | null;
      if (!resultObj?.study_id) {
        setError('Study finished without returning a study_id.');
        return;
      }

      const fullStudy = await getStudy(resultObj.study_id);
      onStudyChange(fullStudy);
      onSessionChanged();
    } catch (err) {
      setRunningJob(null);
      setError(err instanceof ApiError || err instanceof Error ? err.message : String(err));
    }
  }

  async function handleCancel() {
    if (!runningJob) return;
    try {
      await cancelJob(runningJob.job_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleExportZip() {
    if (!activeStudy) return;
    setExporting(true);
    try {
      const blob = await downloadStudyZip(activeStudy.study_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `libs_study_${activeStudy.study_id.slice(0, 8)}.zip`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setExporting(false);
    }
  }

  async function handleUnloadStudy() {
    if (!activeStudy) return;
    try {
      await unloadStudy(activeStudy.study_id);
      onStudyChange(null);
      onSessionChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  const progressPct =
    runningJob && runningJob.total > 0
      ? Math.round((runningJob.done / runningJob.total) * 100)
      : 0;

  const fullStudyRange: [number, number] | null =
    studyFrame && studyFrame.wl.length > 0
      ? [studyFrame.wl[0], studyFrame.wl[studyFrame.wl.length - 1]]
      : null;
  const studyWlBounds: [number, number] | null =
    fullStudyRange &&
    studyWlMin !== null &&
    studyWlMax !== null &&
    studyWlMin < studyWlMax
      ? [studyWlMin, studyWlMax]
      : fullStudyRange;

  return (
    <div className="page">
      <header className="page-header">
        <h1>Study</h1>
        <p className="muted">
          Applies the recipe from Inspect across all samples and temperatures in{' '}
          <code>{dataset.source ?? dataset.dataset_id.slice(0, 8)}</code>.
        </p>
      </header>

      {/* Recipe & run configuration */}
      <section className="card">
        <div className="section-header">
          <div>
            <h2>Recipe</h2>
            <p className="muted">
              Baseline: <strong>{recipe.baseline ?? 'snip'}</strong> (
              {Object.entries(recipe.baseline_params ?? {})
                .map(([k, v]) => `${k} = ${v}`)
                .join(', ')}
              )
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={onNavigateToInspect}>
            Edit on Inspect
          </button>
        </div>

        <div className="controls-row">
          <div className="field field-compact">
            <label htmlFor="study-ref">Reference temperature (°C)</label>
            <input
              id="study-ref"
              type="number"
              step={10}
              value={refTemp}
              onChange={(e) => setRefTemp(Number(e.target.value))}
            />
          </div>

          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={useMarkedLines}
              disabled={!hasMarkedLines}
              onChange={(e) => setUseMarkedLines(e.target.checked)}
            />
            Measure lines marked on Inspect
            {hasMarkedLines && (
              <span className="muted">
                (
                {Object.entries(markedLines!)
                  .map(([el, w]) => `${el}: ${Array.isArray(w) ? w.length : Object.keys(w).length}`)
                  .join(', ')}
                )
              </span>
            )}
          </label>

          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={scatter}
              onChange={(e) => setScatter(e.target.checked)}
            />
            Compute location / shot scatter
          </label>
        </div>

        {/* Label source status */}
        {dataset.has_manifest ? (
          <p className="muted">Labels come from the manifest loaded on the Load page.</p>
        ) : draftReady ? (
          <p className="muted">Using the file labels set in the Inspect draft manifest editor.</p>
        ) : (
          <div className="field-row">
            <div className="field">
              <label htmlFor="study-pattern">
                File-name pattern (or label files on Inspect first)
              </label>
              <input
                id="study-pattern"
                type="text"
                value={patternFallback}
                onChange={(e) => setPatternFallback(e.target.value)}
                placeholder="{element}/{sample}/*{temperature}*"
              />
            </div>
            <div className="field field-compact">
              <label htmlFor="study-temps">Temperatures (optional)</label>
              <input
                id="study-temps"
                type="text"
                value={tempsFallback}
                onChange={(e) => setTempsFallback(e.target.value)}
                placeholder="300, 350, 400"
              />
            </div>
          </div>
        )}

        <div className="form-actions">
          <button
            type="button"
            className="btn-primary"
            disabled={runningJob !== null}
            onClick={() => void handleRunStudy()}
          >
            {runningJob ? 'Running study...' : 'Run study'}
          </button>

          {runningJob && (
            <button type="button" className="btn-secondary" onClick={() => void handleCancel()}>
              Cancel
            </button>
          )}
        </div>

        {runningJob && (
          <div className="progress-box">
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${progressPct}%` }} />
            </div>
            <p className="muted">
              {runningJob.message || runningJob.state} ({runningJob.done}/{runningJob.total})
            </p>
          </div>
        )}

        {error && (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        )}
      </section>

      {/* Study results */}
      {activeStudy && (
        <section className="card">
          <div className="section-header">
            <div>
              <h2>Study results</h2>
              <p className="muted">
                {activeStudy.samples.length} sample(s) · ID{' '}
                <code>{activeStudy.study_id.slice(0, 8)}</code>
              </p>
            </div>
            <div className="button-group">
              <button
                type="button"
                className="btn-primary"
                disabled={exporting}
                onClick={() => void handleExportZip()}
              >
                {exporting ? 'Preparing zip...' : 'Download results (.zip)'}
              </button>
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void handleUnloadStudy()}
              >
                Unload
              </button>
            </div>
          </div>

          {Object.keys(activeStudy.skipped_lines).length > 0 && (
            <div className="alert alert-warn">
              <strong>Some marked lines had no clear peak at the reference temperature:</strong>
              <ul>
                {Object.entries(activeStudy.skipped_lines).map(([s, labels]) => (
                  <li key={s}>
                    <strong>{s}</strong>: {labels.join(', ')}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {activeStudy.notes.length > 0 && (
            <div className="notes-box">
              {activeStudy.notes.map((n, i) => (
                <p key={i} className="muted">
                  • {n}
                </p>
              ))}
            </div>
          )}

          <div className="segmented" role="tablist">
            {(
              [
                ['figures', 'Figures'],
                ['r_rel', 'R_rel'],
                ['r_direct', 'R_direct'],
                ['areas', 'Areas'],
                ['scatter', 'Scatter'],
                ['lines', 'Lines used'],
              ] as const
            ).map(([id, label]) => (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={tab === id}
                className={`seg-btn ${tab === id ? 'seg-btn-active' : ''}`}
                onClick={() => setTab(id)}
              >
                {label}
              </button>
            ))}
          </div>

          {tab === 'figures' && (
            <div className="page">
              <div className="controls-row">
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={logY}
                    onChange={(e) => setLogY(e.target.checked)}
                  />
                  Log scale
                </label>
              </div>

              <RatioPlot study={activeStudy} logY={logY} />

              <h3>One spectrum (baseline & measured lines)</h3>
              <div className="controls-row">
                <div className="field field-compact">
                  <label htmlFor="study-sample">Sample</label>
                  <select
                    id="study-sample"
                    className="select-input"
                    value={selectedSample}
                    onChange={(e) => setSelectedSample(e.target.value)}
                  >
                    {activeStudy.samples.map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field field-compact">
                  <label htmlFor="study-temp">Temperature</label>
                  <select
                    id="study-temp"
                    className="select-input"
                    value={selectedTemp ?? ''}
                    onChange={(e) => setSelectedTemp(Number(e.target.value))}
                  >
                    {(activeStudy.temperatures[selectedSample] ?? []).map((t) => (
                      <option key={t} value={t}>
                        {t} °C
                      </option>
                    ))}
                  </select>
                </div>

                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={showStudyBaseline}
                    onChange={(e) => setShowStudyBaseline(e.target.checked)}
                  />
                  Show study baseline
                </label>

                {fullStudyRange && (
                  <>
                    <div className="field field-compact">
                      <label htmlFor="study-wl-min">Wavelength min (nm)</label>
                      <input
                        id="study-wl-min"
                        type="number"
                        step={1}
                        value={studyWlMin ?? fullStudyRange[0]}
                        onChange={(e) => setStudyWlMin(Number(e.target.value))}
                      />
                    </div>
                    <div className="field field-compact">
                      <label htmlFor="study-wl-max">Wavelength max (nm)</label>
                      <input
                        id="study-wl-max"
                        type="number"
                        step={1}
                        value={studyWlMax ?? fullStudyRange[1]}
                        onChange={(e) => setStudyWlMax(Number(e.target.value))}
                      />
                    </div>
                  </>
                )}
              </div>

              <SpectrumPlot
                spectrumFrame={rawFrame}
                baselineFrame={baseFrame}
                showBaseline={showStudyBaseline}
                logScale={logY}
                wlBounds={studyWlBounds}
                markedLines={measuredLineMarkers}
                uirevision={`${activeStudy.study_id}|${selectedSample}|${selectedTemp}|${studyWlBounds?.[0]?.toFixed(1) ?? ''}-${studyWlBounds?.[1]?.toFixed(1) ?? ''}`}
              />
            </div>
          )}

          {tab === 'r_rel' && <DataTable table={activeStudy.tables.r_rel} />}
          {tab === 'r_direct' && <DataTable table={activeStudy.tables.r_direct} />}
          {tab === 'areas' && <DataTable table={activeStudy.tables.areas} />}
          {tab === 'scatter' && (
            <DataTable
              table={activeStudy.tables.scatter}
              emptyMessage="Scatter was disabled or no multi-location / single-shot data was present."
            />
          )}
          {tab === 'lines' && (
            <div className="page">
              {Object.entries(activeStudy.line_tables).map(([el, tbl]) => (
                <div key={el} className="page">
                  <h3>{el}</h3>
                  <DataTable table={tbl} />
                </div>
              ))}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
