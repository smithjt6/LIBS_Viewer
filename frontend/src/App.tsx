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
  type LIBSRecipe,
  type ManifestRow,
} from './api/client';
import { InspectPage } from './pages/InspectPage';
import { LoadPage } from './pages/LoadPage';

type Tab = 'load' | 'inspect' | 'study' | 'nist' | 'settings';

const DEFAULT_RECIPE: LIBSRecipe = {
  schema_version: 1,
  instrument: 'libs',
  baseline: 'snip',
  baseline_params: { max_half_window: 40 },
  lines: null,
  ref: 300,
  n_lines: 4,
  min_prominence: 0.25,
  interferents: null,
  total_row: 'Total (excl. sat.)',
  scatter: true,
};

const TABS: { id: Tab; label: string; chunkHint?: string }[] = [
  { id: 'load', label: 'Load' },
  { id: 'inspect', label: 'Inspect' },
  { id: 'study', label: 'Study', chunkHint: 'Chunk 3.3 — LIBSRecipe runner, live progress & ratio tables' },
  { id: 'nist', label: 'NIST Tables', chunkHint: 'Chunk 3.3 — Local NIST Handbook / ASD line browser' },
  { id: 'settings', label: 'Settings', chunkHint: 'Chunk 3.3 — Data paths, NIST DB status & Tier-3 builder' },
];

export function App() {
  const [activeTab, setActiveTab] = useState<Tab>('load');
  const [activeDataset, setActiveDataset] = useState<DatasetResponse | null>(null);
  const [recipe, setRecipe] = useState<LIBSRecipe>(DEFAULT_RECIPE);
  const [draftRows, setDraftRows] = useState<ManifestRow[]>([]);
  const [status, setStatus] = useState<CoreStatusResponse | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);

  const handleDatasetLoaded = useCallback((dataset: DatasetResponse | null) => {
    setActiveDataset(dataset);
    setDraftRows(
      dataset
        ? dataset.files.map((file) => ({
            file,
            element: null,
            sample: null,
            temperature: null,
            use_columns: null,
          }))
        : [],
    );
  }, []);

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
            onDatasetLoaded={handleDatasetLoaded}
            onSessionChanged={() => void refreshStatus()}
            onOpenInspect={() => setActiveTab('inspect')}
          />
        ) : activeTab === 'inspect' ? (
          <InspectPage
            dataset={activeDataset}
            recipe={recipe}
            onRecipeChange={setRecipe}
            draftRows={draftRows}
            onDraftRowsChange={setDraftRows}
            onNavigateToLoad={() => setActiveTab('load')}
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
