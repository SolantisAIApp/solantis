import type { Metadata } from 'next';
import EnqueueForm from '@/components/enqueue-form';

export const metadata: Metadata = {
  title: 'Upload your dataset',
  alternates: { canonical: '/app' },
};

const Home = () => {
  // render the input form, this will redirect to the results page when the task is completed
  return <EnqueueForm />;
};

export default Home;
