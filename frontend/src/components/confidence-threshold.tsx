'use client';

import { Slider } from '@/components/ui/slider';

interface ConfidenceThresholdProps {
  value: number;
  onChange: (value: number) => void;
  imputedCount: number;
  activeCount: number;
}

const ConfidenceThreshold = ({
  value,
  onChange,
  imputedCount,
  activeCount,
}: ConfidenceThresholdProps) => {
  const pct = Math.round(value * 100);

  return (
    <div className='rounded-lg border border-border bg-card px-3 py-2 sm:px-4'>
      <div className='mb-2 flex items-center justify-between'>
        <div>
          <span className='text-sm font-semibold'>Confidence Threshold</span>
          <span className='ml-2 text-xs text-muted-foreground'>
            Cells at or above this confidence will be imputed in the full
            dataset
          </span>
        </div>
        <span className='font-mono text-lg font-bold text-primary'>{pct}%</span>
      </div>

      <Slider
        value={[pct]}
        onValueChange={([v]) => onChange(v / 100)}
        min={0}
        max={100}
        step={1}
      />

      <div className='mt-1.5 flex justify-between text-xs text-muted-foreground'>
        <span>0%</span>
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
