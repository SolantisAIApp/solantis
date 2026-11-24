/*
  StatusDot — a small circle that shows the state of something: running,
  done, failed, or a step's number. Size it with a size-* class; its inner
  dot and icons scale with it.
*/

import * as React from 'react';
import { cva, type VariantProps } from 'class-variance-authority';
import { Check, X } from 'lucide-react';

import { cn } from '@/lib/utils';

const statusDotVariants = cva(
  'relative inline-grid size-4 shrink-0 place-items-center rounded-full [&>svg]:size-[62.5%]',
  {
    variants: {
      status: {
        // a ring that breathes around an inner dot, in the logo's colors
        running:
          'before:absolute before:inset-0 before:animate-run-breathe before:rounded-full before:bg-[linear-gradient(135deg,var(--brand-1),var(--brand-3))] before:opacity-35 after:size-[43.75%] after:rounded-full after:bg-[linear-gradient(135deg,var(--brand-1),var(--brand-4))] motion-reduce:before:animate-none',
        done: 'bg-success/16 text-success',
        failed: 'bg-destructive/18 text-destructive',
        number: 'bg-accent text-[10.5px] leading-none font-bold text-primary',
      },
    },
    defaultVariants: {
      status: 'running',
    },
  }
);

function StatusDot({
  className,
  status = 'running',
  stepNumber,
  ...props
}: React.ComponentProps<'span'> &
  VariantProps<typeof statusDotVariants> & {
    // the step's number, shown when status is 'number'
    stepNumber?: number;
  }) {
  return (
    <span
      data-slot='status-dot'
      data-status={status}
      aria-hidden={status !== 'number'}
      className={cn(statusDotVariants({ status }), className)}
      {...props}
    >
      {status === 'done' && <Check strokeWidth={4.4} />}
      {status === 'failed' && <X strokeWidth={4.4} />}
      {status === 'number' && stepNumber}
    </span>
  );
}

export { StatusDot, statusDotVariants };
