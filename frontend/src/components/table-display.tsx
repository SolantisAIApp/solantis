'use client';

import { useCallback, useMemo, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui/popover';
import { ScrollFade } from '@/components/ui/scroll-fade';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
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
  // the control at the start of the toolbar, left of the row filter
  toolbarStart?: React.ReactNode;
}

const TableDisplay = ({
  preview,
  cellMeta,
  threshold,
  toolbarStart,
}: TableDisplayProps) => {
  const [page, setPage] = useState(0);
  const [filter, setFilter] = useState<'all' | 'filled'>('all');

  const { columns, rows } = preview.data;

  // Sort rows by number of active filled cells (most changes first)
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

  // Apply row filter — "Filled rows" only shows rows with active cells
  const filteredRows = useMemo(() => {
    if (filter === 'all') return sortedRows;
    return sortedRows.filter(({ originalIndex }) =>
      hasActiveCell(originalIndex)
    );
  }, [sortedRows, filter, hasActiveCell]);

  const hasFilledRows = sortedRows.some(({ originalIndex }) =>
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
    setFilter(value as 'all' | 'filled');
    setPage(0);
  };

  return (
    <div>
      {/* the toolbar: the caller's control, then the row filter */}
      <div className='flex flex-wrap items-center gap-3 border-t border-border pt-4 sm:gap-6'>
        {toolbarStart}
        <ToggleBar
          options={[
            { label: 'All rows', value: 'all' },
            {
              label: 'Filled rows',
              value: 'filled',
              disabled: !hasFilledRows,
            },
          ]}
          value={filter}
          onChange={handleFilterChange}
        />
      </div>

      {/* the table scrolls sideways inside itself, the page scrolls up and
          down */}
      <ScrollFade
        aria-label='Preview of your filled dataset'
        className='mt-3.5 overflow-y-hidden rounded-lg border border-border'
      >
        <Table>
          <TableHeader>
            <TableRow>
              {columns.map((col) => (
                <TableHead key={col}>{col}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {pageRows.map(({ row, originalIndex }, rowIdx) => {
              const rowMeta = cellMeta[String(originalIndex)];

              return (
                <TableRow
                  key={rowIdx}
                  className={rowIdx % 2 !== 0 ? 'bg-muted/30' : undefined}
                >
                  {row.map((cell, colIdx) => {
                    const colName = columns[colIdx];
                    const meta = rowMeta?.[colName];
                    const isFilled = !!meta;
                    const isAboveThreshold =
                      isFilled && meta.confidence_score >= threshold;
                    const isNull = cell === null || cell === undefined;
                    // a fill below the threshold shows as the empty cell
                    // it stays in the download
                    const cellText =
                      (isFilled && !isAboveThreshold) || isNull
                        ? 'null'
                        : String(cell);

                    return (
                      <TableCell
                        key={colIdx}
                        className={
                          isAboveThreshold
                            ? 'border-l-2 border-l-primary/25 bg-primary/10 p-0'
                            : isFilled
                              ? 'border-l-2 border-l-transparent text-muted-foreground'
                              : `border-l-2 border-l-transparent ${isNull ? 'text-muted-foreground/50 italic' : ''}`
                        }
                      >
                        {isAboveThreshold && meta ? (
                          // a click on a kept fill shows where it came from
                          <Popover>
                            <PopoverTrigger asChild>
                              <button
                                type='button'
                                className='flex w-full items-center px-3.5 py-2 text-left whitespace-nowrap text-foreground outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50'
                              >
                                {cellText}
                                <Badge
                                  variant='outline'
                                  className={`ml-3 rounded px-1 py-0 font-mono text-[10px] font-bold sm:text-[13px] ${confidenceBadgeClass(meta.confidence_score)}`}
                                >
                                  {Math.round(meta.confidence_score * 100)}%
                                </Badge>
                              </button>
                            </PopoverTrigger>
                            <PopoverContent>
                              <div className='text-[11px] font-semibold text-muted-foreground sm:text-[13px]'>
                                Source
                              </div>
                              <div className='mt-1 text-xs sm:text-sm'>
                                {meta.provenance}
                              </div>
                            </PopoverContent>
                          </Popover>
                        ) : (
                          cellText
                        )}
                      </TableCell>
                    );
                  })}
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </ScrollFade>

      <div className='mt-3 flex items-center justify-between gap-3 text-[12.5px] text-muted-foreground sm:text-sm'>
        <span>
          {filteredRows.length} {filter === 'filled' ? 'filled' : 'preview'}{' '}
          rows · page {page + 1} of {totalPages}
        </span>
        <div className='flex gap-1.5'>
          <Button
            variant='outline'
            size='sm'
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={page === 0}
          >
            Previous
          </Button>
          <Button
            variant='outline'
            size='sm'
            onClick={() => setPage((p) => Math.min(totalPages - 1, p + 1))}
            disabled={page >= totalPages - 1}
          >
            Next
          </Button>
        </div>
      </div>
    </div>
  );
};

export default TableDisplay;
