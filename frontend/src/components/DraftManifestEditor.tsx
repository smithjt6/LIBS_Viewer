/**
 * Collapsible draft manifest editor (Chunk 3.2):
 *   - Fill labels from file names using a pattern (`POST /api/libs/datasets/{id}/draft-manifest/fill`)
 *   - Edit element / sample / temperature inline for each file
 *   - Live readiness indicator + one-click `manifest.csv` download
 */

import { useState } from 'react';
import { ApiError, fillDraftManifest, type ManifestRow } from '../api/client';
import { findMissingManifestLabels, manifestRowsToCsv } from '../api/nistFilter';

interface DraftManifestEditorProps {
  datasetId: string;
  rows: ManifestRow[];
  onChange: (rows: ManifestRow[]) => void;
}

export function DraftManifestEditor({ datasetId, rows, onChange }: DraftManifestEditorProps) {
  const [open, setOpen] = useState(false);
  const [pattern, setPattern] = useState('{element}/{sample}/*{temperature}*');
  const [tempsText, setTempsText] = useState('');
  const [filling, setFilling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const gaps = findMissingManifestLabels(rows);
  const gapKeys = Object.keys(gaps);
  const labelledCount = rows.filter(
    (r) =>
      (r.element && r.element.trim() !== '') ||
      (r.sample && r.sample.trim() !== '') ||
      r.temperature !== null,
  ).length;

  async function handleFill() {
    if (!pattern.trim()) return;
    setFilling(true);
    setError(null);
    try {
      const temperatures = tempsText.trim()
        ? tempsText
            .split(/[\s,]+/)
            .filter(Boolean)
            .map(Number)
        : null;
      if (temperatures && temperatures.some((t) => !Number.isFinite(t))) {
        setError('Temperatures must be space- or comma-separated numbers, e.g. 300, 350, 400.');
        return;
      }
      const res = await fillDraftManifest(datasetId, {
        pattern: pattern.trim(),
        temperatures,
      });
      onChange(res.rows);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : String(err));
    } finally {
      setFilling(false);
    }
  }

  function updateCell(idx: number, field: 'element' | 'sample' | 'temperature', raw: string) {
    const next = rows.map((row, i) => {
      if (i !== idx) return row;
      if (field === 'temperature') {
        const trimmed = raw.trim();
        const parsed = trimmed === '' ? null : Number(trimmed);
        return { ...row, temperature: parsed !== null && Number.isFinite(parsed) ? parsed : null };
      }
      return { ...row, [field]: raw.trim() === '' ? null : raw };
    });
    onChange(next);
  }

  function handleDownloadCsv() {
    const csv = manifestRowsToCsv(rows);
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'manifest.csv';
    a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <section className="card">
      <div className="section-header">
        <div>
          <h2>Label files for Study</h2>
          <p className="muted">
            {gapKeys.length === 0
              ? `${labelledCount} file(s) labelled and ready for Study.`
              : 'Assign element, sample, and temperature (blank rows are skipped).'}
          </p>
        </div>
        <button type="button" className="btn-secondary" onClick={() => setOpen((v) => !v)}>
          {open ? 'Hide editor' : 'Edit labels'}
        </button>
      </div>

      {open && (
        <>
          <div className="field-row">
            <div className="field">
              <label htmlFor="draft-pattern">Fill from file names (pattern)</label>
              <input
                id="draft-pattern"
                type="text"
                value={pattern}
                onChange={(e) => setPattern(e.target.value)}
                placeholder="{element}/{sample}/*{temperature}*"
              />
            </div>
            <div className="field field-compact">
              <label htmlFor="draft-temps">Temperatures (optional)</label>
              <input
                id="draft-temps"
                type="text"
                value={tempsText}
                onChange={(e) => setTempsText(e.target.value)}
                placeholder="300, 350, 400"
              />
            </div>
            <div className="field-action">
              <button
                type="button"
                className="btn-primary"
                onClick={() => void handleFill()}
                disabled={filling || !pattern.trim()}
              >
                {filling ? 'Filling...' : 'Fill'}
              </button>
            </div>
          </div>

          {error && (
            <div className="alert alert-error" role="alert">
              {error}
            </div>
          )}

          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>file</th>
                  <th>element</th>
                  <th>sample</th>
                  <th>temperature</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row, idx) => (
                  <tr key={row.file}>
                    <td className="index-col">{row.file}</td>
                    <td>
                      <input
                        className="cell-input"
                        type="text"
                        value={row.element ?? ''}
                        onChange={(e) => updateCell(idx, 'element', e.target.value)}
                        placeholder="Ce"
                      />
                    </td>
                    <td>
                      <input
                        className="cell-input"
                        type="text"
                        value={row.sample ?? ''}
                        onChange={(e) => updateCell(idx, 'sample', e.target.value)}
                        placeholder="1 wt%"
                      />
                    </td>
                    <td>
                      <input
                        className="cell-input cell-input-num"
                        type="number"
                        value={row.temperature ?? ''}
                        onChange={(e) => updateCell(idx, 'temperature', e.target.value)}
                        placeholder="300"
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="form-actions">
            <span className="muted">
              {gapKeys.length === 0
                ? `Ready: ${labelledCount} file(s) labelled.`
                : `Not ready: ${gapKeys
                    .map((col) =>
                      gaps[col].length > 0
                        ? `${col} missing for ${gaps[col].length} file(s)`
                        : `${col} is empty`,
                    )
                    .join('; ')}`}
            </span>
            <button type="button" className="btn-secondary" onClick={handleDownloadCsv}>
              Download manifest.csv
            </button>
          </div>
        </>
      )}
    </section>
  );
}
