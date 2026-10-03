'use client';

/*
  ResultsPage — polls the run's task and shows the review page.

  TaskRunShell polls the task from the route /results/{task_id}, shows
  ProcessingView while the run is going, then renders ResultsContent
  on success. The confidence threshold lives here so the slider value
  survives the shell re-rendering on each poll.
*/

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { motion } from 'framer-motion';
import TaskRunShell from '@/components/task-run-shell';
import { ResultsContent } from '@/components/results-content';
import { slideUp } from '@/lib/animations/motion-variants';

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();
  // confidence threshold (0-1) set with the slider on the review page
  const [threshold, setThreshold] = useState(0);

  return (
    // @ts-expect-error
    <motion.div {...slideUp} className='flex w-full flex-1 flex-col'>
      <TaskRunShell taskId={taskId} onReset={() => router.push('/')}>
        {(data) => (
          <ResultsContent
            data={data}
            taskId={taskId}
            threshold={threshold}
            setThreshold={setThreshold}
          />
        )}
      </TaskRunShell>
    </motion.div>
  );
};

export default ResultsPage;
