'use client';

/*
  ResultsPage — orchestrates the post-upload review flow.

  Manages two phases via local state:

  1. "sample"      → TaskRunShell mode="sample" polls the sample task,
                      shows ProcessingView while pending, then renders
                      ResultsContent on success.
  2. "full_review" → TaskRunShell mode="full" re-polls the same taskId.
                      MOCK: minDisplayTime keeps ProcessingView visible
                      for 15s since the task is already SUCCESS. TODO: Remove
                      minDisplayTime + pass a real full-run taskId for MVP

  AnimatePresence with mode="wait" handles fade transitions between phases.
  The `key` change on TaskRunShell forces unmount/remount so it re-enters
  its polling + processing-view flow from scratch.
*/

import { useState, useRef } from 'react';
import { useRouter } from 'next/navigation';
import { AnimatePresence, motion } from 'framer-motion';
import TaskRunShell from '@/components/task-run-shell';
import { ResultsContent, type Phase } from '@/components/results-content';
import { useStep } from '@/components/providers/step-provider';
import { slideUp, fadeIn } from '@/lib/animations/motion-variants';
import type { TaskResultResponse } from '@/lib/types/task-result';

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();
  const { setStep } = useStep();
  const [threshold, setThreshold] = useState(0);
  const [phase, setPhase] = useState<Phase>('sample');

  const sampleData = useRef<TaskResultResponse | null>(null);
  const sampleThreshold = useRef(0);

  const handleAccept = () => {
    sampleThreshold.current = threshold;
    setStep(3);
    setPhase('full_review');
  };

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
            taskId={taskId}
            mode={phase === 'full_review' ? 'full' : 'sample'}
            onReset={() => router.push('/')}
            threshold={threshold}
            /* MOCK — remove minDisplayTime for MVP once a real full-run taskId is used */
            minDisplayTime={phase === 'full_review' ? 15000 : 0}
          >
            {(data) => {
              if (!sampleData.current) sampleData.current = data;

              return (
                <ResultsContent
                  data={
                    phase === 'full_review' && sampleData.current
                      ? sampleData.current
                      : data
                  }
                  taskId={taskId}
                  threshold={threshold}
                  setThreshold={setThreshold}
                  phase={phase}
                  onAccept={handleAccept}
                  sampleThreshold={sampleThreshold.current}
                />
              );
            }}
          </TaskRunShell>
        </motion.div>
      </AnimatePresence>
    </motion.div>
  );
};

export default ResultsPage;
