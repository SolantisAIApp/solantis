'use client';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ReactQueryDevtools } from '@tanstack/react-query-devtools';
import { use, useState } from 'react';

// this component is a wrapper for the entire app, so it wraps children as props
// type React.ReactNode is any type React can render
// this is syntax for destructuring the props object and pulling out the children prop
// and then storing it in the children variable
export function QueryProvider({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 60 * 1000, // queries are considered stale after 60 seconds
            retry: 1, // retry the query up to 1 time if it fails
          },
        },
      })
  );

  return (
    <QueryClientProvider client={queryClient}>
      {children}
      <ReactQueryDevtools initialIsOpen={false} />
    </QueryClientProvider>
  );
}
