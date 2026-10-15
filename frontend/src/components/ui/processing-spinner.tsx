import { cn } from '@/lib/utils';

// the arcs in the logo's colors (globals.css), with a transparent tail; the
// inner ring runs the colors the other way around
const OUTER_ARC =
  'conic-gradient(from 0deg, var(--brand-1), var(--brand-2), var(--brand-3), var(--brand-4), transparent 40%, transparent 100%)';
const INNER_ARC =
  'conic-gradient(from 180deg, var(--brand-4), var(--brand-3), var(--brand-2), var(--brand-1), transparent 40%, transparent 100%)';

type SpinnerVariant = 'default' | 'final';
type SpinnerSize = 'sm' | 'md' | 'lg';

const sizeClasses: Record<SpinnerSize, string> = {
  // sm sized for use inside buttons; md/lg for full-page contexts
  sm: 'h-4 w-4',
  md: 'h-15 w-15',
  lg: 'h-20 w-20',
};

const innerInset: Record<SpinnerSize, string> = {
  sm: 'inset-0.5',
  md: 'inset-2',
  lg: 'inset-2.5',
};

interface ProcessingSpinnerProps {
  size?: SpinnerSize;
  variant?: SpinnerVariant;
  className?: string;
}

function ProcessingSpinner({
  size = 'md',
  variant = 'default',
  className,
}: ProcessingSpinnerProps) {
  if (variant === 'final') {
    return (
      <div className={cn('relative', sizeClasses[size], className)}>
        {/* Outer ring — brand gradient arc with transparent gap */}
        <div
          className='absolute inset-0 animate-spin rounded-full'
          style={{
            animationDuration: '1.2s',
            background: OUTER_ARC,
            mask: 'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
            WebkitMask:
              'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
          }}
        />
        {/* Inner ring — brand gradient arc, reverse spin */}
        <div
          className={cn('absolute rounded-full', innerInset[size])}
          style={{
            animation: 'spin-reverse 1.6s linear infinite',
            background: INNER_ARC,
            mask: 'radial-gradient(farthest-side, transparent calc(100% - 2.5px), #000 calc(100% - 2px), #000 calc(100% - 0.5px), transparent 100%)',
            WebkitMask:
              'radial-gradient(farthest-side, transparent calc(100% - 2.5px), #000 calc(100% - 2px), #000 calc(100% - 0.5px), transparent 100%)',
          }}
        />
      </div>
    );
  }

  return (
    <div className={cn('relative', sizeClasses[size], className)}>
      <div
        className='absolute inset-0 animate-spin rounded-full'
        style={{
          animationDuration: '1s',
          background: OUTER_ARC,
          mask: 'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
          WebkitMask:
            'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
        }}
      />
      <div
        className={cn('absolute rounded-full', innerInset[size])}
        style={{
          animation: 'spin-reverse 1.5s linear infinite',
          background: INNER_ARC,
          mask: 'radial-gradient(farthest-side, transparent calc(100% - 2.5px), #000 calc(100% - 2px), #000 calc(100% - 0.5px), transparent 100%)',
          WebkitMask:
            'radial-gradient(farthest-side, transparent calc(100% - 2.5px), #000 calc(100% - 2px), #000 calc(100% - 0.5px), transparent 100%)',
        }}
      />
    </div>
  );
}

export { ProcessingSpinner };
export type { SpinnerVariant, SpinnerSize };
