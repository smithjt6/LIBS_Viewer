/**
 * Pure client-side helpers for Inspect:
 *   1. Filtering cached NIST lines per element in the browser (zero server round-trips on zoom!)
 *   2. Keeping the Study recipe decoupled from display zoom bounds
 *   3. Validating & exporting edited draft manifests as CSV
 */

import type { ManifestRow, NISTLineRecord } from './client';

export interface FilteredNistResult {
  /** Top N lines across the file's FULL wavelength range — saved to the Study recipe. */
  recipeLines: Record<string, NISTLineRecord[]>;
  /** Subset of `recipeLines` inside the current zoomed display window — drawn on the plot. */
  displayLines: Record<string, NISTLineRecord[]>;
}

/**
 * Filter already-fetched NIST lines in the browser.
 *
 * Notice the zoom-safety invariant: `recipeLines` always picks the top `maxPerElement` lines
 * within `fullRange`, so narrowing `displayBounds` only crops which markers are drawn and never
 * silently alters what Study will measure.
 */
export function filterNistLines(
  linesByElement: Record<string, NISTLineRecord[]>,
  pickedElements: string[],
  ionStages: string[],
  maxPerElement: number,
  fullRange: [number, number],
  displayBounds: [number, number],
): FilteredNistResult {
  const stageSet = new Set(ionStages);
  const recipeLines: Record<string, NISTLineRecord[]> = {};
  const displayLines: Record<string, NISTLineRecord[]> = {};

  for (const el of pickedElements) {
    const raw = linesByElement[el] ?? [];
    const inFull = raw
      .filter((line) => {
        const stage = line.species.split(' ').at(-1) ?? '';
        return (
          stageSet.has(stage) &&
          line.wavelength_nm >= fullRange[0] &&
          line.wavelength_nm <= fullRange[1]
        );
      })
      .slice(0, maxPerElement);

    recipeLines[el] = inFull;
    displayLines[el] = inFull.filter(
      (line) => line.wavelength_nm >= displayBounds[0] && line.wavelength_nm <= displayBounds[1],
    );
  }

  return { recipeLines, displayLines };
}

/** Convert `recipeLines` into `{ element: [wl_nm, ...] }` matching `LIBSRecipe.lines`. */
export function toRecipeLinesMap(
  recipeLines: Record<string, NISTLineRecord[]>,
): Record<string, number[]> | null {
  const out: Record<string, number[]> = {};
  for (const [el, lines] of Object.entries(recipeLines)) {
    if (lines.length > 0) {
      out[el] = lines.map((l) => Number(l.wavelength_nm.toFixed(4)));
    }
  }
  return Object.keys(out).length > 0 ? out : null;
}

/**
 * Mirror `core.manifest.missing_labels` in the browser so the draft manifest editor
 * updates readiness immediately as the user types.
 */
export function findMissingManifestLabels(rows: ManifestRow[]): Record<string, string[]> {
  const labelled = rows.filter(
    (r) =>
      (r.element !== null && r.element !== undefined && r.element.trim() !== '') ||
      (r.sample !== null && r.sample !== undefined && r.sample.trim() !== '') ||
      (r.temperature !== null && r.temperature !== undefined),
  );
  if (labelled.length === 0) {
    return { element: [], sample: [], temperature: [] };
  }
  const gaps: Record<string, string[]> = {};
  const missingEl = labelled
    .filter((r) => !r.element || r.element.trim() === '')
    .map((r) => r.file);
  const missingSample = labelled
    .filter((r) => !r.sample || r.sample.trim() === '')
    .map((r) => r.file);
  const missingTemp = labelled
    .filter((r) => r.temperature === null || r.temperature === undefined || !Number.isFinite(r.temperature))
    .map((r) => r.file);

  if (missingEl.length > 0) gaps['element'] = missingEl;
  if (missingSample.length > 0) gaps['sample'] = missingSample;
  if (missingTemp.length > 0) gaps['temperature'] = missingTemp;
  return gaps;
}

function csvEscape(value: string): string {
  return /[",\r\n]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
}

/** Serialize draft manifest rows to CSV matching `core.manifest.manifest_csv`. */
export function manifestRowsToCsv(rows: ManifestRow[]): string {
  const hasUseCols = rows.some((r) => r.use_columns && r.use_columns.length > 0);
  const header = hasUseCols
    ? ['file', 'element', 'sample', 'temperature', 'use_columns']
    : ['file', 'element', 'sample', 'temperature'];
  const lines = [header.join(',')];
  for (const r of rows) {
    const cells = [
      csvEscape(r.file),
      csvEscape(r.element?.trim() ?? ''),
      csvEscape(r.sample?.trim() ?? ''),
      r.temperature !== null && r.temperature !== undefined ? String(r.temperature) : '',
    ];
    if (hasUseCols) {
      cells.push(csvEscape(r.use_columns ? r.use_columns.join(';') : ''));
    }
    lines.push(cells.join(','));
  }
  return lines.join('\n') + '\n';
}
