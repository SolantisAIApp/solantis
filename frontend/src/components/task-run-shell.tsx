'use client';

/*
  TaskRunShell — polls a single task and renders status-appropriate UI.

  While the task is pending / in-progress: renders ProcessingView with
  the text of the run's stage, planning or processing.
  On success: renders the parent-supplied children(data) render prop.
  On error / failure: renders an error alert.

  It moves the navbar to the step of the stage while the task runs, and
  to Plan review (gate) or Review (final response) on success.
*/

import { useEffect, useRef } from 'react';
import { motion } from 'framer-motion';
import { AlertCircle } from 'lucide-react';
import { useTaskResult } from '@/hooks/use-task-result';
import { STEPS, useStep } from '@/components/providers/step-provider';
import { TaskResultResponse } from '@/lib/types/task-result';
import { scaleSpring } from '@/lib/animations/motion-variants';
import { track } from '@/lib/analytics/track';
import { ProcessingView } from '@/components/processing-view';
import { Alert, AlertTitle, AlertDescription } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';

// the phase of a running task: planning until the plan gate, processing
// after the user approves the plan
export type RunStage = 'planning' | 'processing';

// the spinner text of each stage
export const STAGE_LABELS: Record<RunStage, string> = {
  planning: 'Planning how to fill your dataset',
  processing: 'Filling missing values in your dataset',
};

// why the page shows an error instead of a result
type RunFailureReason = 'result_unreadable' | 'task_failed' | 'run_error';

// reads why a task that stopped running ended on an error, or null when
// it ended well
function readRunFailureReason(
  data: TaskResultResponse,
  isError: boolean
): RunFailureReason | null {
  if (isError) return 'result_unreadable';
  if (data.state === 'FAILURE') return 'task_failed';
  if (data.state === 'SUCCESS' && data.result?.final_response?.errors?.length) {
    return 'run_error';
  }
  return null;
}

interface TaskRunShellProps {
  taskId: string;
  stage: RunStage;
  onReset: () => void;
  children?: (data: TaskResultResponse) => React.ReactNode;
}

const TaskRunShell = ({
  taskId,
  stage,
  onReset,
  children,
}: TaskRunShellProps) => {
  const { data, isLoading, isError, error } = useTaskResult(taskId);
  const { setStep } = useStep();
  // ref persists across re-renders without triggering one;
  // guards the analytics event so polling SUCCESS doesn't refire it
  const fullDatasetResultReached = useRef(false);
  const planReached = useRef(false);
  const runFailed = useRef(false);

  useEffect(() => {
    // while the task runs, the stage picks the navbar step
    if (data?.state !== 'SUCCESS') {
      setStep(stage === 'planning' ? STEPS.planning : STEPS.processing);
      return;
    }
    // the backend response shape decides whether the navbar shows Plan
    // review or Review
    setStep(data.result?.gate ? STEPS.planReview : STEPS.review);
    if (
      !planReached.current &&
      data.result?.gate?.gate_kind === 'plan_approval'
    ) {
      planReached.current = true;
      track('Plan Reached', { run_id: data.result.run_id });
    }
    // graph-level errors come back as Celery SUCCESS, so gate the
    // event on an empty errors array — only true completions count
    const finalResponse = data.result?.final_response;
    const graphErrors = finalResponse?.errors;
    const noErrors = !graphErrors || graphErrors.length === 0;
    // a gate is no result yet, so only a final response counts
    if (!fullDatasetResultReached.current && finalResponse && noErrors) {
      fullDatasetResultReached.current = true;
      track('Result Reached');
    }
  }, [
    data?.state,
    data?.result?.run_id,
    data?.result?.gate,
    data?.result?.final_response,
    stage,
    setStep,
  ]);

  const isProcessing =
    isLoading ||
    !data ||
    data.state === 'PENDING' ||
    data.state === 'STARTED' ||
    data.state === 'RETRY';

  // set only while the page shows an error page below
  const failureReason = isProcessing
    ? null
    : readRunFailureReason(data, isError);

  useEffect(() => {
    if (!failureReason || runFailed.current) return;
    runFailed.current = true;
    track('Run Failed', {
      reason: failureReason,
      stage,
      run_id: data?.result?.run_id,
    });
  }, [failureReason, stage, data?.result?.run_id]);

  if (isProcessing) {
    return <ProcessingView label={STAGE_LABELS[stage]} />;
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
