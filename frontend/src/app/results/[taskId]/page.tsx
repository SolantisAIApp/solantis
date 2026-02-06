import ResultsPage from '@/components/results-page';

const Page = async ({ params }: { params: Promise<{ taskId: string }> }) => {
  const { taskId } = await params;
  return <ResultsPage taskId={taskId} />;
};

export default Page;
