'use client';

import { ChevronRight } from 'lucide-react';
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible';

interface CollapsibleSectionProps {
  /** Primary-colored heading displayed in the clickable header */
  title: string;
  /** Content revealed when the section is expanded; it starts closed */
  children: React.ReactNode;
}

function CollapsibleSection({ title, children }: CollapsibleSectionProps) {
  return (
    <Collapsible>
      <div className='rounded-lg border border-border bg-gradient-to-br from-card via-card to-primary/25 p-3 sm:p-4'>
        <CollapsibleTrigger className='group flex w-full cursor-pointer items-center gap-3'>
          <ChevronRight className='size-4 shrink-0 text-brand-accent transition-transform duration-(--duration-expand) ease-(--ease-smooth) group-data-[state=open]:rotate-90' />
          <span className='text-sm font-semibold text-brand-accent'>
            {title}
          </span>
        </CollapsibleTrigger>

        <CollapsibleContent>
          <div className='pt-3'>{children}</div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );
}

export { CollapsibleSection };
