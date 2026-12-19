'use client';

/*
  PageFrame — the frame of every page: one centered 896 px column, the
  title 40 px under the navbar (20 px on a phone) with its line, and the
  page entrance. PageActions is the actions row under the card, the main
  action on the right. FloatingActions keeps the actions at the bottom of
  the screen over a fade on a phone, and in a frosted bar on desktop when
  frosted is set.
*/

import { motion } from 'framer-motion';
import { slideUp } from '@/lib/animations/motion-variants';
import { cn } from '@/lib/utils';

interface PageFrameProps {
  title: React.ReactNode;
  description?: React.ReactNode;
  // text pages read best at 680 px
  width?: 'page' | 'text';
  className?: string;
  children?: React.ReactNode;
}

export function PageFrame({
  title,
  description,
  width = 'page',
  className,
  children,
}: PageFrameProps) {
  return (
    <motion.div
      data-slot='page-frame'
      {...slideUp}
      className={cn(
        'mx-auto flex w-full flex-col pt-5 sm:pt-10',
        width === 'page' ? 'max-w-[896px]' : 'max-w-[680px]',
        className
      )}
    >
      <header className='text-center'>
        <h1 data-slot='page-title' className='heading-xl text-balance'>
          {title}
        </h1>
        {description && (
          <p className='mt-2 text-sm leading-normal text-balance text-muted-foreground sm:text-[15px]'>
            {description}
          </p>
        )}
      </header>
      {children}
    </motion.div>
  );
}

interface PageActionsProps {
  // the muted line on the left, e.g. why the main action is disabled
  note?: React.ReactNode;
  align?: 'end' | 'center';
  className?: string;
  children: React.ReactNode;
}

export function PageActions({
  note,
  align = 'end',
  className,
  children,
}: PageActionsProps) {
  return (
    <div
      data-slot='page-actions'
      className={cn(
        'mt-6 flex flex-wrap items-center gap-3',
        align === 'end' ? 'justify-end' : 'justify-center',
        className
      )}
    >
      {note && (
        <span className='mr-auto text-[13px] text-muted-foreground'>
          {note}
        </span>
      )}
      {children}
    </div>
  );
}

interface FloatingActionsProps {
  // the muted line on the left of the frosted bar, desktop only
  note?: React.ReactNode;
  // on desktop too, the actions float in a frosted bar; otherwise they sit
  // under the card
  frosted?: boolean;
  children: React.ReactNode;
}

// the space at the end of the page, so its last line can scroll above the
// floating actions
const FLOATING_SPACE = 'h-24';

export function FloatingActions({
  note,
  frosted = false,
  children,
}: FloatingActionsProps) {
  return (
    <>
      <div
        aria-hidden
        className={cn(FLOATING_SPACE, !frosted && 'sm:hidden')}
      />
      <div
        data-slot='floating-actions'
        className={cn(
          'fixed inset-x-0 bottom-0 z-20 bg-linear-to-b from-transparent to-background to-50% px-4 pt-12 pb-5',
          frosted
            ? 'sm:frosted sm:bg-none sm:px-6 sm:py-3.5'
            : 'sm:static sm:mt-6 sm:bg-none sm:p-0'
        )}
      >
        <div className='flex w-full gap-2 *:flex-1 sm:mx-auto sm:max-w-[896px] sm:items-center sm:justify-end sm:gap-3 sm:*:flex-none'>
          {note && (
            <span className='mr-auto hidden text-[13.5px] text-muted-foreground sm:inline'>
              {note}
            </span>
          )}
          {children}
        </div>
      </div>
    </>
  );
}
