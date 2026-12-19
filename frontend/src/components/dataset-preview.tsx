/*
  DatasetPreview — a few rows of the user's dataset with their missing
  cells, filling in as values arrive. Each missing cell shows whether it is
  still empty, being worked on, filled, or stays empty.
*/

import { ScrollFade } from '@/components/ui/scroll-fade';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import type { DatasetPreview as Preview } from '@/lib/types/task-result';

interface DatasetPreviewProps {
  // the rows as filled now
  preview: Preview;
  // the same rows before any value was filled, telling which cells were empty
  firstPreview: Preview;
  // the same rows one update earlier, so only newly filled cells fade in
  previousPreview: Preview | null;
  // the color of each column being worked on now, e.g. { unit_price: '#5fa8f0' }
  workingColumnColors: Record<string, string>;
  // the columns no step fills any more; their empty cells stay empty
  finishedColumns: string[];
}

const COMPACT_ON_PHONE = 'max-sm:px-2';
const EMPTY = 'bg-muted';
// the same look as a filled cell in the result table
const FILLED = 'border-l-2 border-l-primary/25 bg-primary/10 text-brand-accent';
const STAYS_EMPTY =
  'bg-[repeating-linear-gradient(135deg,var(--muted)_0_4px,transparent_4px_8px)]';

function LegendItem({ swatch, label }: { swatch: string; label: string }) {
  return (
    <span className='flex items-center gap-1.5'>
      <i className={`h-3 w-4 rounded border ${swatch}`} />
      {label}
    </span>
  );
}

export function DatasetPreview({
  preview,
  firstPreview,
  previousPreview,
  workingColumnColors,
  finishedColumns,
}: DatasetPreviewProps) {
  return (
    <div>
      <ScrollFade
        aria-label='Dataset preview'
        className='rounded-lg border border-border'
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead className={COMPACT_ON_PHONE}>row</TableHead>
              {preview.columns.map((column) => {
                const color = workingColumnColors[column];
                return (
                  <TableHead
                    key={column}
                    className={`${COMPACT_ON_PHONE} ${color ? 'text-foreground' : ''}`}
                    style={
                      color ? { boxShadow: `inset 0 -2px 0 ${color}` } : {}
                    }
                  >
                    {column}
                  </TableHead>
                );
              })}
            </TableRow>
          </TableHeader>
          <TableBody>
            {preview.rows.map((row, rowIndex) => (
              <TableRow key={row.row_number}>
                <TableCell
                  className={`${COMPACT_ON_PHONE} text-muted-foreground`}
                >
                  {row.row_number}
                </TableCell>
                {preview.columns.map((column, columnIndex) => {
                  const value = row.values[columnIndex];
                  const wasEmpty =
                    firstPreview.rows[rowIndex]?.values[columnIndex] === null;
                  const color = workingColumnColors[column];
                  let state = '';
                  if (wasEmpty && value !== null) {
                    // a value filled by the newest update fades in once
                    const isNew =
                      previousPreview?.rows[rowIndex]?.values[columnIndex] ===
                      null;
                    state = `${FILLED} ${isNew ? 'animate-in fade-in duration-700' : ''}`;
                  } else if (wasEmpty && color) {
                    state = 'animate-pulse';
                  } else if (wasEmpty && finishedColumns.includes(column)) {
                    state = STAYS_EMPTY;
                  } else if (wasEmpty) {
                    state = EMPTY;
                  }
                  return (
                    <TableCell
                      key={column}
                      className={`${COMPACT_ON_PHONE} ${state}`}
                      style={
                        wasEmpty && value === null && color
                          ? {
                              backgroundColor: `color-mix(in srgb, ${color} 40%, transparent)`,
                            }
                          : {}
                      }
                    >
                      {value}
                    </TableCell>
                  );
                })}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </ScrollFade>
      <div className='flex flex-wrap gap-x-4 gap-y-1 pt-2 text-xs text-muted-foreground sm:text-[13px]'>
        <LegendItem swatch={`border-border ${EMPTY}`} label='empty' />
        {/* the same swatch as "Filled" in the result table's legend */}
        <LegendItem
          swatch='border-primary/25 bg-primary/10'
          label='filled by Solantis'
        />
        <LegendItem
          swatch={`border-border ${STAYS_EMPTY}`}
          label='stays empty'
        />
      </div>
    </div>
  );
}
