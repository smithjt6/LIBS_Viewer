/**
 * Load page (Chunk 3.1): load a .tdms file, folder, or manifest into the backend SessionStore,
 * preview warnings + overview table, and list or unload active LIBS datasets.
 */

import { useEffect, useState, type FormEvent } from 'react';
import {
  ApiError,
  listDatasets,
  loadDataset,
  unloadDataset,
  type DatasetResponse,
  type SessionEntryInfo,
} from '../api/client';
import { DataTable } from '../components/DataTable';

const MANIFEST_EXTENSIONS = ['.csv', '.xlsx', '.xlsm'];

function looksLikeManifest(pathText: string): boolean {
  const lower = pathText.trim().toLowerCase();
  return MANIFEST_EXTENSIONS.some((ext) => lower.endsWith(ext));
}

function looksLikeTdms(pathText: string): boolean {
  return pathText.trim().toLowerCase().endsWith('.tdms');
}

interface LoadPageProps {
  activeDataset: DatasetResponse | null;
  onDatasetLoaded: (dataset: DatasetResponse | null) => void;
  onSessionChanged: () => void;
  onOpenInspect?: () => void;
}

export function LoadPage({
  activeDataset,
  onDatasetLoaded,
  onSessionChanged,
  onOpenInspect,
}: LoadPageProps) {
  // Controlled form inputs: React state is the single source of truth for what's in each box.
  const [path, setPath] = useState('');
  const [folder, setFolder] = useState('');
  const [recursive, setRecursive] = useState(true);
  const [label, setLabel] = useState('');

  // Async request state
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [datasets, setDatasets] = useState<SessionEntryInfo[]>([]);

  const isManifest = looksLikeManifest(path);
  const isTdmsFile = looksLikeTdms(path);

  async function refreshDatasets() {
    try {
      const res = await listDatasets();
      setDatasets(res.datasets);
    } catch (err) {
      // Backend might not be running yet — App header already displays connection status.
      console.warn('Could not fetch datasets:', err);
    }
  }

  // `useEffect(..., [])` runs once when LoadPage first mounts.
  useEffect(() => {
    void refreshDatasets();
  }, []);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault(); // Prevent the browser's default HTML full-page reload on form submit!
    const cleanPath = path.trim().replace(/^"|"$/g, '');
    if (!cleanPath) {
      setError('Enter a .tdms file, folder, or manifest path first.');
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const res = await loadDataset({
        path: cleanPath,
        folder: isManifest && folder.trim() ? folder.trim() : null,
        recursive: !isManifest && !isTdmsFile && recursive,
        label: label.trim() || null,
      });
      onDatasetLoaded(res);
      await refreshDatasets();
      onSessionChanged();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }

  async function handleUnload(datasetId: string) {
    setError(null);
    try {
      await unloadDataset(datasetId);
      if (activeDataset?.dataset_id === datasetId) {
        onDatasetLoaded(null);
      }
      await refreshDatasets();
      onSessionChanged();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="page">
      <header className="page-header">
        <h1>Load data</h1>
        <p className="muted">
          Load a single <code>.tdms</code> file, a folder of files, or a manifest (<code>.csv</code> /{' '}
          <code>.xlsx</code>). Raw files are read-only and never modified.
        </p>
      </header>

      <form className="card" onSubmit={handleSubmit}>
        <div className="field">
          <label htmlFor="load-path">File, folder, or manifest path</label>
          <input
            id="load-path"
            type="text"
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="e.g. data/end_to_end  or  C:\data\Ce\manifest.csv"
          />
        </div>

        <div className="field-row">
          <div className="field">
            <label htmlFor="load-folder">Data folder (manifests only)</label>
            <input
              id="load-folder"
              type="text"
              value={folder}
              onChange={(e) => setFolder(e.target.value)}
              disabled={!isManifest}
              placeholder="Default: the manifest's folder"
            />
          </div>

          <div className="field">
            <label htmlFor="load-label">Optional label</label>
            <input
              id="load-label"
              type="text"
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              placeholder="e.g. Ce/Gd temp series"
            />
          </div>
        </div>

        <div className="form-actions">
          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={recursive}
              onChange={(e) => setRecursive(e.target.checked)}
              disabled={isManifest || isTdmsFile}
            />
            Include subfolders
          </label>

          <button type="submit" className="btn-primary" disabled={loading}>
            {loading ? 'Loading...' : 'Load dataset'}
          </button>
        </div>

        {error && (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        )}
      </form>

      {activeDataset && (
        <section className="card">
          <div className="section-header">
            <div>
              <h2>Currently loaded</h2>
              <p className="muted">
                {activeDataset.files.length} file(s) from <code>{activeDataset.source}</code> (ID:{' '}
                <code>{activeDataset.dataset_id.slice(0, 8)}</code>)
              </p>
            </div>
            <div className="button-group">
              {onOpenInspect && (
                <button type="button" className="btn-primary" onClick={onOpenInspect}>
                  Inspect spectra →
                </button>
              )}
              <button
                type="button"
                className="btn-secondary"
                onClick={() => void handleUnload(activeDataset.dataset_id)}
              >
                Unload
              </button>
            </div>
          </div>

          {activeDataset.warnings.length > 0 && (
            <div className="alert alert-warn">
              <strong>{activeDataset.warnings.length} warning(s) while loading:</strong>
              <ul>
                {activeDataset.warnings.map((w, i) => (
                  <li key={i}>{w}</li>
                ))}
              </ul>
            </div>
          )}

          <DataTable table={activeDataset.overview} />
        </section>
      )}

      <section className="card">
        <h2>Datasets in session ({datasets.length})</h2>
        {datasets.length === 0 ? (
          <p className="muted">No LIBS datasets loaded in the backend SessionStore yet.</p>
        ) : (
          <ul className="session-list">
            {datasets.map((d) => (
              <li key={d.id} className="session-item">
                <div>
                  <strong>{d.label || d.source || d.id.slice(0, 8)}</strong>
                  <span className="muted">
                    {' '}
                    · {(d.nbytes / 1e6).toFixed(1)} MB · <code>{d.id.slice(0, 8)}</code>
                  </span>
                </div>
                <button
                  type="button"
                  className="btn-secondary"
                  onClick={() => void handleUnload(d.id)}
                >
                  Unload
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
