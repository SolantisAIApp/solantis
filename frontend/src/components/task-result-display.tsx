'use client';

import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { AlertCircle } from 'lucide-react';
import { useTaskResult } from '@/hooks/use-task-result';
import { useStep } from '@/components/providers/step-provider';
import { TaskResultResponse } from '@/lib/types/task-result';
import { fadeIn, scaleSpring } from '@/lib/animations/motion-variants';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';

interface TaskResultDisplayProps {
  taskId: string;
  onReset: () => void;
  // this is called only on success, so data is always defined when passed to the parent
  // children is a function that receives the API response object and returns a React node
  children?: (data: TaskResultResponse) => React.ReactNode;
}

const TaskResultDisplay = ({
  taskId,
  onReset,
  children,
}: TaskResultDisplayProps) => {
  // destructure task result data from the useTaskResult hook and access
  // properties of the response object, date contains the API response object
  // on SUCCESS passes the TaskResultResponse with data.result
  // on FAILURE passes the TaskResultResponse with data.error
  const { data, isLoading, isError, error } = useTaskResult(taskId);
  const { setStep } = useStep();
  const [elapsed, setElapsed] = useState(0);
  const [dots, setDots] = useState('');

  // if the task is successful, set the step in navigation to 'Sample Review'
  useEffect(() => {
    if (data?.state === 'SUCCESS') {
      setStep(2);
    }
  }, [data?.state, setStep]);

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
  // if the task is still loading or no data is available, show processing UI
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

  // if there is an error fetching the task result, show an error alert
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

  // if the task is successful, pass the data to the children component
  // the children component is the ResultsPage component
  if (data.state === 'SUCCESS') {
    return (
      // @ts-expect-error
      <motion.div
        {...scaleSpring}
        className='flex min-h-0 flex-1 flex-col gap-4'
      >
        {/* Calls the children component with the API response object  to render results*/}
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
