/*
  ErrorCard — a problem the user can't get past on this page, such as a run
  that stopped: the cool red only on the card's border, its icon and its
  heading, with no tinted background.
*/

import { AlertCircle } from 'lucide-react';
import { GlowCard } from '@/components/ui/glow-card';
import { cn } from '@/lib/utils';

interface ErrorCardProps {
  heading: string;
  children?: React.ReactNode;
  className?: string;
}

export function ErrorCard({ heading, children, className }: ErrorCardProps) {
  return (
    <GlowCard
      tone='error'
      role='alert'
      className={cn('flex items-start gap-3.5', className)}
    >
      <AlertCircle
        aria-hidden
        className='mt-px size-[22px] shrink-0 text-destructive'
      />
      <div className='min-w-0 text-sm'>
        <p className='mb-1 font-semibold text-destructive'>{heading}</p>
        {children}
      </div>
    </GlowCard>
  );
}
