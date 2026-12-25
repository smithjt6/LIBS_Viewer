/**
 * Interactive 18-column Periodic Table:
 *   - Hover any element -> live readout of atomic weight, ground state, and ionization energies
 *   - Click any element present in the local NIST DB -> loads its full spectroscopic data & lines
 */

import { useState } from 'react';
import type { NISTAtomicRecord } from '../api/nist';
import { PERIODIC_ELEMENTS, type PeriodicElement } from '../data/periodicTable';

interface PeriodicTableProps {
  availableElements: Set<string>;
  atomicByElement: Record<string, NISTAtomicRecord[]>;
  selectedSymbol: string | null;
  onSelect: (symbol: string) => void;
}

export function PeriodicTable({
  availableElements,
  atomicByElement,
  selectedSymbol,
  onSelect,
}: PeriodicTableProps) {
  const [hovered, setHovered] = useState<PeriodicElement | null>(null);

  const previewEl =
    hovered ?? PERIODIC_ELEMENTS.find((e) => e.symbol === selectedSymbol) ?? null;
  const previewRecords = previewEl ? (atomicByElement[previewEl.symbol] ?? []) : [];
  const stageI = previewRecords.find((r) => r.ion_stage === 'I') ?? previewRecords[0];
  const stageII = previewRecords.find((r) => r.ion_stage === 'II');

  return (
    <div className="ptable-wrap">
      {/* Live hover / selection readout banner */}
      <div className="ptable-preview">
        {previewEl ? (
          <>
            <div className={`ptable-badge cat-${previewEl.category}`}>
              <span className="ptable-badge-z">{previewEl.z}</span>
              <span className="ptable-badge-sym">{previewEl.symbol}</span>
            </div>
            <div className="ptable-preview-info">
              <div className="ptable-preview-title">
                <strong>
                  {previewEl.name} ({previewEl.symbol})
                </strong>
                <span className="muted"> · Z = {previewEl.z}</span>
                {stageI?.atomic_weight != null && (
                  <span className="muted"> · Atomic weight {stageI.atomic_weight} u</span>
                )}
                {!availableElements.has(previewEl.symbol) && (
                  <span className="status-badge status-offline">Not in local NIST DB</span>
                )}
              </div>
              <div className="ptable-preview-stats">
                {stageI ? (
                  <>
                    <span>
                      <strong>I ground:</strong> {stageI.ground_config ?? '—'}{' '}
                      {stageI.ground_term ?? ''}
                      {stageI.ground_j ? ` (J=${stageI.ground_j})` : ''}
                    </span>
                    <span>
                      <strong>IE I:</strong>{' '}
                      {stageI.ionization_energy_eV != null
                        ? `${stageI.ionization_energy_eV.toFixed(3)} eV`
                        : '—'}
                    </span>
                    {stageII && (
                      <span>
                        <strong>IE II:</strong>{' '}
                        {stageII.ionization_energy_eV != null
                          ? `${stageII.ionization_energy_eV.toFixed(3)} eV`
                          : '—'}
                      </span>
                    )}
                  </>
                ) : (
                  <span className="muted">
                    {availableElements.has(previewEl.symbol)
                      ? 'Click to inspect strong lines.'
                      : 'Build this element on the Settings page to load spectroscopic data.'}
                  </span>
                )}
              </div>
            </div>
          </>
        ) : (
          <p className="muted">Hover any element to preview atomic stats; click to inspect lines.</p>
        )}
      </div>

      {/* 18-column CSS grid */}
      <div className="ptable-grid" role="grid" aria-label="Periodic table of elements">
        <div className="ptable-series-marker" style={{ gridRow: 6, gridColumn: 3 }}>
          57–71
        </div>
        <div className="ptable-series-marker" style={{ gridRow: 7, gridColumn: 3 }}>
          89–103
        </div>

        {PERIODIC_ELEMENTS.map((el) => {
          const inDb = availableElements.has(el.symbol);
          const isSelected = selectedSymbol === el.symbol;
          const weight = atomicByElement[el.symbol]?.[0]?.atomic_weight;
          return (
            <button
              key={el.symbol}
              type="button"
              className={`ptable-cell cat-${el.category} ${inDb ? 'ptable-in-db' : 'ptable-missing'} ${
                isSelected ? 'ptable-selected' : ''
              }`}
              style={{ gridRow: el.row, gridColumn: el.col }}
              onMouseEnter={() => setHovered(el)}
              onMouseLeave={() => setHovered(null)}
              onFocus={() => setHovered(el)}
              onClick={() => inDb && onSelect(el.symbol)}
              disabled={!inDb}
              title={
                inDb
                  ? `${el.name} (${el.symbol}, Z=${el.z}) — click for lines`
                  : `${el.name} (${el.symbol}, Z=${el.z}) — not in local NIST DB`
              }
            >
              <span className="ptable-z">{el.z}</span>
              <span className="ptable-sym">{el.symbol}</span>
              <span className="ptable-mass">{weight != null ? weight.toFixed(1) : ''}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
