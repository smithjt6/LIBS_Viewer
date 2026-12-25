/**
 * Settings page (Chunk 3.3 — Tier 3 user-only controls):
 *   - Per-user data paths & SessionStore memory budget
 *   - Local NIST Handbook & ASD database status + row counts
 *   - Tier-3 background NIST Handbook database builder with streamed progress & Cancel
 */

import { useCallback, useEffect, useState } from 'react';
import { cancelJob, type CoreStatusResponse } from '../api/core';
import { ApiError, streamJobEvents, type JobStatusResponse } from '../api/http';
import { getNistStatus, startNistBuild, type NISTStatusResponse } from '../api/nist';

interface SettingsPageProps {
  coreStatus: CoreStatusResponse | null;
  onRefreshStatus: () => void;
}

export function SettingsPage({ coreStatus, onRefreshStatus }: SettingsPageProps) {
  const [nistStatus, setNistStatus] = useState<NISTStatusResponse | null>(null);
  const [elementsText, setElementsText] = useState('');
  const [forceRefresh, setForceRefresh] = useState(false);
  const [useCache, setUseCache] = useState(true);
  const [buildJob, setBuildJob] = useState<JobStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const refreshNistStatus = useCallback(async () => {
    try {
      const s = await getNistStatus();
      setNistStatus(s);
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void refreshNistStatus();
  }, [refreshNistStatus]);

  async function handleStartBuild() {
    setError(null);
    setNotice(null);
    const parsedElements = elementsText.trim()
      ? elementsText
          .split(/[\s,]+/)
          .map((s) => s.trim())
          .filter(Boolean)
      : null;

    try {
      const submitted = await startNistBuild({
        source: 'handbook',
        elements: parsedElements,
        force_refresh: forceRefresh,
        use_cache: useCache,
      });
      const finalJob = await streamJobEvents(submitted.job_id, (ev) => setBuildJob(ev));
      setBuildJob(null);
      if (finalJob.state === 'cancelled') {
        setNotice('NIST database build was cancelled.');
      } else if (finalJob.state === 'failed') {
        setError(finalJob.error ?? 'NIST database build failed.');
      } else {
        setNotice('NIST Handbook database build finished.');
        await refreshNistStatus();
        onRefreshStatus();
      }
    } catch (err) {
      setBuildJob(null);
      setError(err instanceof ApiError || err instanceof Error ? err.message : String(err));
    }
  }

  async function handleCancelBuild() {
    if (!buildJob) return;
    try {
      await cancelJob(buildJob.job_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  const pct =
    buildJob && buildJob.total > 0 ? Math.round((buildJob.done / buildJob.total) * 100) : 0;

  return (
    <div className="page">
      <header className="page-header">
        <h1>Settings</h1>
        <p className="muted">
          Local paths, in-memory session budget, and user-only (Tier 3) NIST database management.
        </p>
      </header>

      {/* Core status & paths */}
      <section className="card">
        <div className="section-header">
          <h2>Local environment & SessionStore</h2>
          <button type="button" className="btn-secondary" onClick={onRefreshStatus}>
            Refresh
          </button>
        </div>

        {coreStatus ? (
          <div className="details-grid">
            <div>
              <strong>libs_viewer version:</strong> <code>{coreStatus.version}</code>
            </div>
            <div>
              <strong>Data folder:</strong> <code>{coreStatus.paths.data_dir}</code>
            </div>
            <div>
              <strong>NIST DB:</strong> <code>{coreStatus.paths.nist_db}</code>
            </div>
            <div>
              <strong>NIST page cache:</strong> <code>{coreStatus.paths.nist_cache}</code>
            </div>
            <div>
              <strong>Session memory:</strong>{' '}
              {(coreStatus.session.total_estimated_bytes / 1e6).toFixed(1)} MB ·{' '}
              {coreStatus.session.counts_by_bucket.datasets} dataset(s),{' '}
              {coreStatus.session.counts_by_bucket.studies} study(ies)
            </div>
          </div>
        ) : (
          <p className="muted">Backend offline. Start with `python scripts/dev_api.py`.</p>
        )}
      </section>

      {/* NIST database status & Tier 3 builder */}
      <section className="card">
        <div className="section-header">
          <div>
            <h2>NIST line databases (Tier 3 — user only)</h2>
            <p className="muted">
              Building or refreshing downloads Tables 1–7 politely from physics.nist.gov and keeps a
              local raw-page cache for offline rebuilds. Never exposed to LLMs / MCP.
            </p>
          </div>
          <button type="button" className="btn-secondary" onClick={() => void refreshNistStatus()}>
            Check status
          </button>
        </div>

        {nistStatus && (
          <div className="field-row">
            <div className="db-card">
              <h3>NIST Handbook</h3>
              <p className="muted">
                <code>{nistStatus.handbook.path}</code>
              </p>
              {nistStatus.handbook.exists ? (
                <>
                  <p>
                    <span className="status-badge status-ok">Ready</span>{' '}
                    {((nistStatus.handbook.size_bytes ?? 0) / 1e6).toFixed(1)} MB ·{' '}
                    {nistStatus.handbook.elements ?? 0} elements
                  </p>
                  {nistStatus.handbook.rows && (
                    <div className="param-chips">
                      {Object.entries(nistStatus.handbook.rows).map(([tbl, count]) => (
                        <span key={tbl} className="param-chip">
                          <span className="muted">{tbl}:</span> {count.toLocaleString()}
                        </span>
                      ))}
                    </div>
                  )}
                </>
              ) : (
                <p>
                  <span className="status-badge status-offline">Not built yet</span>
                </p>
              )}
            </div>

            <div className="db-card">
              <h3>NIST ASD (Planned)</h3>
              <p className="muted">
                <code>{nistStatus.asd.path}</code>
              </p>
              <p>
                <span className="status-badge status-offline">
                  {nistStatus.asd.exists ? 'Present' : 'Coming in Phase 5.3'}
                </span>
              </p>
            </div>
          </div>
        )}

        <div className="field-row">
          <div className="field">
            <label htmlFor="nist-elements">
              Elements to build / top up (blank = all 99 elements)
            </label>
            <input
              id="nist-elements"
              type="text"
              value={elementsText}
              onChange={(e) => setElementsText(e.target.value)}
              placeholder="e.g. Ce, Gd, U   (or leave blank for all Z=1..99)"
            />
          </div>
        </div>

        <div className="controls-row">
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={useCache}
              onChange={(e) => setUseCache(e.target.checked)}
            />
            Use / keep raw page cache
          </label>
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={forceRefresh}
              onChange={(e) => setForceRefresh(e.target.checked)}
            />
            Force re-parse existing elements
          </label>
        </div>

        <div className="form-actions">
          <button
            type="button"
            className="btn-primary"
            disabled={buildJob !== null}
            onClick={() => void handleStartBuild()}
          >
            {buildJob ? 'Building NIST DB...' : 'Build / refresh Handbook DB'}
          </button>
          {buildJob && (
            <button type="button" className="btn-secondary" onClick={() => void handleCancelBuild()}>
              Cancel build
            </button>
          )}
        </div>

        {buildJob && (
          <div className="progress-box">
            <div className="progress-track">
              <div className="progress-fill" style={{ width: `${pct}%` }} />
            </div>
            <p className="muted">
              {buildJob.message || buildJob.state} ({buildJob.done}/{buildJob.total})
            </p>
          </div>
        )}

        {notice && <div className="alert alert-ok">{notice}</div>}
        {error && (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        )}
      </section>
    </div>
  );
}
