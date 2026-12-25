/**
 * NIST Tables & Periodic Table browser (Chunk 3.3):
 *   - Interactive 18-column Periodic Table enriched with live SQLite `atomic_data`
 *   - Hover any element for instant atomic weight / ground state / ionization energy readout
 *   - Click any element to inspect its spectroscopic properties & filterable Strong Lines table
 */

import { useEffect, useMemo, useState } from 'react';
import { ApiError } from '../api/http';
import {
  getNistAtomicData,
  getNistLines,
  listNistElements,
  type NISTAtomicRecord,
  type NISTLineRecord,
} from '../api/nist';
import { PeriodicTable } from '../components/PeriodicTable';
import { PERIODIC_ELEMENTS } from '../data/periodicTable';

interface NistTablesPageProps {
  onNavigateToSettings: () => void;
}

export function NistTablesPage({ onNavigateToSettings }: NistTablesPageProps) {
  const [elements, setElements] = useState<string[]>([]);
  const [atomicRecords, setAtomicRecords] = useState<NISTAtomicRecord[]>([]);
  const [selectedElement, setSelectedElement] = useState<string | null>(null);
  const [lines, setLines] = useState<NISTLineRecord[]>([]);
  const [loadingLines, setLoadingLines] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Client-side line table filters
  const [stages, setStages] = useState<string[]>(['I', 'II']);
  const [wlMin, setWlMin] = useState<string>('186');
  const [wlMax, setWlMax] = useState<string>('1050');
  const [minIntensity, setMinIntensity] = useState<string>('');
  const [sortBy, setSortBy] = useState<'intensity' | 'wavelength'>('intensity');

  useEffect(() => {
    let cancelled = false;
    void listNistElements()
      .then((res) => {
        if (cancelled) return;
        setElements(res.elements);
        setSelectedElement((prev) => prev ?? res.elements[0] ?? null);
        setError(null);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError || err instanceof Error ? err.message : String(err));
        }
      });

    void getNistAtomicData()
      .then((res) => {
        if (!cancelled) setAtomicRecords(res.records);
      })
      .catch((err) => {
        // Non-fatal if getNistAtomicData TODO isn't implemented yet or DB is missing
        console.warn('Could not load atomic_data:', err);
      });

    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!selectedElement) {
      setLines([]);
      return;
    }
    let cancelled = false;
    setLoadingLines(true);
    void getNistLines(selectedElement)
      .then((res) => {
        if (!cancelled) setLines(res.lines);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      })
      .finally(() => {
        if (!cancelled) setLoadingLines(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedElement]);

  const availableSet = useMemo(() => new Set(elements), [elements]);

  const atomicByElement = useMemo(() => {
    const grouped: Record<string, NISTAtomicRecord[]> = {};
    for (const rec of atomicRecords) {
      if (!grouped[rec.element]) grouped[rec.element] = [];
      grouped[rec.element].push(rec);
    }
    return grouped;
  }, [atomicRecords]);

  const filteredLines = useMemo(() => {
    const stageSet = new Set(stages);
    const lo = wlMin.trim() === '' ? -Infinity : Number(wlMin);
    const hi = wlMax.trim() === '' ? Infinity : Number(wlMax);
    const minInt = minIntensity.trim() === '' ? -Infinity : Number(minIntensity);

    const out = lines.filter((line) => {
      const stage = line.species.split(' ').at(-1) ?? '';
      if (!stageSet.has(stage)) return false;
      if (Number.isFinite(lo) && line.wavelength_nm < lo) return false;
      if (Number.isFinite(hi) && line.wavelength_nm > hi) return false;
      if (Number.isFinite(minInt) && (line.intensity ?? -Infinity) < minInt) return false;
      return true;
    });

    return [...out].sort((a, b) =>
      sortBy === 'wavelength'
        ? a.wavelength_nm - b.wavelength_nm
        : (b.intensity ?? -1) - (a.intensity ?? -1),
    );
  }, [lines, stages, wlMin, wlMax, minIntensity, sortBy]);

  const selectedMeta = PERIODIC_ELEMENTS.find((e) => e.symbol === selectedElement);
  const selectedAtomic = selectedElement ? (atomicByElement[selectedElement] ?? []) : [];

  function toggleStage(stage: string) {
    setStages((prev) =>
      prev.includes(stage) ? prev.filter((s) => s !== stage) : [...prev, stage],
    );
  }

  return (
    <div className="page">
      <header className="page-header">
        <h1>Periodic Table & NIST Reference</h1>
        <p className="muted">
          Hover any element for atomic weight and ionization energies; click to browse its local
          NIST Handbook lines ({elements.length} element(s) in DB).
        </p>
      </header>

      {error && (
        <div className="alert alert-warn">
          {error}{' '}
          <button type="button" className="btn-secondary" onClick={onNavigateToSettings}>
            Open Settings to build NIST DB
          </button>
        </div>
      )}

      <section className="card">
        <PeriodicTable
          availableElements={availableSet}
          atomicByElement={atomicByElement}
          selectedSymbol={selectedElement}
          onSelect={setSelectedElement}
        />
      </section>

      {selectedElement && (
        <section className="card">
          <div className="section-header">
            <div>
              <h2>
                {selectedMeta ? `${selectedMeta.name} (${selectedElement})` : selectedElement}
              </h2>
              <p className="muted">
                NIST Handbook Table 1 atomic data & Table 2 strong lines (air wavelengths in nm).
                ICP-MS isotope masses will plug into this same view in Phase 6.
              </p>
            </div>
          </div>

          {selectedAtomic.length > 0 && (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Species</th>
                    <th>Z</th>
                    <th>Atomic weight (u)</th>
                    <th>Ground configuration</th>
                    <th>Term</th>
                    <th>J</th>
                    <th>g</th>
                    <th>IE (eV)</th>
                    <th>IE (cm⁻¹)</th>
                  </tr>
                </thead>
                <tbody>
                  {selectedAtomic.map((rec) => (
                    <tr key={rec.species}>
                      <td className="index-col">{rec.species}</td>
                      <td>{rec.atomic_number ?? '—'}</td>
                      <td>{rec.atomic_weight ?? '—'}</td>
                      <td className="index-col">{rec.ground_config ?? '—'}</td>
                      <td>{rec.ground_term ?? '—'}</td>
                      <td>{rec.ground_j ?? '—'}</td>
                      <td>{rec.ground_g ?? '—'}</td>
                      <td>{rec.ionization_energy_eV?.toFixed(4) ?? '—'}</td>
                      <td>{rec.ionization_energy_cm1?.toFixed(1) ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* Client-side line filters */}
          <div className="controls-row">
            <div className="control-group">
              <span className="control-label">Ion stages</span>
              <div className="segmented">
                {['I', 'II'].map((st) => (
                  <button
                    key={st}
                    type="button"
                    className={`seg-btn ${stages.includes(st) ? 'seg-btn-active' : ''}`}
                    onClick={() => toggleStage(st)}
                  >
                    {st}
                  </button>
                ))}
              </div>
            </div>

            <div className="field field-compact">
              <label htmlFor="nist-wl-min">λ min (nm)</label>
              <input
                id="nist-wl-min"
                type="number"
                value={wlMin}
                onChange={(e) => setWlMin(e.target.value)}
              />
            </div>

            <div className="field field-compact">
              <label htmlFor="nist-wl-max">λ max (nm)</label>
              <input
                id="nist-wl-max"
                type="number"
                value={wlMax}
                onChange={(e) => setWlMax(e.target.value)}
              />
            </div>

            <div className="field field-compact">
              <label htmlFor="nist-min-int">Min intensity</label>
              <input
                id="nist-min-int"
                type="number"
                value={minIntensity}
                onChange={(e) => setMinIntensity(e.target.value)}
                placeholder="any"
              />
            </div>

            <div className="control-group">
              <span className="control-label">Sort</span>
              <div className="segmented">
                <button
                  type="button"
                  className={`seg-btn ${sortBy === 'intensity' ? 'seg-btn-active' : ''}`}
                  onClick={() => setSortBy('intensity')}
                >
                  Intensity
                </button>
                <button
                  type="button"
                  className={`seg-btn ${sortBy === 'wavelength' ? 'seg-btn-active' : ''}`}
                  onClick={() => setSortBy('wavelength')}
                >
                  Wavelength
                </button>
              </div>
            </div>
          </div>

          <p className="muted">
            {loadingLines
              ? 'Loading lines...'
              : `Showing ${Math.min(filteredLines.length, 250)} of ${filteredLines.length} matching line(s).`}
          </p>

          <div className="table-wrap table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Species</th>
                  <th>Wavelength (air, nm)</th>
                  <th>Relative intensity</th>
                </tr>
              </thead>
              <tbody>
                {filteredLines.slice(0, 250).map((line, i) => (
                  <tr key={`${line.species}-${line.wavelength_nm}-${i}`}>
                    <td className="index-col">{line.species}</td>
                    <td>{line.wavelength_nm.toFixed(4)}</td>
                    <td>{line.intensity ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
