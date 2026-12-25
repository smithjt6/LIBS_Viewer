/**
 * Top-level application shell:
 *   - Instrument switcher (`LIBS` active, `ICP-MS` planned placeholder)
 *   - Page tabs (`Load`, `Inspect`, `Study`, `NIST`, `Settings`)
 *   - Live backend status indicator reading `GET /api/core/status`
 */

import { useCallback, useEffect, useState } from 'react';
import {
  getCoreStatus,
  type CoreStatusResponse,
  type DatasetResponse,
} from './api/client';
import { LoadPage } from './pages/LoadPage';

type Tab = 'load' | 'inspect' | 'study' | 'nist' | 'settings';

const TABS: { id: Tab; label: string; chunkHint?: string }[] = [
  { id: 'load', label: 'Load' },
  { id: 'inspect', label: 'Inspect', chunkHint: 'Chunk 3.2 — Plotly.js scattergl spectra, baselines & NIST overlays' },
  { id: 'study', label: 'Study', chunkHint: 'Chunk 3.3 — LIBSRecipe runner, live progress & ratio tables' },
  { id: 'nist', label: 'NIST Tables', chunkHint: 'Chunk 3.3 — Local NIST Handbook / ASD line browser' },
  { id: 'settings', label: 'Settings', chunkHint: 'Chunk 3.3 — Data paths, NIST DB status & Tier-3 builder' },
];

export function App() {
  const [activeTab, setActiveTab] = useState<Tab>('load');
  const [activeDataset, setActiveDataset] = useState<DatasetResponse | null>(null);
  const [status, setStatus] = useState<CoreStatusResponse | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);

  const refreshStatus = useCallback(async () => {
    try {
      const s = await getCoreStatus();
      setStatus(s);
      setStatusError(null);
    } catch (err) {
      setStatus(null);
      setStatusError(err instanceof Error ? err.message : 'Backend unreachable');
    }
  }, []);

  useEffect(() => {
    void refreshStatus();
  }, [refreshStatus]);

  const activeMeta = TABS.find((t) => t.id === activeTab);

  return (
    <div className="app-shell">
      <nav className="topbar">
        <div className="topbar-left">
          <span className="brand">LIBS Viewer</span>
          <div className="instrument-switcher" aria-label="Instrument">
            <button type="button" className="pill pill-active">
              LIBS
            </button>
            <button type="button" className="pill pill-disabled" disabled title="Coming in Phase 6">
              ICP-MS (Planned)
            </button>
          </div>
        </div>

        <div className="nav-tabs" role="tablist">
          {TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={activeTab === tab.id}
              className={`nav-tab ${activeTab === tab.id ? 'nav-tab-active' : ''}`}
              onClick={() => setActiveTab(tab.id)}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="topbar-right">
          {status ? (
            <span className="status-badge status-ok" title={`Data dir: ${status.paths.data_dir}`}>
              v{status.version} · {(status.session.total_estimated_bytes / 1e6).toFixed(1)} MB
            </span>
          ) : (
            <span
              className="status-badge status-offline"
              title={statusError ?? 'Start backend with: python scripts/dev_api.py'}
            >
              API offline
            </span>
          )}
        </div>
      </nav>

      <main className="main-content">
        {activeTab === 'load' ? (
          <LoadPage
            activeDataset={activeDataset}
            onDatasetLoaded={setActiveDataset}
            onSessionChanged={() => void refreshStatus()}
          />
        ) : (
          <div className="page">
            <div className="card">
              <h1>{activeMeta?.label}</h1>
              <p className="muted">{activeMeta?.chunkHint}</p>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
