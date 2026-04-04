import { cn } from '@/lib/utils';

interface StatCardProps {
  /** Uppercase title displayed above the value */
  label: string;
  /** Primary stat value (number, percentage, etc.) */
  value: string;
  /** Optional secondary text below the value */
  sub?: string;
  /** Tailwind text color class for the value, defaults to text-foreground */
  accent?: string;
  /**
   * When set, replaces `value` in the stat line. Use for non-string UI:
   * charts, icons, tooltips, or multi-part formatted output.
   */
  children?: React.ReactNode;
}

function StatCard({
  label,
  value,
  sub,
  accent = 'text-foreground',
  children,
}: StatCardProps) {
  return (
    <div className='min-w-[110px] flex-1 rounded-dlg border border-border bg-card p-4'>
      <div className='mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-muted-foreground'>
        {label}
      </div>
      <div className={cn('font-mono text-xl font-bold leading-tight', accent)}>
        {children ?? value}
      </div>
      {sub && (
        <div className='mt-1 text-[11px] text-muted-foreground/70'>{sub}</div>
      )}
    </div>
  );
}

export { StatCard };
export type { StatCardProps };
