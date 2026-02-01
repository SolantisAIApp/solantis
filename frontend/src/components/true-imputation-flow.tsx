'use client';

import { useState, useRef, useEffect } from 'react';
import EnqueueForm from '@/components/enqueue-form';
import TaskResults from '@/components/task-results';

const TrueImputationFlow = () => {
  const [taskId, setTaskId] = useState<string | null>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const formRef = useRef<HTMLDivElement>(null);

  // Scroll to results when task id is available
  useEffect(() => {
    if (taskId && resultsRef.current) {
      // if task id is available and results ref is available
      setTimeout(() => {
        resultsRef.current?.scrollIntoView({
          // scroll to results
          behavior: 'smooth',
          block: 'start',
        });
      }, 100);
    }
  }, [taskId]);

  const handleReset = () => {
    setTaskId(null);
    // Scroll back to form
    setTimeout(() => {
      formRef.current?.scrollIntoView({
        behavior: 'smooth',
        block: 'start',
      });
    }, 100);
  };

  return (
    <>
      <div ref={formRef}>
        <EnqueueForm onTaskEnqueued={setTaskId} />{' '}
        {/* EnqueueForm passes task id as soon as task is enqueued */}
      </div>

      <TaskResults ref={resultsRef} taskId={taskId} onReset={handleReset} />
    </>
  );
};

export default TrueImputationFlow;
