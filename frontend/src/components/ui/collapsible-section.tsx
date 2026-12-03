'use client';

import { useState } from 'react';
import { ChevronDown } from 'lucide-react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from '@/components/ui/collapsible';
import { cn } from '@/lib/utils';

interface CollapsibleSectionProps {
  /** Primary-colored heading displayed in the clickable header */
  title: string;
  /** Content revealed when the section is expanded */
  children: React.ReactNode;
  /** Whether the section starts expanded, defaults to false */
  defaultOpen?: boolean;
}

function CollapsibleSection({
  title,
  children,
  defaultOpen = false,
}: CollapsibleSectionProps) {
  const [isOpen, setIsOpen] = useState(defaultOpen);

  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen}>
      <div className='rounded-lg border border-border bg-gradient-to-br from-card via-card to-primary/25 p-3 sm:p-4'>
        <CollapsibleTrigger className='flex w-full cursor-pointer items-center justify-between'>
          <span className='text-sm font-semibold text-brand-accent'>
            {title}
          </span>
          <ChevronDown
            className={cn(
              'h-4 w-4 text-brand-accent transition-transform duration-200',
              isOpen && 'rotate-180'
            )}
          />
        </CollapsibleTrigger>

        <AnimatePresence initial={false}>
          {isOpen && (
            <CollapsibleContent forceMount>
              <motion.div
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: 'auto', opacity: 1 }}
                exit={{ height: 0, opacity: 0 }}
                transition={{ duration: 0.25, ease: [0.25, 0.1, 0.25, 1] }}
                className='overflow-hidden'
              >
                <div className='pt-3'>{children}</div>
              </motion.div>
            </CollapsibleContent>
          )}
        </AnimatePresence>
      </div>
    </Collapsible>
  );
}

export { CollapsibleSection };
