/*
  ShimmerText — text with a light blue band moving across it, for work that
  is in progress right now.
*/

import * as React from 'react';

import { cn } from '@/lib/utils';

function ShimmerText({ className, ...props }: React.ComponentProps<'span'>) {
  return (
    <span
      data-slot='shimmer-text'
      className={cn(
        'animate-run-sweep bg-[linear-gradient(100deg,var(--foreground)_35%,var(--brand-2)_50%,var(--foreground)_65%)] bg-size-[260%_100%] bg-clip-text text-transparent motion-reduce:animate-none motion-reduce:bg-none motion-reduce:text-foreground [&_code]:text-foreground [&_code]:[-webkit-text-fill-color:var(--foreground)]',
        className
      )}
      {...props}
    />
  );
}

export { ShimmerText };
