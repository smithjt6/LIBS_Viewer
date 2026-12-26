/**
 * Inspect page (Chunk 3.2):
 *   - File selector + collapsible acquisition summary & parameters
 *   - Draft manifest editor (when dataset wasn't loaded from a manifest)
 *   - Mean / Locations / Single shot views (with shot cap & peak-preserving thinning)
 *   - Dynamic baseline controls from `/api/libs/baselines` with 180 ms debounce
 *   - Instant client-side zoom, log/linear toggle, and NIST line overlays (zoom-independent recipe)
 *   - 60 fps Plotly.js (`scattergl`) spectrum plot
 */

import { useEffect, useMemo, useState } from 'react';
import type { Float32Frame } from '../api/binary';
import {
  ApiError,
  fitFileBaseline,
  getFileSpectrum,
  getFileSummary,
  getNistLines,
  listBaselines,
  listNistElements,
  type BaselineMethodInfo,
  type DatasetResponse,
  type FileSummaryResponse,
  type LIBSRecipe,
  type ManifestRow,
  type NISTLineRecord,
  type SpectrumView,
} from '../api/client';
import { filterNistLines, toRecipeLinesMap } from '../api/nistFilter';
import { DraftManifestEditor } from '../components/DraftManifestEditor';
import { SpectrumPlot } from '../components/SpectrumPlot';

const DEFAULT_MAX_SHOTS = 20;
const THIN_BUCKETS = 2000;
const BASELINE_DEBOUNCE_MS = 180;

interface InspectPageProps {
  dataset: DatasetResponse | null;
  recipe: LIBSRecipe;
  onRecipeChange: (recipe: LIBSRecipe) => void;
  draftRows: ManifestRow[];
  onDraftRowsChange: (rows: ManifestRow[]) => void;
  onNavigateToLoad: () => void;
}

