'use client';

/*
  Fold — a row of the landing page that opens on a click. It is the HTML
  details element, so its closed text is in the HTML the server sends and
  it opens without JavaScript.
*/

import { ChevronRight } from 'lucide-react';
import { track } from '@/lib/analytics/track';

interface FoldProps {
  title: string;
  // sends Question Opened each time the row opens
  isQuestion?: boolean;
  children: React.ReactNode;
}

export function Fold({ title, isQuestion = false, children }: FoldProps) {
  return (
    <details
      className='group border-b border-border text-left'
      onToggle={(event) => {
        if (isQuestion && event.currentTarget.open) {
          track('Question Opened', { question: title });
        }
      }}
    >
      <summary className='flex list-none items-center gap-3 py-4 font-semibold outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 [&::-webkit-details-marker]:hidden'>
        <ChevronRight
          aria-hidden
          className='size-3.5 shrink-0 text-brand-accent transition-transform duration-(--duration-expand) ease-(--ease-smooth) group-open:rotate-90 motion-reduce:transition-none'
        />
        {title}
      </summary>
      <div className='max-w-[72ch] space-y-3 pb-6 pl-[26px]'>{children}</div>
    </details>
  );
}
