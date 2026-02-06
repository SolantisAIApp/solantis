'use client';

import { useRouter } from 'next/navigation';
import JsonView from '@uiw/react-json-view';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import TaskResultDisplay from '@/components/task-result-display';

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();

  return (
    <Card className='w-full max-w-2xl p-6'>
      <h3 className='mb-4 text-xl font-semibold'>Result</h3>
      <TaskResultDisplay taskId={taskId} onReset={() => router.push('/')}>
        {(data) => (
          <Card>
            <CardHeader>
              <CardTitle className='text-lg'>
                Task Result (Debug View)
              </CardTitle>
            </CardHeader>
            <CardContent>
              <div className='overflow-x-auto'>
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
            </CardContent>
          </Card>
        )}
      </TaskResultDisplay>
    </Card>
  );
};

export default ResultsPage;
