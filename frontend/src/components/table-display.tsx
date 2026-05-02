'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Ban } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { ToggleBar } from '@/components/ui/toggle-bar';
import type { CellMeta, Preview } from '@/lib/types/task-result';

const ROWS_PER_PAGE = 50;

/** Returns Tailwind classes for confidence badge styling */
function confidenceBadgeClass(score: number): string {
  const pct = score * 100;
  if (pct >= 75) return 'border-success/30 bg-success/10 text-success';
  if (pct >= 50) return 'border-warning/30 bg-warning/10 text-warning';
  return 'border-destructive/30 bg-destructive/10 text-destructive';
}

interface TableDisplayProps {
  preview: Preview;
  cellMeta: Record<string, Record<string, CellMeta>>;
  threshold: number;
  /** Controls the row count label. Default 'sample_review'. */
  mode?: 'sample_review' | 'full_review';
}

const TableDisplay = ({
  preview,
  cellMeta,
  threshold,
  mode = 'sample_review',
}: TableDisplayProps) => {
  const [page, setPage] = useState(0);
  const [filter, setFilter] = useState<'all' | 'imputed'>('all');
  const [activeCell, setActiveCell] = useState<{
    row: number;
    col: number;
  } | null>(null);
  const popoverRef = useRef<HTMLDivElement>(null);

  const { columns, rows } = preview.data;

  // Sort rows by number of active imputed cells (most changes first)
  const sortedRows = useMemo(() => {
    const indexed = rows.map((row, i) => ({
      row,
      originalIndex: i,
    }));
    indexed.sort((a, b) => {
      const activeCount = (idx: number) =>
        Object.values(cellMeta[String(idx)] ?? {}).filter(
          (m) => m.confidence_score >= threshold
        ).length;
      return activeCount(b.originalIndex) - activeCount(a.originalIndex);
    });
    return indexed;
  }, [rows, cellMeta, threshold]);

  // Recalculate this function only when cell metadata or confidence
  // threshold changes for a given row index
  const hasActiveCell = useCallback(
    (idx: number) =>
      Object.values(cellMeta[String(idx)] ?? {}).some(
        (m) => m.confidence_score >= threshold
      ),
    [cellMeta, threshold]
  );

  // Apply row filter — "Imputed rows" only shows rows with active cells
  const filteredRows = useMemo(() => {
    if (filter === 'all') return sortedRows;
    return sortedRows.filter(({ originalIndex }) =>
      hasActiveCell(originalIndex)
    );
  }, [sortedRows, filter, hasActiveCell]);

  const hasImputedRows = sortedRows.some(({ originalIndex }) =>
    hasActiveCell(originalIndex)
  );

  const totalPages = Math.max(
    1,
    Math.ceil(filteredRows.length / ROWS_PER_PAGE)
  );
  const pageRows = filteredRows.slice(
    page * ROWS_PER_PAGE,
    (page + 1) * ROWS_PER_PAGE
  );

  // Reset page when filter changes
  const handleFilterChange = (value: string) => {
    setFilter(value as 'all' | 'imputed');
    setPage(0);
  };

  // Dismiss popover on outside click
  useEffect(() => {
    if (!activeCell) return;
    const handler = (e: MouseEvent) => {
      if (
        popoverRef.current &&
        !popoverRef.current.contains(e.target as Node)
      ) {
        setActiveCell(null);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [activeCell]);

  return (
    <div>
      {/* Legend + row filter toggle */}
      <div className='mb-2 flex items-center justify-between'>
        <div className='flex items-center gap-4 text-xs text-muted-foreground'>
          <div className='flex items-center gap-1.5'>
            <div className='h-3 w-4 rounded border border-primary/25 bg-primary/10' />
            <span>Imputed</span>
          </div>
          <div className='flex items-center gap-1.5'>
            <Badge
              variant='outline'
              className='rounded border-success/30 bg-success/10 px-1.5 py-0 font-mono text-[10px] font-bold text-success'
            >
              88%
            </Badge>
            <span>Confidence</span>
          </div>
          <span className='text-[10px] leading-snug'>
            Click highlighted cells for source info
          </span>
        </div>

        <ToggleBar
          options={[
            { label: 'All rows', value: 'all' },
            {
              label: 'Imputed rows',
              value: 'imputed',
              disabled: !hasImputedRows,
            },
          ]}
          value={filter}
          onChange={handleFilterChange}
        />
      </div>

      {/* Table */}
      <div className='h-[31vh] min-h-[200px] overflow-x-auto overflow-y-auto rounded-lg border border-border'>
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
            {pageRows.map(({ row, originalIndex }, rowIdx) => {
              const rowMeta = cellMeta[String(originalIndex)];

              return (
                <tr
                  key={rowIdx}
                  className={rowIdx % 2 !== 0 ? 'bg-muted/30' : undefined}
                >
                  {row.map((cell, colIdx) => {
                    const colName = columns[colIdx];
                    const meta = rowMeta?.[colName];
                    const isImputed = !!meta;
                    const isAboveThreshold =
                      isImputed && meta.confidence_score >= threshold;
                    const isPopoverOpen =
                      activeCell?.row === rowIdx && activeCell?.col === colIdx;
                    const isNull = cell === null || cell === undefined;

                    return (
                      <td
                        key={colIdx}
                        className={`relative border-b border-border px-3.5 py-2 font-mono text-xs whitespace-nowrap ${
                          isAboveThreshold
                            ? 'cursor-pointer border-l-2 border-l-primary/25 bg-primary/10 text-primary'
                            : isImputed && !isAboveThreshold
                              ? 'border-l-2 border-l-transparent text-muted-foreground'
                              : 'border-l-2 border-l-transparent'
                        } ${isNull && !isImputed ? 'italic text-muted-foreground/50' : ''}`}
                        onClick={
                          isAboveThreshold
                            ? () =>
                                setActiveCell(
                                  isPopoverOpen
                                    ? null
                                    : {
                                        row: rowIdx,
                                        col: colIdx,
                                      }
                                )
                            : undefined
                        }
                      >
                        {isAboveThreshold
                          ? isNull
                            ? 'null'
                            : String(cell)
                          : isImputed
                            ? 'null'
                            : isNull
                              ? 'null'
                              : String(cell)}
                        {isAboveThreshold && meta && (
                          <Badge
                            variant='outline'
                            className={`ml-3 rounded px-1 py-0 font-mono text-[10px] font-bold ${confidenceBadgeClass(meta.confidence_score)}`}
                          >
                            {Math.round(meta.confidence_score * 100)}%
                          </Badge>
                        )}

                        {/* Source popover */}
                        {isPopoverOpen && isAboveThreshold && meta && (
                          <div
                            ref={popoverRef}
                            className='absolute top-[calc(100%+4px)] left-0 z-50 rounded-lg border border-border bg-card p-2.5 shadow-md'
                            style={{
                              minWidth: 180,
                            }}
                          >
                            <div className='text-[10px] font-bold uppercase tracking-wider text-muted-foreground'>
                              Source
                            </div>
                            <div className='mt-1 text-xs text-foreground'>
                              {meta.provenance}
                            </div>
                          </div>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Pagination */}
      <div className='mt-2.5 flex items-center justify-between px-1'>
        <span className='font-mono text-xs text-muted-foreground'>
          {filteredRows.length}{' '}
          {filter === 'imputed'
            ? 'imputed'
            : mode === 'full_review'
              ? ''
              : 'sample'}{' '}
          rows &middot; page {page + 1} of {totalPages}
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
            {page >= totalPages - 1 && (
              <Ban className='h-3 w-3 text-muted-foreground/50' />
            )}
          </Button>
        </div>
      </div>
    </div>
  );
};

export default TableDisplay;
