'use client'; // necessary since this uses useQuery

import { useQuery } from '@tanstack/react-query';

const Home = () => {
  const { data, isLoading, isError, error } = useQuery({
    queryKey: ['ping'],
    queryFn: async () => {
      const response = await fetch('http://localhost:8000/ping');

      if (!response.ok) {
        throw new Error('Network response was not ok');
      }

      return response.json();
    },
  });

  if (isLoading) {
    return (
      <div className='flex min-h-screen items-center justify-center'>
        <p className='text-lg'>Loading...</p>
      </div>
    );
  }

  if (isError) {
    return (
      <div className='flex min-h-screen items-center justify-center'>
        <p className='text-lg text-red-600'>Error: {error.message}</p>
      </div>
    );
  }

  return (
    <div className='flex min-h-screen flex-col items-center justify-center gap-4 p-8'>
      <h1 className='text-3xl font-bold'>FastAPI Ping Test</h1>
      <div className='rounded-lg bg-gray-100 p-4'>
        <pre className='text-sm'>{JSON.stringify(data, null, 2)}</pre>
      </div>
    </div>
  );
};

export default Home;
