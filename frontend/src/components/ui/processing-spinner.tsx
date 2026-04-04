import { cn } from '@/lib/utils';

const sizeClasses = {
  sm: 'h-10 w-10',
  md: 'h-15 w-15',
} as const;

const innerInset = {
  sm: 'inset-1.5',
  md: 'inset-2',
} as const;

function ProcessingSpinner({
  size = 'md',
  className,
}: {
  size?: 'sm' | 'md';
  className?: string;
}) {
  return (
    <div className={cn('relative', sizeClasses[size], className)}>
      <div
        className='absolute inset-0 rounded-full border-3 border-border border-t-primary animate-spin'
        style={{ animationDuration: '1s' }}
      />
      <div
        className={cn(
          'absolute rounded-full border-2 border-border border-b-spinner-highlight',
          innerInset[size]
        )}
        style={{ animation: 'spin-reverse 1.5s linear infinite' }}
      />
    </div>
  );
}

export { ProcessingSpinner };
