'use client';

import { useRouter } from 'next/navigation';
import JsonView from '@uiw/react-json-view';
import { Card } from '@/components/ui/card';
import TaskResultDisplay from '@/components/task-result-display';
import { slideUp } from '@/lib/animations/motion-variants';
import { motion } from 'framer-motion';

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();

  return (
    // @ts-expect-error
    <motion.div
      {...slideUp}
      className='flex h-[36rem] w-full max-w-2xl flex-col p-6'
    >
      <Card className='flex h-[36rem] w-full max-w-2xl flex-col p-6'>
        <h3 className='mb-4 text-xl font-semibold'>Your Results</h3>
        <TaskResultDisplay taskId={taskId} onReset={() => router.push('/')}>
          {(data) => (
            <>
              <p className='mb-2 text-sm text-muted-foreground'>
                Click the arrows to expand and inspect each property.
              </p>
              <div className='flex min-h-0 flex-1 items-center overflow-auto rounded border p-4'>
                <JsonView
                  value={data}
                  collapsed={1}
                  displayDataTypes={false}
                  className='text-foreground'
                  style={
                    {
                      '--w-rjv-color': 'currentColor',
                      '--w-rjv-background-color': 'transparent',
                      '--w-rjv-type-string-color': 'currentColor',
                      '--w-rjv-type-int-color': 'currentColor',
                      '--w-rjv-type-float-color': 'currentColor',
                      '--w-rjv-type-boolean-color': 'currentColor',
                      '--w-rjv-type-null-color': 'var(--muted-foreground)',
                      '--w-rjv-quotes-string-color': 'currentColor',
                      '--w-rjv-quotes-color': 'var(--muted-foreground)',
                      '--w-rjv-colon-color': 'var(--muted-foreground)',
                      '--w-rjv-brackets-color': 'var(--muted-foreground)',
                      '--w-rjv-curlybraces-color': 'var(--muted-foreground)',
                      '--w-rjv-ellipsis-color': 'var(--muted-foreground)',
                      '--w-rjv-info-color': 'var(--muted-foreground)',
                      '--w-rjv-arrow-color': 'currentColor',
                      '--w-rjv-key-string': 'var(--primary)',
                    } as React.CSSProperties
                  }
                />
              </div>
            </>
          )}
        </TaskResultDisplay>
      </Card>
    </motion.div>
  );
};

export default ResultsPage;
