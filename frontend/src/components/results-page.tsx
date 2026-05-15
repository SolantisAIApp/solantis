'use client';

/*
  ResultsPage — orchestrates the post-upload review flow.

  Manages two phases via local state:

  1. "sample"      → TaskRunShell mode="sample" polls the sample task,
                      shows ProcessingView while pending, then renders
                      ResultsContent on success.
  2. "full_review" → User accepted; ResultsPage triggers POST
                      /tasks/approve-sample, stores the new full-run
                      task id, and TaskRunShell polls that for the
                      full-dataset result.

  AnimatePresence with mode="wait" handles fade transitions between phases.
  The `key` change on TaskRunShell forces unmount/remount so it re-enters
  its polling + processing-view flow from scratch.
*/

import { useState, useRef, useEffect } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useMutation } from '@tanstack/react-query';
import { AnimatePresence, motion } from 'framer-motion';
import TaskRunShell from '@/components/task-run-shell';
import { ResultsContent, type Phase } from '@/components/results-content';
import { useStep } from '@/components/providers/step-provider';
import { slideUp, fadeIn } from '@/lib/animations/motion-variants';
import { track } from '@/lib/analytics/track';
import { approveSample } from '@/lib/api/approve-sample';

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();
  const searchParams = useSearchParams();
  const { setStep } = useStep();
  const [threshold, setThreshold] = useState(0);

  // resume into full_review on refresh if the URL carries a full task id;
  // the sample task is short-lived in Redis so we can't fall back to it
  const initialFullTaskId = searchParams.get('fullTaskId');
  const [phase, setPhase] = useState<Phase>(
    initialFullTaskId ? 'full_review' : 'sample_review'
  );
  const [fullTaskId, setFullTaskId] = useState<string | null>(
    initialFullTaskId
  );

  // advance the navbar step when resuming a full_review from the URL
  useEffect(() => {
    if (initialFullTaskId) setStep(3);
  }, [initialFullTaskId, setStep]);

  // captured at Accept time and used as the slider's minimum in
  // full_review for UI continuity with what the user accepted
  const sampleThreshold = useRef(0);

  // mutation that triggers the full-dataset graph; only flips the
  // phase + advances the step on success so a failed approve leaves
  // the user on the sample view with an inline error to retry
  const fullRunMutation = useMutation({
    mutationFn: ({
      sampleTaskId,
      confidenceThreshold,
    }: {
      sampleTaskId: string;
      confidenceThreshold: number;
    }) => approveSample(sampleTaskId, confidenceThreshold),
    onSuccess: ({ task_id: newFullTaskId }) => {
      track('Sample Approved');
      setFullTaskId(newFullTaskId);
      setStep(3);
      setPhase('full_review');
      // persist the full task id in the URL so a refresh resumes
      // the full_review polling instead of falling back to sample
      const newUrl = `${window.location.pathname}?fullTaskId=${newFullTaskId}`;
      router.replace(newUrl, { scroll: false });
    },
  });

  const handleAccept = () => {
    if (fullRunMutation.isPending) return;
    sampleThreshold.current = threshold;
    fullRunMutation.mutate({
      sampleTaskId: taskId,
      confidenceThreshold: threshold,
    });
  };

  // belt-and-braces: phase only flips on mutation success so
  // fullTaskId is guaranteed set, but guard against any stray state
  if (phase === 'full_review' && !fullTaskId) return null;

  // pick which task id to poll based on phase — sample id during
  // sample review, the new full-run id during full_review
  const activeTaskId = phase === 'full_review' ? fullTaskId! : taskId;

  return (
    // @ts-expect-error
    <motion.div {...slideUp} className='flex w-full flex-1 flex-col'>
      <AnimatePresence mode='wait'>
        <motion.div
          key={phase}
          {...fadeIn}
          className='flex min-h-0 flex-1 flex-col'
        >
          <TaskRunShell
            taskId={activeTaskId}
            mode={phase === 'full_review' ? 'full' : 'sample'}
            onReset={() => router.push('/')}
            threshold={threshold}
          >
            {(data) => (
              <ResultsContent
                data={data}
                taskId={activeTaskId}
                threshold={threshold}
                setThreshold={setThreshold}
                phase={phase}
                onAccept={handleAccept}
                sampleThreshold={sampleThreshold.current}
                fullRunPending={fullRunMutation.isPending}
                fullRunError={fullRunMutation.error?.message ?? null}
              />
            )}
          </TaskRunShell>
        </motion.div>
      </AnimatePresence>
    </motion.div>
  );
};

export default ResultsPage;
