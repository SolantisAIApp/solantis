'use client';

/*
  ProcessingView — spinner + status text shown while a task is running.

  A single `mode` prop controls different UIs for sample vs full dataset processing.
*/

import { useEffect, useState } from 'react';
import { Lightbulb } from 'lucide-react';
import { motion } from 'framer-motion';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import { fadeIn } from '@/lib/animations/motion-variants';

interface ProcessingViewProps {
  mode: 'sample' | 'full';
  threshold?: number;
}

export function ProcessingView({ mode, threshold = 0 }: ProcessingViewProps) {
  const [elapsedMinutes, setElapsedMinutes] = useState(0);
  const [dots, setDots] = useState('');

  useEffect(() => {
    // tick once per minute — runs typically take 3-10 minutes,
    // so a per-second counter is noisy without adding signal
    const minuteTimer = setInterval(
      () => setElapsedMinutes((prev) => prev + 1),
      60_000
    );
    // dot animation runs faster to keep the UI feeling alive
    const dotTimer = setInterval(
      () => setDots((prev) => (prev.length >= 3 ? '' : prev + '.')),
      500
    );
    return () => {
      clearInterval(minuteTimer);
      clearInterval(dotTimer);
    };
  }, []);

  if (mode === 'full') {
    return (
      <motion.div
        {...fadeIn}
        className='flex flex-1 flex-col items-center justify-center gap-6 -mt-12'
      >
        <ProcessingSpinner variant='final' size='lg' />
        <div className='max-w-md text-center'>
          <p className='text-base font-semibold text-foreground'>
            Imputing full dataset{dots}
          </p>
          <p className='mt-2.5 font-mono text-xs text-muted-foreground/60'>
            {elapsedMinutes}m elapsed · typically takes 2-5 minutes
          </p>
        </div>
        <div className='flex max-w-md items-start gap-3 rounded-lg border border-primary/20 bg-primary/5 px-4 py-3'>
          <Lightbulb className='mt-0.5 h-4 w-4 shrink-0 text-primary' />
          <div>
            <p className='text-sm text-primary'>
              Applying imputation strategies from the sample review across your
              full dataset.
            </p>
            {threshold > 0 && (
              <p className='mt-1 text-xs leading-relaxed text-muted-foreground'>
                Each missing cell is filled only if the strategy used meets your{' '}
                {Math.round(threshold * 100)}% confidence threshold —
                lower-confidence strategies are skipped.
              </p>
            )}
          </div>
        </div>
      </motion.div>
    );
  }

  return (
    <motion.div
      {...fadeIn}
      className='flex flex-1 flex-col items-center justify-center gap-6'
    >
      <ProcessingSpinner />
      <div className='text-center'>
        <p className='text-base font-semibold text-foreground'>
          Processing your files{dots}
        </p>
        <p className='mt-1 text-sm text-muted-foreground'>
          Matching values across your datasets
        </p>
        <p className='mt-2.5 font-mono text-xs text-muted-foreground/60'>
          {elapsedMinutes}m elapsed · typically takes 3-10 minutes
        </p>
      </div>
    </motion.div>
  );
}
