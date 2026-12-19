import { cn } from '@/lib/utils';

interface StatCardProps {
  /** Title above the value, e.g. "Fill rate" */
  label: string;
  /** Primary stat value, e.g. "96.9%" */
  value: string;
  /** Optional line under the value, e.g. "of missing values" */
  sub?: string;
  className?: string;
}

// one number of a card's stat row: its label, value and the line under it
function StatCard({ label, value, sub, className }: StatCardProps) {
  return (
    <div data-slot='stat-card' className={cn('min-w-0', className)}>
      <div className='text-[13px] text-muted-foreground'>{label}</div>
      <div className='my-0.5 text-[22px] font-bold'>{value}</div>
      {sub && <div className='text-xs text-muted-foreground'>{sub}</div>}
    </div>
  );
}

export { StatCard };
export type { StatCardProps };