export function InspectPage({
  dataset,
  recipe,
  onRecipeChange,
  draftRows,
  onDraftRowsChange,
  onNavigateToLoad,
}: InspectPageProps) {
  const files = dataset?.files ?? [];
  const [selectedFile, setSelectedFile] = useState<string>(files[0] ?? '');

  // Keep selectedFile valid whenever a new dataset is loaded.
  useEffect(() => {
    if (files.length === 0) {
      setSelectedFile('');
    } else if (!files.includes(selectedFile)) {
      setSelectedFile(files[0]);
    }
  }, [files, selectedFile]);

  // Reference metadata fetched once from FastAPI
  const [baselines, setBaselines] = useState<BaselineMethodInfo[]>([]);
  const [nistElements, setNistElements] = useState<string[]>([]);
  const [nistUnavailable, setNistUnavailable] = useState<string | null>(null);
  const [nistCache, setNistCache] = useState<Record<string, NISTLineRecord[]>>({});

  // View & baseline controls
  const [view, setView] = useState<SpectrumView>('mean');
  const [maxShots, setMaxShots] = useState<number>(DEFAULT_MAX_SHOTS);
  const [showBaseline, setShowBaseline] = useState<boolean>(false);
  const [method, setMethod] = useState<string>(recipe.baseline ?? 'snip');
  const [paramsByMethod, setParamsByMethod] = useState<Record<string, Record<string, number>>>({});
  const [logScale, setLogScale] = useState<boolean>(true);
  const [showDetails, setShowDetails] = useState<boolean>(false);
  const [baselineMode, setBaselineMode] = useState<'split' | 'corrected'>('split');

  // Wavelength crop (client-side display only; never alters the Study recipe)
  const [wlMinInput, setWlMinInput] = useState<number | null>(null);
  const [wlMaxInput, setWlMaxInput] = useState<number | null>(null);

  // NIST overlay controls (filtered 100% client-side)
  const [pickedElements, setPickedElements] = useState<string[]>([]);
  const [ionStages, setIonStages] = useState<string[]>(['I', 'II']);
  const [linesPerElement, setLinesPerElement] = useState<number>(10);

  // Server data for the active file
  const [summary, setSummary] = useState<FileSummaryResponse | null>(null);
  const [spectrumFrame, setSpectrumFrame] = useState<Float32Frame | null>(null);
  const [baselineFrame, setBaselineFrame] = useState<Float32Frame | null>(null);
  const [fittingBaseline, setFittingBaseline] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // 1. Fetch registered baselines + available NIST elements once on mount.
  useEffect(() => {
    void listBaselines()
      .then((res) => {
        setBaselines(res.methods);
        setParamsByMethod((prev) => {
          const next = { ...prev };
          for (const m of res.methods) {
            if (!next[m.name]) next[m.name] = { ...m.defaults };
          }
          return next;
        });
      })
      .catch((err) => console.warn('Could not fetch baselines:', err));

    void listNistElements()
      .then((res) => {
        setNistElements(res.elements);
        setNistUnavailable(null);
      })
      .catch((err) => {
        setNistElements([]);
        setNistUnavailable(
          err instanceof ApiError ? err.detail : 'NIST DB unavailable (`libs-viewer nist build`).',
        );
      });
  }, []);

  // 2. Fetch file summary whenever dataset or selectedFile changes.
  useEffect(() => {
    if (!dataset || !selectedFile) {
      setSummary(null);
      return;
    }
    let cancelled = false;
    setError(null);
    void getFileSummary(dataset.dataset_id, selectedFile)
      .then((s) => {
        if (cancelled) return;
        setSummary(s);
        if (s.wavelength_range_nm.length === 2) {
          const [lo, hi] = s.wavelength_range_nm;
          setWlMinInput((prev) => (prev !== null && prev >= lo && prev <= hi ? prev : lo));
          setWlMaxInput((prev) => (prev !== null && prev >= lo && prev <= hi ? prev : hi));
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [dataset, selectedFile]);

  const activeBaselineInfo = baselines.find((m) => m.name === method);
  const activeParams = useMemo(
    () => paramsByMethod[method] ?? activeBaselineInfo?.defaults ?? {},
    [paramsByMethod, method, activeBaselineInfo],
  );

  const shouldThin =
    (view === 'single_shot' && (summary?.n_spectra ?? 0) > 3) ||
    (view === 'locations' && (summary?.n_locations ?? 0) > 3);

  // 3. Fetch binary Float32 spectrum frame when file / view / maxShots changes.
  useEffect(() => {
    if (!dataset || !selectedFile) {
      setSpectrumFrame(null);
      return;
    }
    const controller = new AbortController();
    setError(null);
    void getFileSpectrum(dataset.dataset_id, selectedFile, {
      view,
      maxShots: view === 'single_shot' ? maxShots : null,
      thinMinmax: shouldThin ? THIN_BUCKETS : null,
      signal: controller.signal,
    })
      .then((frame) => setSpectrumFrame(frame))
      .catch((err) => {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        setError(err instanceof Error ? err.message : String(err));
      });
    return () => controller.abort();
  }, [dataset, selectedFile, view, maxShots, shouldThin]);

  // 4. Debounced baseline fitting when Show baseline is enabled or parameters change.
  useEffect(() => {
    if (!dataset || !selectedFile || !showBaseline) {
      setBaselineFrame(null);
      setFittingBaseline(false);
      return;
    }
    const controller = new AbortController();
    setFittingBaseline(true);
    const timer = window.setTimeout(() => {
      void fitFileBaseline(
        dataset.dataset_id,
        selectedFile,
        {
          method,
          params: activeParams,
          view,
          max_shots: view === 'single_shot' ? maxShots : null,
          thin_minmax: shouldThin ? THIN_BUCKETS : null,
        },
        controller.signal,
      )
        .then((frame) => {
          setBaselineFrame(frame);
          setError(null);
        })
        .catch((err) => {
          if (err instanceof DOMException && err.name === 'AbortError') return;
          setError(err instanceof Error ? err.message : String(err));
        })
        .finally(() => setFittingBaseline(false));
    }, BASELINE_DEBOUNCE_MS);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [dataset, selectedFile, showBaseline, method, activeParams, view, maxShots, shouldThin]);

  // 5. Fetch NIST lines ONCE per newly picked element; cache in browser state.
  useEffect(() => {
    const missing = pickedElements.filter((el) => !(el in nistCache));
    if (missing.length === 0) return;
    let cancelled = false;
    for (const el of missing) {
      void getNistLines(el)
        .then((res) => {
          if (!cancelled) {
            setNistCache((prev) => ({ ...prev, [el]: res.lines }));
          }
        })
        .catch((err) => console.warn(`Could not load NIST lines for ${el}:`, err));
    }
    return () => {
      cancelled = true;
    };
  }, [pickedElements, nistCache]);

  const fullWlRange: [number, number] = useMemo(() => {
    if (summary && summary.wavelength_range_nm.length === 2) {
      return [summary.wavelength_range_nm[0], summary.wavelength_range_nm[1]];
    }
    if (spectrumFrame && spectrumFrame.wl.length > 0) {
      return [spectrumFrame.wl[0], spectrumFrame.wl[spectrumFrame.wl.length - 1]];
    }
    return [186, 1050];
  }, [summary, spectrumFrame]);

  const wlBounds: [number, number] = useMemo(() => {
    const lo = wlMinInput ?? fullWlRange[0];
    const hi = wlMaxInput ?? fullWlRange[1];
    return lo < hi ? [lo, hi] : fullWlRange;
  }, [wlMinInput, wlMaxInput, fullWlRange]);

  // Filter cached NIST lines in the browser (0 ms, zoom-independent Study recipe!).
  const { recipeLines, displayLines } = useMemo(
    () =>
      filterNistLines(
        nistCache,
        pickedElements,
        ionStages,
        linesPerElement,
        fullWlRange,
        wlBounds,
      ),
    [nistCache, pickedElements, ionStages, linesPerElement, fullWlRange, wlBounds],
  );

  // Sync the typed LIBSRecipe up to App.tsx whenever baseline or full-spectrum NIST lines change.
  useEffect(() => {
    const linesMap = toRecipeLinesMap(recipeLines);
    onRecipeChange({
      ...recipe,
      baseline: method,
      baseline_params: activeParams,
      lines: linesMap,
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [method, activeParams, recipeLines]);

  if (!dataset) {
    return (
      <div className="page">
        <div className="card">
          <h1>Inspect</h1>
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

  function toggleElement(el: string) {
    setPickedElements((prev) =>
      prev.includes(el) ? prev.filter((item) => item !== el) : [...prev, el],
    );
  }

  function toggleStage(stage: string) {
    setIonStages((prev) =>
      prev.includes(stage) ? prev.filter((s) => s !== stage) : [...prev, stage],
    );
  }

  function updateBaselineParam(name: string, value: number) {
    setParamsByMethod((prev) => ({
      ...prev,
      [method]: { ...(prev[method] ?? activeBaselineInfo?.defaults ?? {}), [name]: value },
    }));
  }

  const uirevision = `${dataset.dataset_id}|${selectedFile}|${wlBounds[0].toFixed(2)}-${wlBounds[1].toFixed(2)}`;

  return (
    <div className="workspace-grid">
      {/* Persistent left control sidebar (top navigation ribbon stays untouched above) */}
      <aside className="workspace-sidebar card">
        {/* 1. File selector */}
        <div className="sidebar-section">
          <h3 className="sidebar-title">File ({files.length})</h3>
          <select
            id="inspect-file"
            className="select-input"
            aria-label="Active file"
            value={selectedFile}
            onChange={(e) => setSelectedFile(e.target.value)}
          >
            {files.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        </div>

        {/* 2. Spectrum view */}
        <div className="sidebar-section">
          <h3 className="sidebar-title">View</h3>
          <div className="segmented segmented-full">
            {(
              [
                ['mean', 'Mean'],
                ['locations', 'Locations'],
                ['single_shot', 'Single shot'],
              ] as const
            ).map(([val, label]) => (
              <button
                key={val}
                type="button"
                className={`seg-btn ${view === val ? 'seg-btn-active' : ''}`}
                onClick={() => setView(val)}
              >
                {label}
              </button>
            ))}
          </div>

          {view === 'single_shot' && summary && summary.n_spectra > DEFAULT_MAX_SHOTS && (
            <div className="field">
              <label>
                Max shots: <code>{maxShots}</code> / {summary.n_spectra}
              </label>
              <input
                type="range"
                min={1}
                max={summary.n_spectra}
                step={1}
                value={Math.min(maxShots, summary.n_spectra)}
                onChange={(e) => setMaxShots(Number(e.target.value))}
              />
            </div>
          )}
        </div>

        {/* 3. Baseline */}
        <div className="sidebar-section">
          <h3 className="sidebar-title">Baseline</h3>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={showBaseline}
              onChange={(e) => setShowBaseline(e.target.checked)}
            />
            Show baseline {fittingBaseline && <span className="muted">(fitting...)</span>}
          </label>

          {showBaseline && (
            <div className="segmented segmented-full">
              <button
                type="button"
                className={`seg-btn ${baselineMode === 'split' ? 'seg-btn-active' : ''}`}
                onClick={() => setBaselineMode('split')}
              >
                Raw + Corrected
              </button>
              <button
                type="button"
                className={`seg-btn ${baselineMode === 'corrected' ? 'seg-btn-active' : ''}`}
                onClick={() => setBaselineMode('corrected')}
              >
                Corrected only
              </button>
            </div>
          )}

          <div className="segmented segmented-full">
            {baselines.map((m) => (
              <button
                key={m.name}
                type="button"
                className={`seg-btn ${method === m.name ? 'seg-btn-active' : ''}`}
                onClick={() => setMethod(m.name)}
              >
                {m.name}
              </button>
            ))}
          </div>

          {activeBaselineInfo?.description && (
            <p className="muted">{activeBaselineInfo.description}</p>
          )}

          {activeBaselineInfo &&
            activeBaselineInfo.params.map((p) => {
              const current = activeParams[p.name] ?? p.default;
              if (p.options && p.options.length > 0) {
                const idx = Math.max(0, p.options.indexOf(current));
                return (
                  <div key={p.name} className="field">
                    <label>
                      {p.name}: <code>{current.toExponential(0)}</code>
                    </label>
                    <input
                      type="range"
                      min={0}
                      max={p.options.length - 1}
                      step={1}
                      value={idx}
                      onChange={(e) =>
                        updateBaselineParam(p.name, p.options![Number(e.target.value)])
                      }
                    />
                  </div>
                );
              }
              return (
                <div key={p.name} className="field">
                  <label>
                    {p.name}: <code>{current}</code>
                  </label>
                  <input
                    type="range"
                    min={p.min ?? 0}
                    max={p.max ?? 100}
                    step={p.step ?? 1}
                    value={current}
                    onChange={(e) => updateBaselineParam(p.name, Number(e.target.value))}
                  />
                </div>
              );
            })}
        </div>

        {/* 4. Wavelength crop (client-side) */}
        <div className="sidebar-section">
          <h3 className="sidebar-title">Wavelength range (nm)</h3>
          <div className="sidebar-grid-2">
            <div className="field">
              <label htmlFor="wl-min">Min</label>
              <input
                id="wl-min"
                type="number"
                step={1}
                value={wlMinInput ?? fullWlRange[0]}
                onChange={(e) => setWlMinInput(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="wl-max">Max</label>
              <input
                id="wl-max"
                type="number"
                step={1}
                value={wlMaxInput ?? fullWlRange[1]}
                onChange={(e) => setWlMaxInput(Number(e.target.value))}
              />
            </div>
          </div>
          <button
            type="button"
            className="btn-secondary"
            onClick={() => {
              setWlMinInput(fullWlRange[0]);
              setWlMaxInput(fullWlRange[1]);
            }}
          >
            Reset range
          </button>
        </div>

        {/* 5. Client-side NIST line overlays */}
        <div className="sidebar-section">
          <h3 className="sidebar-title">NIST overlays</h3>
          {nistUnavailable ? (
            <p className="muted">{nistUnavailable}</p>
          ) : (
            <>
              <select
                id="nist-add"
                className="select-input"
                aria-label="Mark NIST element"
                value=""
                onChange={(e) => {
                  if (e.target.value) toggleElement(e.target.value);
                }}
              >
                <option value="">+ Add element...</option>
                {nistElements
                  .filter((el) => !pickedElements.includes(el))
                  .map((el) => (
                    <option key={el} value={el}>
                      {el}
                    </option>
                  ))}
              </select>

              {pickedElements.length > 0 && (
                <>
                  <div className="field">
                    <label>Ion stages</label>
                    <div className="segmented segmented-full">
                      {['I', 'II'].map((st) => (
                        <button
                          key={st}
                          type="button"
                          className={`seg-btn ${ionStages.includes(st) ? 'seg-btn-active' : ''}`}
                          onClick={() => toggleStage(st)}
                        >
                          {st}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="field">
                    <label>
                      Lines / element (full range): <code>{linesPerElement}</code>
                    </label>
                    <input
                      type="range"
                      min={1}
                      max={40}
                      step={1}
                      value={linesPerElement}
                      onChange={(e) => setLinesPerElement(Number(e.target.value))}
                    />
                  </div>

                  <div className="chip-row">
                    {pickedElements.map((el) => (
                      <button
                        key={el}
                        type="button"
                        className="pill pill-active"
                        onClick={() => toggleElement(el)}
                        title="Click to remove"
                      >
                        {el} ({displayLines[el]?.length ?? 0}/{recipeLines[el]?.length ?? 0}) ×
                      </button>
                    ))}
                  </div>
                  <p className="muted">Zooming does not change the Study recipe.</p>
                </>
              )}
            </>
          )}
        </div>
      </aside>

      {/* Main full-width spectrum canvas + collapsible draft manifest underneath */}
      <div className="workspace-main">
        <section className="card">
          <div className="plot-header-bar">
            <div className="plot-header-title">
              <h2 title={summary?.path ?? selectedFile}>{selectedFile}</h2>
              <p className="muted">{summary ? summary.summary : 'Loading file metadata...'}</p>
            </div>

            <div className="plot-header-actions">
              <label className="checkbox-label">
                <input
                  type="checkbox"
                  checked={logScale}
                  onChange={(e) => setLogScale(e.target.checked)}
                />
                Log intensity
              </label>

              <button
                type="button"
                className="btn-secondary"
                onClick={() => setShowDetails((v) => !v)}
                disabled={!summary}
              >
                {showDetails ? 'Hide parameters' : 'File parameters'}
              </button>
            </div>
          </div>

          {showDetails && summary && (
            <div className="details-grid">
              <div>
                <strong>Storage:</strong> {summary.storage} ({summary.n_locations} locations,{' '}
                {summary.n_spectra} spectra, {summary.n_pixels} px)
              </div>
              <div>
                <strong>Saturation:</strong> {summary.n_saturated_spectra} saturated spectrum(a),{' '}
                {summary.saturated_ranges_nm.length} range(s)
              </div>
              {summary.varying_params.length > 0 && (
                <div className="alert alert-warn">
                  Varying settings across spectra: {summary.varying_params.join(', ')}
                </div>
              )}
              <div className="param-chips">
                {Object.entries(summary.params).map(([k, v]) => (
                  <span key={k} className="param-chip">
                    <span className="muted">{k}:</span> {v ?? '—'}
                  </span>
                ))}
              </div>
            </div>
          )}

          {error && (
            <div className="alert alert-error" role="alert">
              {error}
            </div>
          )}

          <SpectrumPlot
            spectrumFrame={spectrumFrame}
            baselineFrame={baselineFrame}
            showBaseline={showBaseline}
            baselineMode={baselineMode}
            logScale={logScale}
            wlBounds={wlBounds}
            markedLines={displayLines}
            uirevision={uirevision}
          />
        </section>

        {/* Draft manifest editor sits below the live plot so it never pushes the spectrum down */}
        {!dataset.has_manifest && (
          <DraftManifestEditor
            datasetId={dataset.dataset_id}
            rows={draftRows}
            onChange={onDraftRowsChange}
          />
        )}
      </div>
    </div>
  );
}
