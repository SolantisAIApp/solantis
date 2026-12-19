'use client';

/*
  PageFrame — the frame of every page: one centered 896 px column with the
  title, its line and the page entrance. On desktop a page sits in one of
  two positions: center, in the middle of the space under the navbar and a
  little above it, or top, at a fixed height for long pages; on a phone the
  title starts 20 px under the navbar. PageActions is the actions row under
  the card, the main action on the right. FloatingActions keeps the actions
  at the bottom of the screen over a fade on a phone, and in a solid bar on
  desktop when bar is set.
*/

import { motion } from 'framer-motion';
import { slideUp } from '@/lib/animations/motion-variants';
import { cn } from '@/lib/utils';

type PagePosition = 'center' | 'top';

// the space under a centered page makes it sit a little above the middle;
// a top page's title starts at the height of the upload page's title in a
// 1710 x 952 window
const POSITION_CLASS: Record<PagePosition, string> = {
  center: 'sm:my-auto sm:pb-[5vh]',
  top: 'sm:pt-[6.6vh]',
};

interface PageFrameProps {
  title: React.ReactNode;
  description?: React.ReactNode;
  position?: PagePosition;
  // the upload page's big title
  hero?: boolean;
  // text pages read best at 680 px
  width?: 'page' | 'text';
  className?: string;
  children?: React.ReactNode;
}

export function PageFrame({
  title,
  description,
  position = 'center',
  hero = false,
  width = 'page',
  className,
  children,
}: PageFrameProps) {
  return (
    <motion.div
      data-slot='page-frame'
      data-position={position}
      {...slideUp}
      className={cn(
        'mx-auto flex w-full shrink-0 flex-col pt-5 sm:pt-0',
        POSITION_CLASS[position],
        width === 'page' ? 'max-w-[896px]' : 'max-w-[680px]',
        className
      )}
    >
      <header className='text-center'>
        <h1
          data-slot='page-title'
          className={cn('text-balance', hero ? 'heading-hero' : 'heading-xl')}
        >
          {title}
        </h1>
        {description && (
          <p
            className={cn(
              'text-sm leading-normal text-balance text-muted-foreground sm:text-base',
              hero ? 'mt-2 sm:mt-3' : 'mt-2'
            )}
          >
            {description}
          </p>
        )}
      </header>
      {children}
    </motion.div>
  );
}

interface PageActionsProps {
  align?: 'end' | 'center';
  className?: string;
  children: React.ReactNode;
}

export function PageActions({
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
      {children}
    </div>
  );
}

interface FloatingActionsProps {
  // the muted line on the left of the bar, desktop only
  note?: React.ReactNode;
  // on desktop too, the actions stay at the bottom in a solid bar;
  // otherwise they sit under the card
  bar?: boolean;
  children: React.ReactNode;
}

// the space at the end of the page, so its last line can scroll above the
// floating actions
const FLOATING_SPACE = 'h-24';

export function FloatingActions({
  note,
  bar = false,
  children,
}: FloatingActionsProps) {
  return (
    <>
      <div aria-hidden className={cn(FLOATING_SPACE, !bar && 'sm:hidden')} />
      <div
        data-slot='floating-actions'
        className={cn(
          'fixed inset-x-0 bottom-0 z-20 bg-linear-to-b from-transparent to-background to-50% px-4 pt-12 pb-5',
          bar
            ? 'sm:border-t sm:border-border sm:bg-card sm:bg-none sm:px-6 sm:py-4'
            : 'sm:static sm:mt-6 sm:bg-none sm:p-0'
        )}
      >
        <div className='flex w-full gap-2 *:flex-1 sm:mx-auto sm:max-w-[896px] sm:items-center sm:justify-end sm:gap-3 sm:*:flex-none'>
          {note && (
            <span className='mr-auto hidden text-[15px] text-muted-foreground sm:inline'>
              {note}
            </span>
          )}
          {children}
        </div>
      </div>
    </>
  );
}
