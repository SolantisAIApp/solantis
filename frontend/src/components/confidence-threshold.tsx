'use client';

/*
  ConfidenceThreshold — the slider of the result toolbar: the lowest
  confidence a filled value needs to stay, and how many filled values
  that keeps.
*/

import { Slider } from '@/components/ui/slider';
import { formatCount } from '@/lib/utils';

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

  return (
    <div className='min-w-[260px] flex-1 sm:min-w-[320px]'>
      <div className='flex justify-between gap-3 text-[13px] sm:text-[15px]'>
        <span id='confidence-threshold-label' className='font-semibold'>
          Keep values with at least
        </span>
        <span className='font-mono text-brand-accent'>{pct}% confidence</span>
      </div>
      <Slider
        aria-labelledby='confidence-threshold-label'
        className='mt-2.5'
        value={[pct]}
        onValueChange={([newPct]) => onChange(newPct / 100)}
        min={0}
        max={100}
        step={1}
      />
      <p className='mt-2 text-xs text-muted-foreground sm:text-[13px]'>
        {formatCount(activeCount)} of {formatCount(filledCount)} filled values
        kept in the preview · the rest stay empty in your download
      </p>
    </div>
  );
};

export default ConfidenceThreshold;
