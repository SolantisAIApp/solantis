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
    <div
      data-slot='stat-card'
      className={cn('min-w-0 rounded-lg px-4 py-3.5', className)}
    >
      <div className='text-[13px] text-muted-foreground sm:text-sm'>
        {label}
      </div>
      <div className='my-0.5 text-[22px] font-bold sm:text-2xl'>{value}</div>
      {sub && (
        <div className='text-xs text-muted-foreground sm:text-[13px]'>
          {sub}
        </div>
      )}
    </div>
  );
}

export { StatCard };
export type { StatCardProps };
