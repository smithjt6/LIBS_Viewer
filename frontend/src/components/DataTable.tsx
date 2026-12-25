/**
 * Reusable React table component for our Python `TableResponse` schema.
 *
 * Worked example of React basics:
 *   - Typed `props` interface (`DataTableProps`)
 *   - Rendering rows & columns with `.map(...)` and unique `key` attributes
 *   - Formatting `null` cells cleanly
 */

import type { TableResponse } from '../api/client';

interface DataTableProps {
  table: TableResponse;
  emptyMessage?: string;
}

function formatCell(value: string | number | boolean | null): string {
  if (value === null) return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : Number(value.toPrecision(5)).toString();
  }
  return value;
}

export function DataTable({ table, emptyMessage = 'No rows to display.' }: DataTableProps) {
  if (table.data.length === 0) {
    return <p className="muted">{emptyMessage}</p>;
  }

  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            {table.index_names.map((name, i) => (
              <th key={`idx-${i}`} className="index-col">
                {name ?? ''}
              </th>
            ))}
            {table.columns.map((col, i) => (
              <th key={`col-${i}`}>{formatCell(col)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.data.map((row, rowIdx) => (
            <tr key={`row-${rowIdx}`}>
              {table.index[rowIdx]?.map((idxVal, i) => (
                <td key={`idx-${rowIdx}-${i}`} className="index-col">
                  {formatCell(idxVal)}
                </td>
              ))}
              {row.map((cell, colIdx) => (
                <td key={`cell-${rowIdx}-${colIdx}`}>{formatCell(cell)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
