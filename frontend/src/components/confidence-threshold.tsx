'use client';

import { Slider } from '@/components/ui/slider';

interface ConfidenceThresholdProps {
  value: number;
  onChange: (value: number) => void;
  imputedCount: number;
  activeCount: number;
  /** Minimum allowed value (0-1), locks the slider floor. Default 0. */
  min?: number;
  /** Controls the description text. Default 'sample'. */
  mode?: 'sample' | 'full_review';
}

const ConfidenceThreshold = ({
  value,
  onChange,
  imputedCount,
  activeCount,
  min = 0,
  mode = 'sample',
}: ConfidenceThresholdProps) => {
  const pct = Math.round(value * 100);
  const minPct = Math.round(min * 100);

  const description =
    mode === 'full_review'
      ? 'Cells at or above this confidence will be included in your download'
      : 'Cells at or above this confidence will be imputed in the full dataset';

  return (
    <div className='rounded-lg border border-border bg-card px-3 py-2.5 sm:px-4'>
      <div className='mb-2.25 flex items-center justify-between'>
        <div className='flex flex-col gap-0.5'>
          <span className='text-sm font-semibold'>Confidence Threshold</span>
          <span className='text-xs text-muted-foreground'>{description}</span>
        </div>
        <span className='font-mono text-lg font-bold text-primary'>{pct}%</span>
      </div>

      <Slider
        value={[pct]}
        onValueChange={([v]) => onChange(v / 100)}
        min={minPct}
        max={100}
        step={1}
      />

      <div className='mt-1.5 flex justify-between text-xs text-muted-foreground'>
        <span>{minPct}%</span>
        <span>
          <span className='font-bold text-primary'>{activeCount}</span> of{' '}
          {imputedCount} cells active
        </span>
        <span>100%</span>
      </div>
    </div>
  );
};

export default ConfidenceThreshold;
