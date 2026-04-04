'use client';

import { useMemo, useState } from 'react';
import { Button } from '@/components/ui/button';
import type { Preview } from '@/lib/types/task-result';

const ROWS_PER_PAGE = 50;

interface TableDisplayProps {
  preview: Preview;
}

const TableDisplay = ({ preview }: TableDisplayProps) => {
  const [page, setPage] = useState(0);

  const { columns, rows } = preview.data;
  const { cell_meta } = preview.meta;

  // Sort rows by number of imputed cells (most changes first)
  const sortedRows = useMemo(() => {
    const indexed = rows.map((row, i) => ({ row, originalIndex: i }));
    indexed.sort((a, b) => {
      const aCount = Object.keys(
        cell_meta[String(a.originalIndex)] ?? {}
      ).length;
      const bCount = Object.keys(
        cell_meta[String(b.originalIndex)] ?? {}
      ).length;
      return bCount - aCount;
    });
    return indexed;
  }, [rows, cell_meta]);

  const totalPages = Math.max(1, Math.ceil(sortedRows.length / ROWS_PER_PAGE));
  const pageRows = sortedRows.slice(
    page * ROWS_PER_PAGE,
    (page + 1) * ROWS_PER_PAGE
  );

  return (
    <div>
      <div className='max-h-[55vh] min-h-[360px] overflow-x-auto overflow-y-auto rounded-lg border border-border'>
        <table className='w-full border-collapse'>
          <thead>
            <tr>
              {columns.map((col) => (
                <th
                  key={col}
                  className='sticky top-0 z-10 border-b border-border bg-muted px-3.5 py-2.5 text-left text-[10.5px] font-bold uppercase tracking-wider text-muted-foreground whitespace-nowrap'
                >
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {pageRows.map(({ row }, i) => (
              <tr key={i} className={i % 2 !== 0 ? 'bg-muted/30' : undefined}>
                {row.map((cell, j) => (
                  <td
                    key={j}
                    className={`border-b border-border px-3.5 py-2 font-mono text-xs whitespace-nowrap ${
                      cell === null || cell === undefined
                        ? 'italic text-muted-foreground/50'
                        : ''
                    }`}
                  >
                    {cell === null || cell === undefined
                      ? 'null'
                      : String(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className='mt-2.5 flex items-center justify-between px-1'>
        <span className='font-mono text-xs text-muted-foreground'>
          {preview.preview_row_count} sample rows &middot; page {page + 1} of{' '}
          {totalPages}
        </span>
        <div className='flex gap-1.5'>
          <Button
            variant='ghost'
            size='sm'
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={page === 0}
          >
            &larr; Prev
          </Button>
          <Button
            variant='ghost'
            size='sm'
            onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
            disabled={page >= totalPages - 1}
          >
            Next &rarr;
          </Button>
        </div>
      </div>
    </div>
  );
};

export default TableDisplay;
