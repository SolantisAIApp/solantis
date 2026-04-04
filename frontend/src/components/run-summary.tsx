'use client';

import { useMemo } from 'react';
import { StatCard } from '@/components/ui/stat-card';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import type { RunStats, CellMeta } from '@/lib/types/task-result';

interface RunSummaryProps {
  runStats: RunStats;
  cellMeta: Record<string, Record<string, CellMeta>>;
}

const RunSummary = ({ runStats, cellMeta }: RunSummaryProps) => {
  const { imputation_stats, target_stats } = runStats;

  // Compute min/max confidence from all imputed cells
  const confidenceRange = useMemo(() => {
    const allScores = Object.values(cellMeta)
      .flatMap((row) => Object.values(row))
      .map((meta) => meta.confidence_score);

    if (allScores.length === 0) return null;

    const minScore = Math.round(Math.min(...allScores) * 100);
    const maxScore = Math.round(Math.max(...allScores) * 100);

    return {
      min: minScore,
      max: maxScore,
      isSame: minScore === maxScore,
    };
  }, [cellMeta]);

  // Color based on lowest confidence score
  const confidenceAccent = confidenceRange
    ? confidenceRange.min >= 75
      ? 'text-primary'
      : confidenceRange.min >= 50
        ? 'text-warning'
        : 'text-destructive'
    : 'text-muted-foreground';

  // String shown when StatCard uses `value` (range or single %; no cell meta → N/A)
  const confidenceRangeValue = confidenceRange
    ? confidenceRange.isSame
      ? `${confidenceRange.min}%`
      : `${confidenceRange.min}% – ${confidenceRange.max}%`
    : 'N/A';

  // Format remaining cells text
  const remainingText = [
    imputation_stats.missing_cells_before,
    '→',
    imputation_stats.missing_cells_after,
    'remaining',
  ].join(' ');

  // Format dataset sub text
  const datasetSub = [
    `${target_stats.total_columns} cols`,
    '·',
    `${target_stats.missing_pct}% missing`,
  ].join(' ');

  return (
    <div className='grid grid-cols-2 gap-3 sm:grid-cols-4'>
      {/* How many missing cells were filled */}
      <StatCard
        label='Missing → Filled'
        value={String(imputation_stats.imputed_cells_count)}
        sub={remainingText}
        accent='text-primary'
      />

      {/* Percentage of missing cells filled */}
      <StatCard
        label='Fill Rate'
        value={`${imputation_stats.imputed_cells_pct}%`}
        sub='of missing cells'
      />

      {/* Min–Max confidence across imputed cells */}
      <StatCard
        label='Confidence Range'
        value={confidenceRangeValue}
        accent={confidenceAccent}
      >
        {/* Single value: tooltip explains why no range */}
        {confidenceRange?.isSame ? (
          <TooltipProvider>
            <Tooltip>
              <TooltipTrigger asChild>
                <span
                  className={[
                    'cursor-help font-mono text-xl',
                    'font-bold leading-tight',
                    confidenceAccent,
                  ].join(' ')}
                >
                  {confidenceRange.min}%
                </span>
              </TooltipTrigger>
              <TooltipContent>
                All imputed cells share the same confidence score
              </TooltipContent>
            </Tooltip>
          </TooltipProvider>
        ) : undefined}
      </StatCard>

      {/* Target dataset dimensions */}
      <StatCard
        label='Dataset'
        value={`${target_stats.total_rows.toLocaleString()} rows`}
        sub={datasetSub}
      />
    </div>
  );
};

export default RunSummary;
