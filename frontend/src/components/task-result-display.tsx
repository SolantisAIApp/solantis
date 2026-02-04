'use client';

import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { CheckCircle2, AlertCircle } from 'lucide-react';
import { useTaskResult } from '@/hooks/use-task-result';
import { TaskResultResponse } from '@/lib/types/task-result';
import { fadeIn, scaleSpring } from '@/lib/animations/motion-variants';
import { Spinner } from '@/components/ui/spinner';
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
  const [messageElapsed, setMessageElapsed] = useState(0);

  // Update message state every 10 seconds to update user on the progress of the task
  // stops once a terminal state is reached
  useEffect(() => {
    if (
      data?.state === 'SUCCESS' ||
      data?.state === 'FAILURE' ||
      data?.state === 'REVOKED'
    )
      return;

    const timer = setInterval(() => {
      setMessageElapsed((prev) => prev + 10);
    }, 10000); // every 10 seconds

    return () => clearInterval(timer);
  }, [data?.state]);

  // Determine message based on elapsed time
  const getProgressMessage = () => {
    if (messageElapsed > 90) {
      return "This is taking longer than usual, but we're still working on it...";
    }
    if (messageElapsed > 30) {
      return 'Still processing...';
    }
    return 'Processing your files...';
  };

  // Initial loading or no data yet
  if (isLoading || !data) {
    return (
      <motion.div {...fadeIn} className='flex flex-col items-center gap-4 py-8'>
        <Spinner className='h-8 w-8' />
        <p className='text-muted-foreground'>{getProgressMessage()}</p>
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

  // Task is still processing (PENDING, STARTED, RETRY)
  if (
    data.state === 'PENDING' ||
    data.state === 'STARTED' ||
    data.state === 'RETRY'
  ) {
    return (
      <motion.div {...fadeIn} className='flex flex-col items-center gap-4 py-8'>
        <Spinner className='h-8 w-8' />
        <p className='text-muted-foreground'>{getProgressMessage()}</p>
      </motion.div>
    );
  }

  // Task completed successfully
  if (data.state === 'SUCCESS') {
    return (
      // @ts-expect-error
      <motion.div {...scaleSpring} className='space-y-4'>
        <Alert>
          <CheckCircle2 className='h-4 w-4' />
          <AlertTitle>Task Completed Successfully!</AlertTitle>
        </Alert>
        {children?.(data)}{' '}
        {/* render the children prop with the task result data */}
        <Button onClick={onReset} className='w-full'>
          Enrich New Dataset
        </Button>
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
