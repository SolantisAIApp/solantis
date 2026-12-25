'use client';

/*
  TaskRunShell — polls a single task and renders status-appropriate UI.

  While the task is pending / in-progress: renders ProcessingView with
  the text of the run's stage, planning or processing.
  On success: renders the parent-supplied children(data) render prop.
  On error / failure: renders the run stopped page.

  It moves the navbar to the step of the stage while the task runs, and
  to Plan review (gate) or Review (final response) on success.
*/

import { useEffect, useRef } from 'react';
import { useTaskResult } from '@/hooks/use-task-result';
import { STEPS, useStep } from '@/components/providers/step-provider';
import { TaskResultResponse } from '@/lib/types/task-result';
import { track, whenTrackingStarts } from '@/lib/analytics/track';
import { AnalyticsMask } from '@/components/analytics/analytics-mask';
import { NewRunButton } from '@/components/new-run-button';
import { ProcessingView } from '@/components/processing-view';
import { ErrorCard } from '@/components/ui/error-card';
import { PageActions, PageFrame } from '@/components/ui/page-frame';

// the phase of a running task: planning until the plan gate, processing
// after the user approves the plan
export type RunStage = 'planning' | 'processing';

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

// the page of a run that can't go on, with the way to a new run
function RunStoppedPage({
  heading,
  message,
}: {
  heading: string;
  message: string;
}) {
  return (
    <PageFrame
      title='This run stopped'
      description='Something went wrong while filling your dataset. Your file was not changed.'
    >
      <ErrorCard className='mt-6' heading={heading}>
        {/* the message can name the user's columns */}
        <AnalyticsMask>{message}</AnalyticsMask>
      </ErrorCard>
      <PageActions>
        <NewRunButton from='stopped_run' size='lg' className='text-[15px]' />
      </PageActions>
    </PageFrame>
  );
}

interface TaskRunShellProps {
  taskId: string;
  stage: RunStage;
  children?: (data: TaskResultResponse) => React.ReactNode;
}

const TaskRunShell = ({ taskId, stage, children }: TaskRunShellProps) => {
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
      const planRunId = data.result.run_id;
      whenTrackingStarts(() => track('Plan Reached', { run_id: planRunId }));
    }
    // graph-level errors come back as Celery SUCCESS, so gate the
    // event on an empty errors array — only true completions count
    const finalResponse = data.result?.final_response;
    const graphErrors = finalResponse?.errors;
    const noErrors = !graphErrors || graphErrors.length === 0;
    // a gate is no result yet, so only a final response counts
    if (!fullDatasetResultReached.current && finalResponse && noErrors) {
      fullDatasetResultReached.current = true;
      const recoveryStats = finalResponse.run_stats?.recovery_stats;
      const resultProps = {
        run_id: data.result?.run_id,
        filled_count: recoveryStats?.recovered_cells_count,
        missing_count: recoveryStats?.missing_cells_before,
      };
      whenTrackingStarts(() => track('Result Reached', resultProps));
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
    const failureProps = {
      reason: failureReason,
      stage,
      run_id: data?.result?.run_id,
    };
    whenTrackingStarts(() => track('Run Failed', failureProps));
  }, [failureReason, stage, data?.result?.run_id]);

  if (isProcessing) {
    return <ProcessingView stage={stage} events={data?.events} />;
  }

  if (isError) {
    return (
      <RunStoppedPage
        heading='The run could not be read'
        message={error?.message || 'Failed to fetch task result'}
      />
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
        <RunStoppedPage
          heading='The run cannot continue'
          message={errorMessage}
        />
      );
    }

    return children?.(data);
  }

  if (data.state === 'FAILURE') {
    return (
      <RunStoppedPage
        heading='The run cannot continue'
        message={data.error || 'An error occurred during processing'}
      />
    );
  }

  return (
    <RunStoppedPage
      heading='The run is in a state the page does not know'
      message={`The run reports the state ${data.state}.`}
    />
  );
};

export default TaskRunShell;
