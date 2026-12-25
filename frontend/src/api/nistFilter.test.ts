import { describe, expect, it } from 'vitest';
import {
  filterNistLines,
  findMissingManifestLabels,
  manifestRowsToCsv,
  toRecipeLinesMap,
} from './nistFilter';
import type { NISTLineRecord } from './client';

const CE_SAMPLE: NISTLineRecord[] = [
  { species: 'Ce II', wavelength_nm: 418.6596, intensity: 1000 },
  { species: 'Ce II', wavelength_nm: 399.9237, intensity: 800 },
  { species: 'Ce I', wavelength_nm: 569.923, intensity: 600 },
  { species: 'Ce II', wavelength_nm: 395.2545, intensity: 500 },
];

describe('nistFilter', () => {
  it('keeps recipeLines independent of displayBounds zoom', () => {
    const { recipeLines, displayLines } = filterNistLines(
      { Ce: CE_SAMPLE },
      ['Ce'],
      ['I', 'II'],
      3,
      [200, 900],
      [390, 410], // narrow zoom
    );

    // Recipe has top 3 across the FULL range (418.66, 399.92, 569.92)
    expect(recipeLines['Ce'].map((l) => l.wavelength_nm)).toEqual([418.6596, 399.9237, 569.923]);
    // Display only draws the 1 line inside [390, 410]
    expect(displayLines['Ce'].map((l) => l.wavelength_nm)).toEqual([399.9237]);
    expect(toRecipeLinesMap(recipeLines)).toEqual({ Ce: [418.6596, 399.9237, 569.923] });
  });

  it('filters by ion stage in the browser', () => {
    const { recipeLines } = filterNistLines(
      { Ce: CE_SAMPLE },
      ['Ce'],
      ['I'],
      10,
      [200, 900],
      [200, 900],
    );
    expect(recipeLines['Ce']).toHaveLength(1);
    expect(recipeLines['Ce'][0].species).toBe('Ce I');
  });

  it('reports missing manifest labels and ignores completely blank rows', () => {
    expect(
      findMissingManifestLabels([
        { file: 'a.tdms', element: null, sample: null, temperature: null },
      ]),
    ).toEqual({ element: [], sample: [], temperature: [] });

    expect(
      findMissingManifestLabels([
        { file: 'a.tdms', element: 'Ce', sample: 's1', temperature: 300 },
        { file: 'extra.tdms', element: null, sample: null, temperature: null },
      ]),
    ).toEqual({});

    expect(
      findMissingManifestLabels([
        { file: 'a.tdms', element: 'Ce', sample: '', temperature: null },
      ]),
    ).toEqual({ sample: ['a.tdms'], temperature: ['a.tdms'] });
  });

  it('serializes manifest rows to CSV cleanly', () => {
    const csv = manifestRowsToCsv([
      { file: 'Ce/1_wt%/Ce1_300C.tdms', element: 'Ce', sample: 'Ce 1, wt%', temperature: 300 },
    ]);
    expect(csv).toBe(
      'file,element,sample,temperature\nCe/1_wt%/Ce1_300C.tdms,Ce,"Ce 1, wt%",300\n',
    );
  });
});
