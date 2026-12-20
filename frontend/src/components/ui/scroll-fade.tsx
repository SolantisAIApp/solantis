'use client';

/*
  ScrollFade — a box that scrolls sideways, and up and down when the caller
  caps its height, with a fade on each side edge while content is hidden
  past it, so it is clear the box scrolls.
*/

import * as React from 'react';

import { cn } from '@/lib/utils';

const FADE =
  'pointer-events-none absolute inset-y-px z-20 w-12 transition-opacity duration-200 motion-reduce:transition-none';

// which edges have content hidden past them, and whether the box scrolls
// up and down, with 2px slack for rounding
function readHiddenSides(scroller: HTMLDivElement) {
  return {
    left: scroller.scrollLeft > 2,
    right:
      scroller.scrollLeft + scroller.clientWidth < scroller.scrollWidth - 2,
    vertical: scroller.scrollHeight > scroller.clientHeight + 2,
  };
}

function ScrollFade({
  className,
  children,
  ...props
}: React.ComponentProps<'div'>) {
  const scrollerRef = React.useRef<HTMLDivElement>(null);
  const [hiddenSides, setHiddenSides] = React.useState({
    left: false,
    right: false,
    vertical: false,
  });

  React.useEffect(() => {
    const scroller = scrollerRef.current;
    if (!scroller) {
      return;
    }
    const update = () => setHiddenSides(readHiddenSides(scroller));
    update();
    scroller.addEventListener('scroll', update, { passive: true });
    // the box or its content can change size, so the edges are read again
    const observer = new ResizeObserver(update);
    observer.observe(scroller);
    if (scroller.firstElementChild) {
      observer.observe(scroller.firstElementChild);
    }
    return () => {
      scroller.removeEventListener('scroll', update);
      observer.disconnect();
    };
  }, []);

  // while the box scrolls, keyboard users reach it with Tab and scroll it
  // with the arrow keys; the caller names it with aria-label
  const isScrollable =
    hiddenSides.left || hiddenSides.right || hiddenSides.vertical;

  return (
    <div className='relative'>
      <div
        ref={scrollerRef}
        data-slot='scroll-fade'
        role={isScrollable ? 'region' : undefined}
        tabIndex={isScrollable ? 0 : undefined}
        className={cn(
          'overflow-x-auto outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50',
          className
        )}
        {...props}
      >
        {children}
      </div>
      <div
        aria-hidden
        className={cn(
          FADE,
          'left-px rounded-l-lg bg-gradient-to-r from-card/80 to-transparent',
          hiddenSides.left ? 'opacity-100' : 'opacity-0'
        )}
      />
      <div
        aria-hidden
        className={cn(
          FADE,
          'right-px rounded-r-lg bg-gradient-to-l from-card/80 to-transparent',
          hiddenSides.right ? 'opacity-100' : 'opacity-0'
        )}
      />
    </div>
  );
}

export { ScrollFade };
