'use client';

import { useMemo } from 'react';
import { ExpandableSection } from '@/components/ui/expandable-section';
import type {
  SourceStats as SourceStatsType,
  CellMeta,
} from '@/lib/types/task-result';

/** Chart palette classes for bar segments and legend dots */
const CHART_COLORS = [
  'bg-chart-1',
  'bg-chart-2',
  'bg-chart-3',
  'bg-chart-4',
  'bg-chart-5',
];

interface SourceStatsProps {
  sourceStats: SourceStatsType[];
  cellMeta: Record<string, Record<string, CellMeta>>;
}

interface SourceContribution {
  name: string;
  cellCount: number;
  percentage: number;
  colorClass: string;
}

const SourceStats = (props: SourceStatsProps) => {
  const { cellMeta } = props;
  // Count cells contributed by each source from cell_meta provenance
  const contributions = useMemo(() => {
    const counts: Record<string, number> = {};
    let totalFilled = 0;

    for (const row of Object.values(cellMeta)) {
      for (const meta of Object.values(row)) {
        const source = meta.provenance;
        counts[source] = (counts[source] ?? 0) + 1;
        totalFilled++;
      }
    }

    if (totalFilled === 0) return [];

    // Build contributions sorted by cell count descending
    const sorted: SourceContribution[] = Object.entries(counts)
      .sort(([, a], [, b]) => b - a)
      .map(([name, cellCount], index) => ({
        name,
        cellCount,
        percentage: Math.round((cellCount / totalFilled) * 100),
        colorClass: CHART_COLORS[index % CHART_COLORS.length],
      }));

    return sorted;
  }, [cellMeta]);

  if (contributions.length === 0) return null;

  return (
    <ExpandableSection
      title='Fill sources'
      count={`${contributions.length} ${contributions.length === 1 ? 'source' : 'sources'}`}
    >
      {/* Segmented progress bar */}
      <div className='flex h-3 w-full overflow-hidden rounded-full'>
        {contributions.map((source) => (
          <div
            key={source.name}
            className={`${source.colorClass} transition-all duration-300`}
            style={{ width: `${source.percentage}%` }}
          />
        ))}
      </div>

      {/* Legend */}
      <div className='mt-3 flex flex-col gap-2'>
        {contributions.map((source) => (
          <div key={source.name} className='flex items-center justify-between'>
            <div className='flex items-center gap-2'>
              <div
                className={`h-2.5 w-2.5 shrink-0 rounded-full ${source.colorClass}`}
              />
              <span className='text-xs text-foreground sm:text-[13px]'>
                {source.name}
              </span>
            </div>
            <span className='text-xs text-muted-foreground sm:text-[13px]'>
              {source.cellCount} {source.cellCount === 1 ? 'cell' : 'cells'} ·{' '}
              {source.percentage}%
            </span>
          </div>
        ))}
      </div>
    </ExpandableSection>
  );
};

export default SourceStats;
