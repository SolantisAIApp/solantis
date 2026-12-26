import type { Metadata } from 'next';
import ResultsPage from '@/components/results-page';
import { readRunStage } from '@/lib/run-stage';

export const metadata: Metadata = {
  title: 'Your run',
  // the run's own address, without the stage in it
  alternates: { canonical: './' },
};

const Page = async ({
  params,
  searchParams,
}: {
  params: Promise<{ taskId: string }>;
  searchParams: Promise<{ stage?: string | string[] }>;
}) => {
  const { taskId } = await params;
  const { stage } = await searchParams;
  // a new task id remounts the page, so nothing of an answered gate stays
  return (
    <ResultsPage key={taskId} taskId={taskId} stage={readRunStage(stage)} />
  );
};

export default Page;
