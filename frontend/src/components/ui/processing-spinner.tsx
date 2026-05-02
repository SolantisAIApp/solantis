import { cn } from '@/lib/utils';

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
        {/* Outer ring — gradient arc (violet → pink → silver) with transparent gap */}
        <div
          className='absolute inset-0 animate-spin rounded-full'
          style={{
            animationDuration: '1.2s',
            background:
              'conic-gradient(from 0deg, oklch(0.64 0.17 274), oklch(0.62 0.14 330), oklch(0.85 0.02 280), oklch(0.58 0.12 210), transparent 40%, transparent 100%)',
            mask: 'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
            WebkitMask:
              'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
          }}
        />
        {/* Inner ring — gradient arc (pink → blue → silver) reverse spin */}
        <div
          className={cn('absolute rounded-full', innerInset[size])}
          style={{
            animation: 'spin-reverse 1.6s linear infinite',
            background:
              'conic-gradient(from 180deg, oklch(0.62 0.14 330), oklch(0.58 0.12 210), oklch(0.85 0.02 280), oklch(0.64 0.17 274), transparent 40%, transparent 100%)',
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
          background:
            'conic-gradient(from 0deg, oklch(0.64 0.17 274), oklch(0.62 0.14 330), oklch(0.85 0.02 280), oklch(0.58 0.12 210), transparent 40%, transparent 100%)',
          mask: 'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
          WebkitMask:
            'radial-gradient(farthest-side, transparent calc(100% - 3.5px), #000 calc(100% - 3px), #000 calc(100% - 0.5px), transparent 100%)',
        }}
      />
      <div
        className={cn('absolute rounded-full', innerInset[size])}
        style={{
          animation: 'spin-reverse 1.5s linear infinite',
          background:
            'conic-gradient(from 180deg, oklch(0.62 0.14 330), oklch(0.58 0.12 210), oklch(0.85 0.02 280), oklch(0.64 0.17 274), transparent 40%, transparent 100%)',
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
