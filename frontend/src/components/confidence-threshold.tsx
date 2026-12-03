'use client';

import { Slider } from '@/components/ui/slider';

interface ConfidenceThresholdProps {
  value: number;
  onChange: (value: number) => void;
  filledCount: number;
  activeCount: number;
}

const ConfidenceThreshold = ({
  value,
  onChange,
  filledCount,
  activeCount,
}: ConfidenceThresholdProps) => {
  const pct = Math.round(value * 100);

  // describes the slider's actual UI behavior: cells below the
  // threshold are dimmed in the preview table, cells at or above
  // are highlighted as fills
  const description =
    'Filters the preview to cells at or above this confidence';

  return (
    <div className='rounded-lg border border-border bg-card px-3 py-2.5 sm:px-4'>
      <div className='mb-2.25 flex items-center justify-between'>
        <div className='flex flex-col gap-0.5'>
          <span className='text-sm font-semibold'>Confidence Threshold</span>
          <span className='text-xs text-muted-foreground'>{description}</span>
        </div>
        <span className='font-mono text-lg font-bold text-brand-accent'>
          {pct}%
        </span>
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
          <span className='font-bold text-brand-accent'>{activeCount}</span> of{' '}
          {filledCount} cells active
        </span>
        <span>100%</span>
      </div>
    </div>
  );
};

export default ConfidenceThreshold;
