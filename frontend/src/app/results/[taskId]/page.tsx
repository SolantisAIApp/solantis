import ResultsPage from '@/components/results-page';

const Page = async ({
  params,
  searchParams,
}: {
  params: Promise<{ taskId: string }>;
  searchParams: Promise<{ stage?: string | string[] }>;
}) => {
  const { taskId } = await params;
  const { stage } = await searchParams;
  // the phase of a running task, from ?stage= in the address; a missing
  // or unknown stage means processing
  const runStage = stage === 'planning' ? 'planning' : 'processing';
  // a new task id remounts the page, so nothing of an answered gate stays
  return <ResultsPage key={taskId} taskId={taskId} stage={runStage} />;
};

export default Page;
