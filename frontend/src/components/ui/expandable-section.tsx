'use client';

/*
  ExpandableSection — the app's one part that opens and closes, on the
  Radix Collapsible with the shared 250 ms expand. A section row is a
  heading split from the rows around it by a line, with a soft gradient
  while open. A step row is a lighter row inside a section. A link row is
  a brand-colored line, such as "How it works" under a page title.
*/

import { ChevronRight } from 'lucide-react';
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible';
import { cn } from '@/lib/utils';

type ExpandableVariant = 'section' | 'step' | 'link';

interface ExpandableSectionProps {
  variant?: ExpandableVariant;
  title: React.ReactNode;
  // the muted text on the right of the row, e.g. "6 steps"
  count?: React.ReactNode;
  // shown before the title, e.g. a step's number
  leading?: React.ReactNode;
  defaultOpen?: boolean;
  className?: string;
  children: React.ReactNode;
}

const ROOT_CLASS: Record<ExpandableVariant, string> = {
  section:
    // the open glow runs to the bottom right and fades out before the
    // section's right and bottom edges, so no hard edge or corner shows
    'relative isolate border-t border-border before:pointer-events-none before:absolute before:inset-0 before:-z-10 before:bg-[linear-gradient(to_bottom_right,transparent_40%,color-mix(in_srgb,var(--primary)_24%,transparent))] before:opacity-0 before:transition-opacity before:duration-(--duration-expand) before:ease-(--ease-smooth) before:[mask-image:linear-gradient(to_right,black_85%,transparent),linear-gradient(to_bottom,black_80%,transparent)] before:[mask-composite:intersect] data-[state=open]:before:opacity-100',
  step: '',
  link: '',
};

const TRIGGER_CLASS: Record<ExpandableVariant, string> = {
  section: 'gap-2 py-3.5 font-heading text-base font-semibold',
  step: 'gap-2.5 rounded-lg px-2 py-2 text-sm font-semibold transition-colors duration-(--duration-fast) hover:bg-muted',
  link: 'mx-auto w-fit gap-1.5 text-sm font-medium text-brand-accent sm:text-[15px]',
};

const CONTENT_CLASS: Record<ExpandableVariant, string> = {
  section: 'pb-4',
  step: 'pb-2 pl-9 pr-2',
  link: 'pt-3.5',
};

export function ExpandableSection({
  variant = 'section',
  title,
  count,
  leading,
  defaultOpen,
  className,
  children,
}: ExpandableSectionProps) {
  return (
    <Collapsible
      data-slot='expandable-section'
      data-variant={variant}
      defaultOpen={defaultOpen}
      className={cn(ROOT_CLASS[variant], className)}
    >
      <CollapsibleTrigger
        data-slot='expandable-trigger'
        className={cn(
          'group flex w-full items-center text-left outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50',
          TRIGGER_CLASS[variant]
        )}
      >
        <ChevronRight
          data-slot='expandable-chevron'
          aria-hidden
          className='size-3.5 shrink-0 text-brand-accent transition-transform duration-(--duration-expand) ease-(--ease-smooth) group-data-[state=open]:rotate-90 motion-reduce:transition-none'
        />
        {leading}
        <span
          data-slot='expandable-title'
          className='min-w-0 flex-1 break-words'
        >
          {title}
        </span>
        {count !== undefined && (
          <span
            data-slot='expandable-count'
            className='shrink-0 text-[13px] font-normal whitespace-nowrap text-muted-foreground sm:text-sm'
          >
            {count}
          </span>
        )}
      </CollapsibleTrigger>
      <CollapsibleContent data-slot='expandable-content'>
        <div className={CONTENT_CLASS[variant]}>{children}</div>
      </CollapsibleContent>
    </Collapsible>
  );
}
