'use client';

/*
  RunSummary — the stat row at the top of the result card: how many
  values were filled, the fill rate, the confidence and the dataset size.
*/

import { useMemo } from 'react';
import { StatCard } from '@/components/ui/stat-card';
import type { CellMeta, RunStats } from '@/lib/types/task-result';
import { formatCount } from '@/lib/utils';

interface RunSummaryProps {
  runStats: RunStats;
  cellMeta: Record<string, Record<string, CellMeta>>;
}

// the four boxes run through the logo colors as one band: each fades from
// one logo color to the next, mixed into the card color
const STAT_BAND = [
  'bg-[linear-gradient(to_right,color-mix(in_srgb,var(--brand-1)_var(--stat-tint),var(--card)),color-mix(in_srgb,var(--brand-2)_var(--stat-tint),var(--card)))]',
  'bg-[linear-gradient(to_right,color-mix(in_srgb,var(--brand-2)_var(--stat-tint),var(--card)),color-mix(in_srgb,var(--brand-3)_var(--stat-tint),var(--card)))]',
  'bg-[linear-gradient(to_right,color-mix(in_srgb,var(--brand-3)_var(--stat-tint),var(--card)),color-mix(in_srgb,var(--brand-4)_var(--stat-tint),var(--card)))]',
  'bg-[linear-gradient(to_right,color-mix(in_srgb,var(--brand-4)_var(--stat-tint),var(--card)),color-mix(in_srgb,var(--brand-1)_var(--stat-tint),var(--card)))]',
];

const RunSummary = ({ runStats, cellMeta }: RunSummaryProps) => {
  const { recovery_stats, target_stats } = runStats;

  // the lowest and highest confidence of the filled values in the preview,
  // in percent, or null when the preview has no filled value
  const confidenceRange = useMemo(() => {
    const allScores = Object.values(cellMeta)
      .flatMap((row) => Object.values(row))
      .map((meta) => meta.confidence_score);
    if (allScores.length === 0) return null;
    const range = {
      min: Math.round(Math.min(...allScores) * 100),
      max: Math.round(Math.max(...allScores) * 100),
    };
    return range;
  }, [cellMeta]);

  const stayEmpty = recovery_stats.missing_cells_after;
  const filledSub = `of ${formatCount(recovery_stats.missing_cells_before)} missing · ${formatCount(stayEmpty)} stay empty`;
  const rangeText =
    confidenceRange && confidenceRange.min !== confidenceRange.max
      ? ` · ${confidenceRange.min}% to ${confidenceRange.max}%`
      : '';
  const confidenceValue = `${Math.round(recovery_stats.average_confidence * 100)}%`;

  return (
    <div className='grid grid-cols-2 gap-3 sm:grid-cols-4'>
      <StatCard
        className={STAT_BAND[0]}
        label='Filled'
        value={formatCount(recovery_stats.recovered_cells_count)}
        sub={filledSub}
      />
      <StatCard
        label='Fill rate'
        value={`${recovery_stats.recovered_cells_pct}%`}
        sub='of missing values'
        className={STAT_BAND[1]}
      />
      <StatCard
        label='Confidence'
        value={confidenceValue}
        sub={`average${rangeText}`}
        className={STAT_BAND[2]}
      />
      <StatCard
        label='Dataset'
        value={`${formatCount(target_stats.total_rows)} rows`}
        sub={`${target_stats.total_columns} columns`}
        className={STAT_BAND[3]}
      />
    </div>
  );
};

export default RunSummary;
