'use client';

import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { AlertCircle } from 'lucide-react';
import { useTaskResult } from '@/hooks/use-task-result';
import { TaskResultResponse } from '@/lib/types/task-result';
import { fadeIn, scaleSpring } from '@/lib/animations/motion-variants';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';

interface TaskResultDisplayProps {
  taskId: string;
  onReset: () => void;
  children?: (data: TaskResultResponse) => React.ReactNode; // this is called only on success, so data is always defined when passed to the parent
}

const TaskResultDisplay = ({
  taskId,
  onReset,
  children,
}: TaskResultDisplayProps) => {
  const { data, isLoading, isError, error } = useTaskResult(taskId);
  const [elapsed, setElapsed] = useState(0);
  const [dots, setDots] = useState('');

  useEffect(() => {
    if (
      data?.state === 'SUCCESS' ||
      data?.state === 'FAILURE' ||
      data?.state === 'REVOKED'
    )
      return;

    const timer = setInterval(() => setElapsed((prev) => prev + 1), 1000);
    const dotTimer = setInterval(
      () => setDots((prev) => (prev.length >= 3 ? '' : prev + '.')),
      500
    );

    return () => {
      clearInterval(timer);
      clearInterval(dotTimer);
    };
  }, [data?.state]);

  const getProgressMessage = () => {
    if (elapsed > 90) {
      return "This is taking longer than usual, but we're still working on it";
    }
    if (elapsed > 30) {
      return 'Still processing';
    }
    return 'Processing your files';
  };

  if (isLoading || !data) {
    return (
      <motion.div
        {...fadeIn}
        className='flex flex-1 flex-col items-center justify-center gap-6'
      >
        <ProcessingSpinner />
        <div className='text-center'>
          <p className='text-base font-semibold text-foreground'>
            {getProgressMessage()}
            {dots}
          </p>
          <p className='mt-1 text-sm text-muted-foreground'>
            Matching values across your datasets
          </p>
          <p className='mt-2.5 font-mono text-xs text-muted-foreground/60'>
            {elapsed}s elapsed
          </p>
        </div>
      </motion.div>
    );
  }

  // Query error (network issue, backend down, etc.)
  if (isError) {
    return (
      // @ts-expect-error
      <motion.div {...scaleSpring}>
        <Alert variant='destructive'>
          <AlertCircle className='h-4 w-4' />
          <AlertTitle>Error</AlertTitle>
          <AlertDescription>
            {error?.message || 'Failed to fetch task result'}
          </AlertDescription>
        </Alert>
      </motion.div>
    );
  }

  if (
    data.state === 'PENDING' ||
    data.state === 'STARTED' ||
    data.state === 'RETRY'
  ) {
    return (
      <motion.div
        {...fadeIn}
        className='flex flex-1 flex-col items-center justify-center gap-6'
      >
        <ProcessingSpinner />
        <div className='text-center'>
          <p className='text-base font-semibold text-foreground'>
            {getProgressMessage()}
            {dots}
          </p>
          <p className='mt-1 text-sm text-muted-foreground'>
            Matching values across your datasets
          </p>
          <p className='mt-2.5 font-mono text-xs text-muted-foreground/60'>
            {elapsed}s elapsed
          </p>
        </div>
      </motion.div>
    );
  }

  if (data.state === 'SUCCESS') {
    return (
      // @ts-expect-error
      <motion.div
        {...scaleSpring}
        className='flex min-h-0 flex-1 flex-col gap-4'
      >
        {children?.(data)}
      </motion.div>
    );
  }

  // Task failed
  if (data.state === 'FAILURE') {
    return (
      // @ts-expect-error
      <motion.div {...scaleSpring} className='space-y-4'>
        <Alert variant='destructive'>
          <AlertCircle className='h-4 w-4' />
          <AlertTitle>Task Failed</AlertTitle>
          <AlertDescription>
            {data.error || 'An error occurred during processing'}
          </AlertDescription>
        </Alert>

        <Button onClick={onReset} className='w-full' variant='outline'>
          Try Again
        </Button>
      </motion.div>
    );
  }

  // Fallback for unknown state
  return (
    // @ts-expect-error
    <motion.div {...scaleSpring}>
      <Alert variant='destructive'>
        <AlertCircle className='h-4 w-4' />
        <AlertTitle>Unknown State</AlertTitle>
        <AlertDescription>
          Task is in an unexpected state: {data.state}
        </AlertDescription>
      </Alert>
    </motion.div>
  );
};

export default TaskResultDisplay;
