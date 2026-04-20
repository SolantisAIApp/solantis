'use client';

/*
  TaskRunShell — polls a single task and renders status-appropriate UI.

  While the task is pending / in-progress: renders ProcessingView.
  On success: renders the parent-supplied children(data) render prop.
  On error / failure: renders an error alert.

  `mode` controls which ProcessingView variant is shown and which navbar
  step is set on success (step 2 for sample, step 4 for full).

  `minDisplayTime` keeps ProcessingView visible for at least N ms after
  mount, even if the task is already SUCCESS — used to mock the full-run
  processing delay while the backend doesn't have a real second task yet.
  TODO: Remove once real full-run polling is wired.
*/

import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { AlertCircle } from 'lucide-react';
import { useTaskResult } from '@/hooks/use-task-result';
import { useStep } from '@/components/providers/step-provider';
import { TaskResultResponse } from '@/lib/types/task-result';
import { scaleSpring } from '@/lib/animations/motion-variants';
import { ProcessingView } from '@/components/processing-view';
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';

interface TaskRunShellProps {
  taskId: string;
  mode: 'sample' | 'full';
  onReset: () => void;
  threshold?: number;
  /** MOCK — keep ProcessingView visible for at least this many ms. Remove for MVP. */
  minDisplayTime?: number;
  children?: (data: TaskResultResponse) => React.ReactNode;
}

const TaskRunShell = ({
  taskId,
  mode,
  onReset,
  threshold,
  minDisplayTime = 0,
  children,
}: TaskRunShellProps) => {
  const { data, isLoading, isError, error } = useTaskResult(taskId);
  const { setStep } = useStep();
  const [delayDone, setDelayDone] = useState(minDisplayTime === 0);

  useEffect(() => {
    if (minDisplayTime <= 0) return;
    const timer = setTimeout(() => setDelayDone(true), minDisplayTime);
    return () => clearTimeout(timer);
  }, [minDisplayTime]);

  useEffect(() => {
    if (data?.state === 'SUCCESS') {
      if (mode === 'sample') setStep(2);
      else setStep(4);
    }
  }, [data?.state, mode, setStep]);

  const isProcessing =
    isLoading ||
    !data ||
    data.state === 'PENDING' ||
    data.state === 'STARTED' ||
    data.state === 'RETRY';

  if (isProcessing || !delayDone) {
    return <ProcessingView mode={mode} threshold={threshold} />;
  }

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

  if (data.state === 'SUCCESS') {
    // check for graph-level errors — the Celery task succeeded
    // but the graph itself may have failed (e.g. code_failure,
    // planning_failure). These are returned in final_response.errors.
    const graphErrors = data.result?.final_response?.errors;
    if (graphErrors && graphErrors.length > 0) {
      const errorMessage =
        (graphErrors[0] as { message?: string })?.message ||
        'An error occurred during processing';
      return (
        // @ts-expect-error
        <motion.div {...scaleSpring} className='space-y-4'>
          <Alert variant='destructive'>
            <AlertCircle className='h-4 w-4' />
            <AlertTitle>Task Failed</AlertTitle>
            <AlertDescription>{errorMessage}</AlertDescription>
          </Alert>

          <Button onClick={onReset} className='w-full' variant='outline'>
            Try Again
          </Button>
        </motion.div>
      );
    }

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

export default TaskRunShell;
