'use client';

import { forwardRef } from 'react';
import { motion } from 'framer-motion';
import { slideUp } from '@/lib/animations/motion-variants';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Separator } from '@/components/ui/separator';
import TaskResultDisplay from '@/components/task-result-display';
import CodeBlock from '@/components/ui/code-block';

interface TaskResultsProps {
  taskId: string | null;
  onReset: () => void;
}

const TaskResults = forwardRef<HTMLDivElement, TaskResultsProps>(
  ({ taskId, onReset }, ref) => {
    // if task id is not available, the results section will not be rendered
    if (!taskId) return null;

    return (
      // @ts-expect-error
      <motion.div ref={ref} {...slideUp} className='w-full max-w-2xl'>
        <Separator className='my-8' />
        <Card className='p-6'>
          <h3 className='mb-4 text-xl font-semibold'>Task Results</h3>
          <TaskResultDisplay taskId={taskId} onReset={onReset}>
            {(data) => (
              <Card>
                <CardHeader>
                  <CardTitle className='text-lg'>
                    Task Result (Debug View)
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <CodeBlock>{JSON.stringify(data, null, 2)}</CodeBlock>
                </CardContent>
              </Card>
            )}
          </TaskResultDisplay>
        </Card>
      </motion.div>
    );
  }
);

TaskResults.displayName = 'TaskResults';

export default TaskResults;
