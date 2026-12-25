'use client';

import Link from 'next/link';
import { track } from '@/lib/analytics/track';

interface TrackedLinkProps extends React.ComponentProps<typeof Link> {
  event: string;
  eventProps?: Record<string, unknown>;
}

// a link that sends an Amplitude event on a click
export function TrackedLink({
  event,
  eventProps,
  onClick,
  ...props
}: TrackedLinkProps) {
  return (
    <Link
      {...props}
      onClick={(clickEvent) => {
        track(event, eventProps);
        onClick?.(clickEvent);
      }}
    />
  );
}
