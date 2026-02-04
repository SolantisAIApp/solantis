'use client';

import { useRouter } from 'next/navigation';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import TaskResultDisplay from '@/components/task-result-display';
import CodeBlock from '@/components/ui/code-block';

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
              <CodeBlock>{JSON.stringify(data, null, 2)}</CodeBlock>
            </CardContent>
          </Card>
        )}
      </TaskResultDisplay>
    </Card>
  );
};

export default ResultsPage;
