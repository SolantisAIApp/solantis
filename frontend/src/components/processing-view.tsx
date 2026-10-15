'use client';

/*
  ProcessingView — spinner + status text shown while a task is running.
  The status text comes from the parent, since planning and processing
  show different text.
*/

import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import { fadeIn } from '@/lib/animations/motion-variants';

// label is the status line, e.g. "Planning how to fill your dataset"
export function ProcessingView({ label }: { label: string }) {
  const [elapsedMinutes, setElapsedMinutes] = useState(0);
  const [dots, setDots] = useState('');

  useEffect(() => {
    // tick once per minute — runs typically take 2-5 minutes,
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

  return (
    <motion.div
      {...fadeIn}
      className='flex flex-1 flex-col items-center justify-center gap-6'
    >
      <ProcessingSpinner />
      <div className='text-center'>
        <p className='text-base font-semibold text-foreground'>
          {label}
          {dots}
        </p>
        <p className='mt-2.5 font-mono text-xs text-muted-foreground/60'>
          {elapsedMinutes}m elapsed · typically takes 2-5 minutes
        </p>
      </div>
    </motion.div>
  );
}
