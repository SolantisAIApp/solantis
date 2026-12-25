/*
  AppFrame — the frame of the app's pages: the navbar and the one part that
  scrolls under it, inside the providers a run needs. The landing page has
  its own frame.
*/

import { AppLoadedEvent } from '@/components/analytics/app-loaded-event';
import Navbar from '@/components/navbar';
import { QueryProvider } from '@/components/providers/query-provider';
import { StepProvider } from '@/components/providers/step-provider';

export function AppFrame({ children }: { children: React.ReactNode }) {
  return (
    <QueryProvider>
      <StepProvider>
        <AppLoadedEvent />
        <div className='flex h-dvh flex-col overflow-hidden'>
          <Navbar />
          <main className='flex flex-1 flex-col overflow-y-auto px-4 pb-12 sm:px-6 sm:py-10'>
            {children}
          </main>
        </div>
      </StepProvider>
    </QueryProvider>
  );
}
